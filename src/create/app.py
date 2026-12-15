"""POST /shorten - create a short link (protected by the API-key authorizer).

Request body (JSON):
    {"url": "https://example.com/some/long/path", "ttl_days": 30}

Responses:
    201 {"code", "short_url", "long_url", "expires_at"}
    400 invalid input
    500 could not allocate a unique code
"""

import ipaddress
import json
import logging
import os
import secrets
import string
import time
from urllib.parse import urlparse

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

ALPHABET = string.ascii_letters + string.digits  # base62
CODE_LENGTH = 7
MAX_URL_LENGTH = 2048
MAX_ATTEMPTS = 5
MIN_TTL_DAYS, MAX_TTL_DAYS = 1, 365
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")

_table = None


def get_table():
    """Create the DynamoDB table handle lazily (keeps unit tests simple)."""
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _table


def generate_code(length: int = CODE_LENGTH) -> str:
    """Cryptographically random base62 code (62^7 is roughly 3.5 trillion)."""
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def validate_url(url, own_host: str = "") -> str | None:
    """Return an error message, or None if the URL is acceptable.

    The shortener never fetches the destination, so this is not SSRF protection.
    It keeps the service from being used to launder phishing-style or internal links.
    """
    if not isinstance(url, str) or not url:
        return "'url' is required and must be a string"
    if len(url) > MAX_URL_LENGTH:
        return f"'url' must be at most {MAX_URL_LENGTH} characters"
    # Whitespace/control characters could smuggle extra data into the Location header.
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in url):
        return "'url' must not contain spaces or control characters"

    try:
        parsed = urlparse(url)
        parsed.port  # noqa: B018 - raises ValueError on an invalid port
    except ValueError:
        return "'url' is not a valid URL"

    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return "'url' must be an absolute http(s) URL"
    if parsed.username is not None or parsed.password is not None:
        return "'url' must not contain credentials"

    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return "'url' must include a host name"
    if host == "localhost" or host.endswith(BLOCKED_SUFFIXES):
        return "'url' must point to a public host"
    if own_host and host == own_host.lower().split(":")[0]:
        return "'url' must not point back to this shortener"

    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global:
            return "'url' must point to a public host"
    else:
        tld = host.rsplit(".", 1)[-1]
        # Blocks tricks like http://2130706433/ or http://0x7f.1 that browsers read as IPs.
        if tld.isdigit() or tld.startswith("0x"):
            return "'url' must use a standard host name or IP address"
    return None


def response(status: int, body: dict):
    return {
        "statusCode": status,
        "headers": {
            "Content-Type": "application/json",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
        "body": json.dumps(body),
    }


def handler(event, _context):
    domain = event.get("requestContext", {}).get("domainName", "")

    try:
        payload = json.loads(event.get("body") or "{}")
    except json.JSONDecodeError:
        return response(400, {"error": "Request body must be valid JSON"})
    if not isinstance(payload, dict):
        return response(400, {"error": "Request body must be a JSON object"})

    error = validate_url(payload.get("url"), own_host=domain)
    if error:
        return response(400, {"error": error})

    default_ttl = int(os.environ.get("DEFAULT_TTL_DAYS", "30"))
    ttl_days = payload.get("ttl_days", default_ttl)
    if (
        not isinstance(ttl_days, int)
        or isinstance(ttl_days, bool)
        or not MIN_TTL_DAYS <= ttl_days <= MAX_TTL_DAYS
    ):
        return response(400, {"error": f"'ttl_days' must be an integer {MIN_TTL_DAYS}-{MAX_TTL_DAYS}"})

    now = int(time.time())
    expires_at = now + ttl_days * 86400

    for _ in range(MAX_ATTEMPTS):
        code = generate_code()
        try:
            # Conditional write guarantees we never overwrite an existing code.
            get_table().put_item(
                Item={
                    "code": code,
                    "long_url": payload["url"],
                    "created_at": now,
                    "expires_at": expires_at,  # DynamoDB TTL attribute
                    "clicks": 0,
                },
                ConditionExpression="attribute_not_exists(code)",
            )
        except ClientError as err:
            if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
                logger.warning("Code collision on %s, retrying", code)
                continue
            logger.exception("DynamoDB error")
            return response(500, {"error": "Internal error"})

        logger.info("Created short link %s", code)
        return response(
            201,
            {
                "code": code,
                "short_url": f"https://{domain or 'localhost'}/{code}",
                "long_url": payload["url"],
                "expires_at": expires_at,
            },
        )

    return response(500, {"error": "Could not allocate a unique code, try again"})
