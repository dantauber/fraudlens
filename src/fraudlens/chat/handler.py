"""The chat Lambda function.

An answer can take longer than a web request is allowed to, so asking and answering are separate.
"ask" checks the question, saves it, starts a second run of this function in the background, and
returns an ID right away. The page then uses "check" until the answer is ready.

Ask:    {"action": "ask", "transaction_id": "...", "question": "...", "previous_ids": ["..."]}
        returns {"question_id": "..."}
Check:  {"action": "check", "question_id": "..."}
        returns {"status": "running" | "done" | "failed"}, and when it's done, the answer and the
        lookups behind it
Answer: {"action": "answer", "question_id": "..."} is only for the function to call itself.
Wake:   {"action": "wake"} gets the function ready, so the first answer doesn't wait for it to load.
        It calls itself with "load", because asking and answering run in two copies.

previous_ids is optional. It holds earlier questions about the same transaction, oldest first, so
Claude can follow a conversation. Their text comes from S3 and not from the browser.

The web page reaches this through API Gateway: POST /api/questions asks, and
GET /api/questions/{question_id} checks. {"wake": true} in place of a question wakes it.

Guardrails checks the question before anything is saved or sent to Claude, and checks the answer
before anyone sees it. A blocked question is never stored, since it could hold a card number.

CHAT_DAILY_LIMIT is the most questions it takes in a day, from everyone together. The day starts at
midnight UTC. Past the limit, "ask" returns an error with "limit_reached", and nothing is sent to
Guardrails or Claude.
"""

import asyncio
import json
import logging
import os
import random
import re
import time
import uuid
from datetime import UTC, datetime
from functools import cache

import boto3
from botocore.exceptions import ClientError

from fraudlens.web_request import is_web_request, read_body

log = logging.getLogger()
log.setLevel(logging.INFO)

MAX_QUESTION = 1000
MAX_PREVIOUS = 5
ANSWER_SECONDS = 85  # the page gives up after 90
COUNT_TRIES = 10  # how many times to try again when questions arrive at the same moment
GIVE_UP_SECONDS = 130  # longer than the function's own time limit, so the run must be over
# S3 says AccessDenied for a missing file, because the role can't list the chats folder.
MISSING = ("NoSuchKey", "AccessDenied")
TRANSACTION_ID = re.compile(r"[0-9a-f]{32}")


def handler(event: dict, context: object = None) -> dict:
    if is_web_request(event):
        event = from_web(event)
    action = event.get("action")
    if action == "ask":
        return ask(event)
    if action == "check":
        return check(event)
    if action == "answer":
        return answer(event)
    if action == "wake":
        return wake()
    if action == "load":
        return load_libraries()
    return {"error": 'The action has to be "ask" or "check".'}


def from_web(event: dict) -> dict:
    """The route picks the action, so the page can't start an "answer" run itself."""
    if event["routeKey"].startswith("POST "):
        body = read_body(event)
        return {"action": "wake"} if body.get("wake") is True else body | {"action": "ask"}
    return {"action": "check", "question_id": event["pathParameters"]["question_id"]}


def wake() -> dict:
    _start({"action": "load"})
    load_libraries()
    return {"awake": True}


def load_libraries() -> dict:
    """The slow part of a first answer. Nothing here calls Claude or Athena."""
    from fraudlens.chat import assistant  # noqa: F401

    _runner()
    claude_client()
    _bedrock()
    return {}


