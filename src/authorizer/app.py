"""Lambda authorizer for POST /shorten (HTTP API, payload v2, simple responses).

Compares the `x-api-key` request header with a SecureString parameter in SSM
Parameter Store. It fails closed: any error, missing key, or weak key means deny.
"""

import hmac
import logging
import os
import time

import boto3

logger = logging.getLogger()
logger.setLevel(logging.INFO)

CACHE_SECONDS = 300  # how long a warm container keeps the key (also bounds rotation lag)
MIN_KEY_LENGTH = 32

_ssm = None
_cache = {"key": None, "fetched_at": 0.0}


def get_ssm():
    global _ssm
    if _ssm is None:
        _ssm = boto3.client("ssm")
    return _ssm


def get_expected_key() -> str:
    now = time.monotonic()
    if _cache["key"] is None or now - _cache["fetched_at"] > CACHE_SECONDS:
        result = get_ssm().get_parameter(Name=os.environ["API_KEY_PARAMETER"], WithDecryption=True)
        _cache["key"] = result["Parameter"]["Value"]
        _cache["fetched_at"] = now
    return _cache["key"]


def handler(event, _context):
    supplied = (event.get("headers") or {}).get("x-api-key", "")  # v2 payload lower-cases headers

    try:
        expected = get_expected_key()
    except Exception:
        logger.exception("Could not load the API key parameter")
        return {"isAuthorized": False}

    if len(expected) < MIN_KEY_LENGTH:
        logger.error("Configured API key is shorter than %d characters; denying all requests", MIN_KEY_LENGTH)
        return {"isAuthorized": False}

    # Constant-time comparison avoids leaking how many leading characters matched.
    authorized = bool(supplied) and hmac.compare_digest(supplied.encode(), expected.encode())
    if not authorized:
        logger.warning("Rejected request with missing or invalid API key")
    return {"isAuthorized": authorized}
