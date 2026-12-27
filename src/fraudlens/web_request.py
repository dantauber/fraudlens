"""Read what the web page sent, for the Lambda functions behind API Gateway.

API Gateway wraps the page's request in an event of its own, with the JSON as text in "body". It
only needs a plain dict back, which it returns to the page as JSON.
"""

import base64
import json


def is_web_request(event: dict) -> bool:
    return "requestContext" in event


def read_body(event: dict) -> dict:
    """The JSON the page sent, or an empty dict if it isn't a JSON object."""
    body = event.get("body") or ""
    try:
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body)
        found = json.loads(body)
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}