def ask(event: dict) -> dict:
    transaction_id, question = event.get("transaction_id"), event.get("question")
    previous_ids = event.get("previous_ids") or []
    if not isinstance(transaction_id, str) or not TRANSACTION_ID.fullmatch(transaction_id):
        return {"error": "Send a transaction_id."}
    if not isinstance(question, str) or not question.strip():
        return {"error": "Send a question."}
    question = question.strip()
    if len(question) > MAX_QUESTION:
        return {"error": f"Keep the question under {MAX_QUESTION:,} characters."}
    if not isinstance(previous_ids, list) or not all(_is_id(i) for i in previous_ids):
        return {"error": "previous_ids has to be a list of question IDs."}
    limit = int(os.environ["CHAT_DAILY_LIMIT"])
    if not count_question(limit):
        log.warning("DAILY_LIMIT_REACHED: %d questions", limit)
        message = f"The chat has reached its limit of {limit:,} questions for today. "
        message += "It starts again at midnight UTC."
        return {"error": message, "limit_reached": True}

    record = {
        "question_id": str(uuid.uuid4()),
        "transaction_id": transaction_id,
        "asked_at": _now().isoformat(),
        "blocked": False,
    }
    blocked = check_guardrail("INPUT", question)
    if blocked:
        save(record | {"status": "done", "blocked": True, "answer": blocked, "queries": []})
        return {"question_id": record["question_id"]}

    record |= {"status": "running", "question": question}
    record["previous_ids"] = previous_ids[-MAX_PREVIOUS:]
    save(record)
    _start({"action": "answer", "question_id": record["question_id"]})
    return {"question_id": record["question_id"]}


def count_question(limit: int) -> bool:
    """Add one to today's count, or return False if it's already at the limit.

    S3 only accepts the new count if nobody else changed the file since it was read, so two
    questions at the same moment can't both take the last spot. If the count can't be saved this
    raises, so no question goes through uncounted.
    """
    key = f"chats/daily-counts/{_now():%Y-%m-%d}.json"
    for attempt in range(COUNT_TRIES):
        try:
            found = _s3().get_object(Bucket=os.environ["BUCKET"], Key=key)
            count = json.loads(found["Body"].read())["questions"]
            unchanged = {"IfMatch": found["ETag"]}
        except ClientError as error:
            if error.response["Error"]["Code"] not in MISSING:
                raise
            count, unchanged = 0, {"IfNoneMatch": "*"}  # the first question of the day
        if count >= limit:
            return False
        try:
            _s3().put_object(
                Bucket=os.environ["BUCKET"],
                Key=key,
                Body=json.dumps({"questions": count + 1}).encode(),
                ContentType="application/json",
                **unchanged,
            )
            return True
        except ClientError as error:
            code = error.response["Error"]["Code"]
            if code not in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise
        time.sleep(random.uniform(0, 0.05 * (attempt + 1)))
    raise RuntimeError("Too many questions arrived at once to count this one")


def _start(event: dict) -> None:
    """Run this function again in the background."""
    _lambda().invoke(
        FunctionName=os.environ["AWS_LAMBDA_FUNCTION_NAME"],
        InvocationType="Event",
        Payload=json.dumps(event),
    )


def check(event: dict) -> dict:
    record = load(event.get("question_id"))
    if record is None:
        return {"error": "There's no question with that ID."}
    status = record["status"]
    if status == "running":
        # If the function ran out of time or memory, nothing was left to mark it as failed.
        waited = (_now() - datetime.fromisoformat(record["asked_at"])).total_seconds()
        return {"status": "failed" if waited > GIVE_UP_SECONDS else "running"}
    if status == "failed":
        return {"status": "failed"}
    shown = ("status", "answer", "queries", "blocked", "unanswered", "model", "usage")
    return {name: record[name] for name in shown if name in record}


def answer(event: dict) -> dict:
    record = load(event.get("question_id"))
    # Lambda can deliver a background event twice. Claude should only be paid for once.
    if record is None or record["status"] != "running" or "started_at" in record:
        log.warning("Skipped a question that was missing or already picked up")
        return {}
    record["started_at"] = _now().isoformat()
    save(record)
    try:
        reply = asyncio.run(_ask_claude(record))
        blocked = check_guardrail("OUTPUT", reply.text)
    except Exception:
        log.exception("CHAT_FAILED: %s", record["question_id"])
        save(record | {"status": "failed"})
        return {}
    for missing in reply.unanswered:
        log.warning("UNANSWERED_QUESTION: %s needs %s", record["question_id"], missing)
    save(
        record
        | {
            "status": "done",
            "finished_at": _now().isoformat(),
            "answer": blocked or reply.text,
            "queries": reply.queries,
            "messages": [] if blocked else reply.messages,
            "blocked": bool(blocked),
            "declined": reply.declined,
            "unanswered": reply.unanswered,
            "model": os.environ["FRAUDLENS_MODEL_ID"],
            "usage": reply.usage,
        }
    )
    log.info("Answered %s with %d lookups", record["question_id"], len(reply.queries))
    return {}


