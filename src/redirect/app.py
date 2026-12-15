"""GET /{code} - redirect to the original URL and count the click.

Responses:
    302 redirect (Location header)
    400 malformed code
    404 unknown code
    410 link has expired (DynamoDB TTL deletes lag by up to ~48h)
"""

import json
import logging
import os
import re
import time

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger()
logger.setLevel(logging.INFO)

CODE_PATTERN = re.compile(r"^[A-Za-z0-9]{4,12}$")

_table = None


def get_table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _table


def response(status: int, body: dict):
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json", "X-Content-Type-Options": "nosniff"},
        "body": json.dumps(body),
    }


def handler(event, _context):
    code = (event.get("pathParameters") or {}).get("code", "")
    if not CODE_PATTERN.match(code):
        return response(400, {"error": "Invalid code"})

    try:
        # One atomic call: increments the counter AND fails if the item is missing,
        # so a lookup + click count costs a single DynamoDB request.
        result = get_table().update_item(
            Key={"code": code},
            UpdateExpression="ADD clicks :one",
            ConditionExpression="attribute_exists(code)",
            ExpressionAttributeValues={":one": 1},
            ReturnValues="ALL_NEW",
        )
    except ClientError as err:
        if err.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return response(404, {"error": "Link not found"})
        logger.exception("DynamoDB error")
        return response(500, {"error": "Internal error"})

    item = result["Attributes"]
    if int(item["expires_at"]) < int(time.time()):
        return response(410, {"error": "Link has expired"})

    logger.info("Redirecting %s (click #%s)", code, item["clicks"])
    return {
        "statusCode": 302,
        # 302, not 301: browsers cache 301s and later clicks would never be counted.
        "headers": {
            "Location": item["long_url"],
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer",
        },
        "body": "",
    }
