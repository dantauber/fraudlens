"""The scoring Lambda function.

It gets one transaction from the demo queue, calls the SageMaker endpoint, decides from the score,
saves the result to S3, and returns it with the reasons.

Request:   {"pick": "random"}, or {"transaction_id": "..."} for a certain one from the queue
Response:  {"transaction": {...}, "result": {...}}, or {"error": "..."}

The web page sends the same request through API Gateway, as POST /api/score.

If the model can't be reached, the transaction goes to an analyst, so nothing is approved without a
score. The result says so, and the error is logged.

It never reads the answers folder, and its IAM role can't either. That's also why it can't pick a
fraud case on request: only the answers know which ones those are. The customer's name is in the
response for the analyst's screen, but not in the saved result, which Claude's tools will read.
"""

import io
import json
import logging
import math
import os
import random
import uuid
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

import boto3
import pyarrow.parquet as pq
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from fraudlens.model.decision import Cutoffs, decide
from fraudlens.model.reasons import GROUPS, top_reasons
from fraudlens.web_request import is_web_request, read_body

MODEL_DOWN = {
    "source": "model",
    "code": "model_unavailable",
    "text": "The model was unavailable, so there's no score and an analyst needs to review this",
}

log = logging.getLogger()
log.setLevel(logging.INFO)

# Pushes add up to the log of the odds, so 0.5 raises the odds of fraud by about 1.6 times. Anything
# less isn't worth showing next to an approval.
NOTABLE_PUSH = 0.5
QUEUE_KEY = "prepared/demo_queue/queue.parquet"
CUSTOMERS_KEY = "prepared/customers/customers.parquet"
FEATURES = [feature for _, members in GROUPS.values() for feature in members]
SHOWN = (
    "transaction_id",
    "customer_id",
    "card_last4",
    "merchant",
    "category",
    "amount",
    "is_online",
    "distance_from_home_km",
    "home_city",
    "home_state",
    "ip_address",
    "device_id",
)


def handler(event: dict, context: object = None) -> dict:
    if is_web_request(event):
        event = read_body(event)
    queue = load_queue()
    if event.get("wake") is True:
        return wake(queue)
    transaction_id = event.get("transaction_id")
    if transaction_id is None:
        if event.get("pick") != "random":
            return {"error": 'Send a transaction_id, or "pick": "random".'}
        transaction_id = random.choice(list(queue))
    row = queue.get(transaction_id) if isinstance(transaction_id, str) else None
    if row is None:
        return {"error": "That transaction isn't in the demo queue."}

    result = score_transaction(row, load_cutoffs())
    save(result)
    transaction = {name: row[name] for name in SHOWN}
    transaction["transacted_at"] = row["transacted_at"].isoformat()
    transaction["customer_name"] = load_names().get(row["customer_id"])
    return {"transaction": transaction, "result": result}


def wake(queue: dict[str, dict]) -> dict:
    """Start the model with a throwaway request, so the first real score is quick. Saves nothing."""
    load_names()
    return {"awake": call_model(model_inputs(next(iter(queue.values())))) is not None}


def model_inputs(row: dict) -> dict[str, float | None]:
    return {name: None if _blank(row[name]) else float(row[name]) for name in FEATURES}


def score_transaction(row: dict, cutoffs: Cutoffs) -> dict:
    # A blank is None in the request to the endpoint and NaN for the reasons.
    sent = model_inputs(row)
    features = {name: math.nan if value is None else value for name, value in sent.items()}

    prediction = call_model(sent)
    if prediction:
        score = prediction["score"]
        decision = model_decision = decide(score, cutoffs)
        top = top_reasons(features, prediction["shap"], raised=decision != "approve")
        if decision == "approve":
            # Show the analyst what pointed the other way too, if it was big enough to matter.
            top += top_reasons(features, prediction["shap"], count=2, least=NOTABLE_PUSH)
        reasons = [{"source": "model", **reason} for reason in top]
    else:
        score = model_decision = None
        decision, reasons = "refer", [MODEL_DOWN]

    now = datetime.now(UTC)
    return {
        "scoring_id": str(uuid.uuid4()),
        "scored_at": now.strftime("%Y-%m-%d %H:%M:%S"),  # UTC, in the format Athena reads
        "transaction_id": row["transaction_id"],
        "customer_id": row["customer_id"],
        "decision": decision,
        "score": score,
        "model_decision": model_decision,
        "model_available": prediction is not None,
        "reasons": reasons,
        "cutoffs": {"refer": cutoffs.refer, "decline": cutoffs.decline},
    }


def call_model(features: dict) -> dict | None:
    """The score and SHAP values, or None if the endpoint is down, missing, or answers oddly."""
    try:
        response = _sagemaker().invoke_endpoint(
            EndpointName=os.environ["ENDPOINT_NAME"],
            ContentType="application/json",
            Body=json.dumps({"features": features}),
        )
        prediction = json.loads(response["Body"].read())
        score = float(prediction["score"])
        shap = {name: float(prediction["shap"][name]) for name in FEATURES}
        if not 0 <= score <= 1:
            raise ValueError(f"The score {score} isn't between 0 and 1.")
    except (BotoCoreError, ClientError, ValueError, KeyError, TypeError):
        log.exception("MODEL_UNAVAILABLE: sent to an analyst without a score")
        return None
    return {"score": score, "shap": shap}


def save(result: dict) -> None:
    """One small JSON file per result, in a folder per day so Athena can skip the other days."""
    day = result["scored_at"][:10]
    _s3().put_object(
        Bucket=os.environ["BUCKET"],
        Key=f"scores/scored_date={day}/{result['scoring_id']}.json",
        Body=json.dumps(result).encode(),
        ContentType="application/json",
    )
    log.info("Scored %s: %s", result["transaction_id"], result["decision"])


# Lambda reuses a running copy for later requests, so these are only loaded once per copy.
@cache
def load_queue() -> dict[str, dict]:
    return {row["transaction_id"]: row for row in _read_table(QUEUE_KEY)}


@cache
def load_names() -> dict[str, str]:
    return {row["customer_id"]: row["name"] for row in _read_table(CUSTOMERS_KEY)}


@cache
def load_cutoffs() -> Cutoffs:
    return Cutoffs(**json.loads(Path(__file__).with_name("cutoffs.json").read_text()))


def _read_table(key: str) -> list[dict]:
    body = _s3().get_object(Bucket=os.environ["BUCKET"], Key=key)["Body"].read()
    return pq.read_table(io.BytesIO(body)).to_pylist()


@cache
def _s3():
    return boto3.client("s3")


@cache
def _sagemaker():
    # A serverless endpoint can take a while to wake up, so give it up to a minute, twice.
    config = Config(connect_timeout=5, read_timeout=60, retries={"total_max_attempts": 2})
    return boto3.client("sagemaker-runtime", config=config)


def _blank(value: object) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))