async def _ask_claude(record: dict):
    # Slow to import, and "ask" and "check" don't need them.
    from fraudlens.chat.assistant import answer_question

    history, known_queries = load_history(record)
    async with asyncio.timeout(ANSWER_SECONDS):
        async with claude_client() as claude:
            return await answer_question(
                claude,
                _runner(),
                model=os.environ["FRAUDLENS_MODEL_ID"],
                transaction_id=record["transaction_id"],
                question=record["question"],
                history=history,
                known_queries=known_queries,
                effort=os.environ.get("CLAUDE_EFFORT") or "medium",
            )


def claude_client():
    """Bedrock has two endpoints for Claude, with separate limits. BEDROCK_ENDPOINT picks one."""
    from anthropic import AsyncAnthropicBedrock, AsyncAnthropicBedrockMantle

    clients = {"runtime": AsyncAnthropicBedrock, "mantle": AsyncAnthropicBedrockMantle}
    client = clients[os.environ.get("BEDROCK_ENDPOINT") or "runtime"]
    return client(aws_region=os.environ["AWS_REGION"], timeout=60)


def load_history(record: dict) -> tuple[list[dict], list[dict]]:
    """The messages from earlier questions, and the lookups that ran before Claude was called."""
    messages, known_queries = [], []
    for question_id in record["previous_ids"]:
        earlier = load(question_id)
        if earlier is None or earlier["transaction_id"] != record["transaction_id"]:
            continue
        if earlier["status"] == "done" and not earlier["blocked"] and not earlier["declined"]:
            messages += earlier.get("messages", [])
            known_queries = [q for q in earlier["queries"] if q.get("first")] or known_queries
    return messages, known_queries


def check_guardrail(source: str, text: str) -> str | None:
    """The message to show instead if Guardrails blocked the text, or None if it's fine.

    If Guardrails can't be reached this raises, so nothing gets through unchecked.
    """
    response = _bedrock().apply_guardrail(
        guardrailIdentifier=os.environ["GUARDRAIL_ID"],
        guardrailVersion=os.environ["GUARDRAIL_VERSION"],
        source=source,
        content=[{"text": {"text": text}}],
    )
    if response["action"] != "GUARDRAIL_INTERVENED":
        return None
    # The full assessment repeats the text it matched, so only the kinds of matches get logged.
    log.warning("GUARDRAIL_BLOCKED %s: %s", source, ", ".join(_matches(response)) or "unknown")
    return response["outputs"][0]["text"]


def _matches(response: dict) -> list[str]:
    found = []
    for assessment in response.get("assessments", []):
        found += [t["name"] for t in assessment.get("topicPolicy", {}).get("topics", [])]
        found += [f["type"] for f in assessment.get("contentPolicy", {}).get("filters", [])]
        private = assessment.get("sensitiveInformationPolicy", {})
        found += [e["type"] for e in private.get("piiEntities", [])]
        found += [r["name"] for r in private.get("regexes", [])]
    return found


def save(record: dict) -> None:
    _s3().put_object(
        Bucket=os.environ["BUCKET"],
        Key=f"chats/{record['question_id']}.json",
        Body=json.dumps(record).encode(),
        ContentType="application/json",
    )


def load(question_id: object) -> dict | None:
    if not _is_id(question_id):
        return None
    try:
        found = _s3().get_object(Bucket=os.environ["BUCKET"], Key=f"chats/{question_id}.json")
    except ClientError as error:
        if error.response["Error"]["Code"] in MISSING:
            log.warning("Couldn't read question %s: %s", question_id, error)
            return None
        raise
    return json.loads(found["Body"].read())


def _is_id(value: object) -> bool:
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value
    except ValueError:
        return False


def _now() -> datetime:
    return datetime.now(UTC)


@cache
def _s3():
    return boto3.client("s3")


@cache
def _lambda():
    return boto3.client("lambda")


@cache
def _bedrock():
    return boto3.client("bedrock-runtime")


@cache
def _runner():
    """Kept between questions, so each one doesn't have to connect to Athena again."""
    from fraudlens.lookup.runner import AthenaRunner

    runner = AthenaRunner.from_env()
    runner.timeout = 20
    return runner
