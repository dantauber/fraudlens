"""The answers Lambda function, for the reveal and the Fraud and Tricky picks.

This is the only function whose role can read true labels, and only the ones for the demo queue.
Scoring and Claude can't read them, and neither of them ever calls this.

GET /api/demo-picks/{pick}                      returns {"transaction_id": "..."}
GET /api/transactions/{transaction_id}/answer   returns {"is_fraud": true or false}

A pick returns only an ID, so the page doesn't get the label until the analyst reveals it.
"""

import io
import logging
import os
import random
from functools import cache

import boto3
import pyarrow.parquet as pq

log = logging.getLogger()
log.setLevel(logging.INFO)

ANSWERS_KEY = "prepared/answers/demo_queue/answers.parquet"
# What the page calls each pick, and what the data prep job calls it.
PICKS = {"fraud": "fraud", "tricky": "unusual"}


def handler(event: dict, context: object = None) -> dict:
    sent = event["pathParameters"]
    if "pick" in sent:
        return pick(sent["pick"])
    return reveal(sent["transaction_id"])


def pick(name: str) -> dict:
    if name not in PICKS:
        return {"error": "The pick has to be fraud or tricky."}
    matches = [i for i, row in load_answers().items() if row["kind"] == PICKS[name]]
    return {"transaction_id": random.choice(matches)}


def reveal(transaction_id: str) -> dict:
    row = load_answers().get(transaction_id)
    if row is None:
        return {"error": "That transaction isn't in the demo queue."}
    log.info("Revealed %s", transaction_id)
    return {"is_fraud": bool(row["is_fraud"])}


@cache
def load_answers() -> dict[str, dict]:
    found = boto3.client("s3").get_object(Bucket=os.environ["BUCKET"], Key=ANSWERS_KEY)
    rows = pq.read_table(io.BytesIO(found["Body"].read())).to_pylist()
    return {row["transaction_id"]: row for row in rows}
