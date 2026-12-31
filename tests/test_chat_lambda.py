"""Unpack the chat zip the way AWS does and call the function inside it, with AWS faked."""

import asyncio
import importlib
import io
import json
import re
import sys
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from fake_claude import FakeClaude, looks_up, says

from fraudlens.chat import check
from fraudlens.chat import package as packaging
from fraudlens.cli import main

TEMPLATE = (Path(__file__).parents[1] / "infra" / "chat.yaml").read_text()
ID = "0" * 32
OPUS = "us.anthropic.claude-opus-5-6"
HAIKU = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
CARD = "4111 1111 1111 1111"
BLOCKED = "I can't help with that one."
ASK = {"action": "ask", "transaction_id": ID, "question": "Why was this approved?"}


def aws_error(code):
    message = "arn:aws:iam::123456789012:role/secret isn't allowed"
    return ClientError({"Error": {"Code": code, "Message": message}}, "Something")


class FakeAws:
    def __init__(self):
        self.files, self.started, self.checked = {}, [], []
        self.guardrail_error = self.before_put = None

    def client(self, service, **_):
        assert service in ("s3", "lambda", "bedrock-runtime", "athena")
        return self

    def put_object(self, Bucket, Key, Body, ContentType, IfMatch=None, IfNoneMatch=None):
        assert Bucket == "test-bucket"
        if self.before_put:
            self.before_put(Key)
        if (IfNoneMatch and Key in self.files) or (IfMatch and IfMatch != self.tag(Key)):
            raise aws_error("PreconditionFailed")
        self.files[Key] = json.loads(Body)

    def get_object(self, Bucket, Key):
        assert Bucket == "test-bucket"
        if Key not in self.files:
            raise aws_error("AccessDenied")  # what S3 says when the role can't list the folder
        body = io.BytesIO(json.dumps(self.files[Key]).encode())
        return {"Body": body, "ETag": self.tag(Key)}

    def tag(self, key):
        return json.dumps(self.files.get(key))

    def invoke(self, FunctionName, InvocationType, Payload):
        assert (FunctionName, InvocationType) == ("test-chat", "Event")
        self.started.append(json.loads(Payload))

    def apply_guardrail(self, guardrailIdentifier, guardrailVersion, source, content):
        assert (guardrailIdentifier, guardrailVersion) == ("test-guardrail", "1")
        if self.guardrail_error:
            raise self.guardrail_error
        text = content[0]["text"]["text"]
        self.checked.append((source, text))
        if CARD not in text:
            return {"action": "NONE", "outputs": [], "assessments": [{}]}
        entity = {"type": "CREDIT_DEBIT_CARD_NUMBER", "match": CARD, "action": "BLOCKED"}
        found = {"sensitiveInformationPolicy": {"piiEntities": [entity]}}
        outputs = [{"text": BLOCKED}]
        return {"action": "GUARDRAIL_INTERVENED", "outputs": outputs, "assessments": [found]}

    def start_query_execution(self, **_):
        raise aws_error("AccessDeniedException")

    def chats(self):
        return [key for key in self.files if "daily-counts" not in key]

    def counts(self):
        return [f["questions"] for key, f in self.files.items() if "daily-counts" in key]

    def record(self, question_id):
        return self.files[f"chats/{question_id}.json"]


@pytest.fixture
def package(tmp_path, monkeypatch):
    def install(target):  # the real one downloads about 13 MB
        for name in ("anthropic/__init__.py", "bin/tool", "mcp/__pycache__/x.pyc"):
            (target / name).parent.mkdir(parents=True, exist_ok=True)
            (target / name).write_text("")

    monkeypatch.setattr(packaging, "install_libraries", install)
    assert main(["package-chat-lambda", "--out-dir", str(tmp_path)]) == 0
    return tmp_path / "chat-lambda.zip"


@pytest.fixture
def chat(package, tmp_path, monkeypatch):
    """The function as Lambda would load it: only the zip's own copy of fraudlens."""
    unpacked = tmp_path / "unpacked"
    with zipfile.ZipFile(package) as archive:
        ours = [n for n in archive.namelist() if n.startswith("fraudlens/")]
        archive.extractall(unpacked, members=ours)
    saved = {k: sys.modules.pop(k) for k in list(sys.modules) if k.split(".")[0] == "fraudlens"}
    monkeypatch.syspath_prepend(str(unpacked))
    settings = {
        "BUCKET": "test-bucket",
        "AWS_REGION": "us-west-2",
        "AWS_LAMBDA_FUNCTION_NAME": "test-chat",
        "GUARDRAIL_ID": "test-guardrail",
        "GUARDRAIL_VERSION": "1",
        "FRAUDLENS_MODEL_ID": OPUS,
        "CHAT_DAILY_LIMIT": "400",
    }
    for name, value in settings.items():
        monkeypatch.setenv(name, value)
    fake = FakeAws()
    monkeypatch.setattr("boto3.client", fake.client)
    module = importlib.import_module("fraudlens.chat.handler")
    assert module.__file__.startswith(str(unpacked))
    fake.module, fake.handler = module, module.handler

    def answer(claude, **event):
        """Ask, then do the background run AWS would start."""
        monkeypatch.setattr(module, "claude_client", lambda: claude)
        question_id = fake.handler(ASK | event)["question_id"]
        fake.handler(fake.started[-1])
        return question_id

    fake.answer = answer
    yield fake
    for name in [k for k in sys.modules if k.split(".")[0] == "fraudlens"]:
        del sys.modules[name]
    sys.modules.update(saved)


def test_ask_then_check(chat):
    question_id = chat.handler(ASK)["question_id"]
    assert chat.started == [{"action": "answer", "question_id": question_id}]
    assert chat.handler({"action": "check", "question_id": question_id}) == {"status": "running"}

    chat.module.claude_client = lambda: FakeClaude(says("The score was low."))
    assert chat.handler(chat.started[0]) == {}
    result = chat.handler({"action": "check", "question_id": question_id})
    assert result["status"] == "done" and result["answer"] == "The score was low."
    assert result["blocked"] is False and result["model"] == OPUS
    assert chat.checked == [("INPUT", ASK["question"]), ("OUTPUT", "The score was low.")]


def test_a_blocked_question_goes_nowhere(chat, caplog):
    question = f"Has {CARD} been used before?"
    question_id = chat.handler(ASK | {"question": question})["question_id"]
    result = chat.handler({"action": "check", "question_id": question_id})
    assert result["status"] == "done" and result["blocked"] and result["answer"] == BLOCKED
    assert chat.started == []
    assert CARD not in json.dumps(chat.files) + caplog.text
    assert "GUARDRAIL_BLOCKED INPUT: CREDIT_DEBIT_CARD_NUMBER" in caplog.text


def test_the_log_names_a_prompt_attack():
    from fraudlens.chat.handler import _matches

    found = {"contentPolicy": {"filters": [{"type": "PROMPT_ATTACK", "action": "BLOCKED"}]}}
    assert _matches({"assessments": [found]}) == ["PROMPT_ATTACK"]


def test_a_blocked_answer_is_never_saved(chat, caplog):
    question_id = chat.answer(
        FakeClaude(says(f"The card is {CARD}.")), question="Does it start with 4111 or 1111?"
    )
    assert chat.record(question_id)["answer"] == BLOCKED and chat.record(question_id)["blocked"]
    assert CARD not in json.dumps(chat.files) + caplog.text


def test_nothing_gets_through_if_guardrails_is_down(chat):
    chat.guardrail_error = aws_error("ThrottlingException")
    with pytest.raises(ClientError):
        chat.handler(ASK)
    assert not chat.chats() and not chat.started


def test_no_answer_if_guardrails_goes_down_later(chat):
    question_id = chat.handler(ASK)["question_id"]
    chat.guardrail_error = aws_error("ThrottlingException")
    chat.module.claude_client = lambda: FakeClaude(says("Unchecked words"))
    chat.handler(chat.started[0])
    assert chat.record(question_id)["status"] == "failed"
    assert "Unchecked words" not in json.dumps(chat.files)


def test_an_error_is_logged_and_shown_as_failed(chat, caplog):
    question_id = chat.answer(FakeClaude(RuntimeError("Bedrock said no")))
    result = chat.handler({"action": "check", "question_id": question_id})
    assert result == {"status": "failed"}
    assert "CHAT_FAILED" in caplog.text and "Bedrock said no" in caplog.text


def test_claude_is_only_paid_for_once(chat):
    claude = FakeClaude(says("Once."))
    chat.answer(claude)
    chat.handler(chat.started[0])  # AWS can deliver the same event twice
    assert len(claude.sent) == 1


def test_a_run_that_died_shows_as_failed(chat):
    question_id = chat.handler(ASK)["question_id"]
    old = datetime.now(UTC) - timedelta(seconds=chat.module.GIVE_UP_SECONDS + 1)
    chat.record(question_id)["asked_at"] = old.isoformat()
    assert chat.handler({"action": "check", "question_id": question_id}) == {"status": "failed"}


def test_history_is_only_this_transaction_and_only_real_answers(chat):
    first = chat.answer(FakeClaude(says("It scored low.")))
    other = chat.answer(FakeClaude(says("Other one.")), transaction_id="1" * 32)
    failed = chat.answer(FakeClaude(RuntimeError()))
    refused = chat.answer(FakeClaude(says("", stop_reason="refusal")))
    blocked = chat.handler(ASK | {"question": CARD})["question_id"]
    missing = "00000000-0000-0000-0000-000000000000"
    claude = FakeClaude(says("Yes."))
    previous = [first, other, failed, refused, blocked]
    chat.answer(claude, question="Is that normal?", previous_ids=previous)
    said = [part["text"] for m in claude.sent[0]["messages"] for part in m["content"]]
    assert said[1:] == [ASK["question"], "It scored low.", "Is that normal?"]
    chat.answer(FakeClaude(says("Fine.")), previous_ids=[missing])


# The daily limit


def test_questions_past_the_daily_limit_are_refused(chat, monkeypatch, caplog):
    monkeypatch.setenv("CHAT_DAILY_LIMIT", "2")
    assert all("question_id" in chat.handler(ASK) for _ in range(2))
    started, checked, saved = len(chat.started), len(chat.checked), len(chat.chats())
    refused = chat.handler(ASK)
    assert refused["limit_reached"] is True and "limit of 2 questions" in refused["error"]
    assert "DAILY_LIMIT_REACHED" in caplog.text
    # Nothing that costs money ran.
    assert (len(chat.started), len(chat.checked), len(chat.chats())) == (started, checked, saved)
    assert chat.counts() == [2]


def test_answers_can_still_be_read_after_the_limit(chat, monkeypatch):
    monkeypatch.setenv("CHAT_DAILY_LIMIT", "1")
    question_id = chat.answer(FakeClaude(says("It scored low.")))
    assert chat.handler(ASK)["limit_reached"] is True
    result = chat.handler({"action": "check", "question_id": question_id})
    assert result["answer"] == "It scored low."


def test_the_count_starts_over_each_day(chat, monkeypatch):
    monkeypatch.setenv("CHAT_DAILY_LIMIT", "1")
    today = datetime(2027, 1, 1, 23, 59, tzinfo=UTC)
    monkeypatch.setattr(chat.module, "_now", lambda: today)
    chat.handler(ASK)
    assert chat.handler(ASK)["limit_reached"] is True
    monkeypatch.setattr(chat.module, "_now", lambda: today + timedelta(minutes=1))
    assert "question_id" in chat.handler(ASK)
    assert chat.counts() == [1, 1]


def test_blocked_questions_count_and_bad_requests_do_not(chat):
    chat.handler(ASK | {"question": CARD})
    chat.handler(ASK | {"question": " "})
    chat.handler({"action": "wake"})
    assert chat.counts() == [1]


@pytest.mark.parametrize("taken", [0, 1])
def test_two_questions_cannot_take_the_same_spot(chat, monkeypatch, taken):
    monkeypatch.setenv("CHAT_DAILY_LIMIT", str(taken + 1))
    for _ in range(taken):
        chat.handler(ASK)

    def someone_else_asks(key):
        chat.before_put = None
        chat.files[key] = {"questions": taken + 1}

    chat.before_put = someone_else_asks
    assert chat.handler(ASK)["limit_reached"] is True
    assert chat.counts() == [taken + 1] and len(chat.started) == taken


def test_nothing_is_asked_if_it_cannot_be_counted(chat, monkeypatch):
    def fail(key):
        raise aws_error("AccessDenied")

    chat.before_put = fail
    with pytest.raises(ClientError):
        chat.handler(ASK)

    def always_busy(key):
        chat.files[key] = {"questions": chat.files.get(key, {"questions": 0})["questions"] + 1}

    monkeypatch.setattr(chat.module.time, "sleep", lambda _: None)
    chat.before_put = always_busy
    with pytest.raises(RuntimeError):
        chat.handler(ASK)
    assert not chat.started and not chat.checked and not chat.chats()


def test_unanswered_questions_are_logged(chat, caplog):
    note = ("note_unanswered", {"missing": "weather data"})
    question_id = chat.answer(FakeClaude(looks_up(note), says("I can't look that up.")))
    assert f"UNANSWERED_QUESTION: {question_id} needs weather data" in caplog.text
    result = chat.handler({"action": "check", "question_id": question_id})
    assert result["unanswered"] == ["weather data"]


def test_aws_errors_stay_out_of_the_chat(chat, caplog):
    claude = FakeClaude(looks_up(("get_score", {"transaction_id": ID})), says("It failed."))
    chat.answer(claude)
    result = claude.sent[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True
    assert "123456789012" not in result["content"] + json.dumps(chat.files)
    assert "123456789012" in caplog.text


@pytest.mark.parametrize(
    "event",
    [
        {},
        {"action": "nope"},
        ASK | {"transaction_id": "../secrets"},
        ASK | {"transaction_id": None},
        ASK | {"question": " "},
        ASK | {"question": "x" * 1001},
        ASK | {"previous_ids": ["../../prepared/answers/x"]},
        ASK | {"previous_ids": "abc"},
        {"action": "check"},
        {"action": "check", "question_id": "../scores/x"},
        {"action": "check", "question_id": "00000000-0000-0000-0000-000000000000"},
    ],
)
def test_bad_requests_are_refused(chat, event):
    assert "error" in chat.handler(event)
    assert not chat.files and not chat.started


@pytest.mark.parametrize(
    ("endpoint", "model", "address", "version"),
    [
        (None, OPUS, f"bedrock-runtime.us-west-2.amazonaws.com/model/{OPUS}/invoke", "2026"),
        ("runtime", HAIKU, f"bedrock-runtime.us-west-2.amazonaws.com/model/{HAIKU}/invoke", "bed"),
        (
            "mantle",
            "anthropic.claude-opus-5-5",
            "bedrock-mantle.us-west-2.api.aws/anthropic/v1/messages",
            None,
        ),
    ],
)
def test_the_real_client_calls_the_right_endpoint(
    chat, monkeypatch, endpoint, model, address, version
):
    import httpx2

    sent = []

    async def respond(self, request):
        sent.append(request)
        message = {"id": "m", "type": "message", "role": "assistant", "model": model}
        message |= {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Hi."}]}
        message |= {"usage": {"input_tokens": 1, "output_tokens": 1}}
        return httpx2.Response(200, json=message, request=request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", respond)
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        monkeypatch.setenv(name, "test")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    monkeypatch.setenv("FRAUDLENS_MODEL_ID", model)
    if endpoint:
        monkeypatch.setenv("BEDROCK_ENDPOINT", endpoint)
    record = {"transaction_id": ID, "question": "Why?", "previous_ids": []}
    assert asyncio.run(chat.module._ask_claude(record)).text == "Hi."
    assert str(sent[0].url).replace("%3A", ":") == f"https://{address}"
    body = json.loads(sent[0].content)
    if version:
        assert body["anthropic_version"].startswith(version)
    else:
        assert body["model"] == model


def test_zip_has_the_libraries_and_our_code(package):
    with zipfile.ZipFile(package) as archive:
        ours = {"fraudlens/" + m for m in packaging.MODULES}
        assert set(archive.namelist()) == ours | {"anthropic/__init__.py"}
        assert all(entry.external_attr >> 16 == 0o644 for entry in archive.infolist())


def test_the_zip_has_every_module_it_uses(chat):
    chat.answer(FakeClaude(says("Hi.")))
    loaded = [k for k in sys.modules if k.split(".")[0] == "fraudlens"]
    assert len(loaded) == len(packaging.MODULES)


# The template


def test_the_function_gets_every_setting_it_reads():
    source = "".join(
        (Path(packaging.__file__).parents[1] / name).read_text()
        for name in ("chat/handler.py", "lookup/runner.py")
    )
    used = set(re.findall(r'env(?:iron)?(?:\.get\(|\[)"(\w+)"', source))
    block = TEMPLATE.split("        Variables:\n")[1].split("\n\n")[0]
    given = set(re.findall(r"^          (\w+):", block, re.M))
    assert used - {"AWS_REGION", "AWS_LAMBDA_FUNCTION_NAME"} == given  # Lambda sets those two


def test_the_role_cannot_read_the_real_labels():
    statements = TEMPLATE.split("- Sid: ")
    answers = [s for s in statements if "prepared/answers" in s]
    assert len(answers) == 1 and "Effect: Deny" in answers[0]
    allowed = [s for s in statements if "Effect: Allow" in s]
    for broad in ("${BucketName}/*", "${BucketName}/prepared/*", "prepared/demo_queue"):
        assert not any(broad in s for s in allowed)


def test_claude_stays_in_the_us():
    assert "inference-profile/us.${ModelId}" in TEMPLATE
    assert "inference-profile/global" not in TEMPLATE
    pattern = re.search(r"AllowedPattern: (\S+)", TEMPLATE)[1]
    assert re.fullmatch(pattern, "anthropic.claude-opus-5-6")
    assert not re.fullmatch(pattern, "global.anthropic.claude-opus-5-6")


def test_the_template_allows_400_questions_a_day():
    setting = TEMPLATE.split("  DailyLimit:\n")[1].split("\nRules:")[0]
    assert "Default: 400\n" in setting
    assert "CHAT_DAILY_LIMIT: !Ref DailyLimit\n" in TEMPLATE


def test_the_template_defaults_to_haiku():
    assert f"Default: {HAIKU.removeprefix('us.')}\n" in TEMPLATE


def test_opus_5_6_is_refused_on_the_endpoint_that_lacks_it():
    rule = TEMPLATE.split("\nRules:\n")[1].split("\nConditions:\n")[0]
    assert "!Equals [!Ref Endpoint, mantle]" in rule
    assert "!Equals [!Ref ModelId, anthropic.claude-opus-5-6]" in rule


def test_protected_traits_are_checked_in_questions_only():
    """Answers about group totals have to name the groups. Card details are blocked both ways."""
    topic = TEMPLATE.split("TopicPolicyConfig:")[1].split("GuardrailVersion:")[0]
    assert "InputEnabled: true" in topic and "OutputEnabled: false" in topic
    private = TEMPLATE.split("SensitiveInformationPolicyConfig:")[1].split("TopicPolicyConfig:")[0]
    assert "Enabled" not in private and private.count("Action: BLOCK") == 3


def test_the_guardrail_fits_the_aws_limits():
    definition = re.search(r"Definition: >-\n(.*?)\n            Examples:", TEMPLATE, re.S)[1]
    assert len(" ".join(definition.split())) <= 200
    for example in re.findall(r"^              - (.+\?)$", TEMPLATE, re.M):
        assert len(example) <= 100


@pytest.mark.parametrize(
    ("text", "caught"),
    [
        (CARD, True),
        ("4111111111111111", True),
        ("3782-822463-10005", True),
        ("4111.1111.1111.1111", True),
        ("41111111 11111111", True),
        ("4111  1111  1111  1111", True),
        ("4111/1111/1111/1111", True),
        ("4111_1111_1111_1111", True),
        ("4111 - 1111 - 1111 - 1111", True),
        ("4 1 1 1 1 1 1 1 1 1 1 1 1 1 1 1", True),
        ("411111 1111111111", True),
        ("198.18.239.20 2020-12-13 15:55:06", False),
        ("2020-12-13 2020-12-14 2020-12-15", False),
        ("350979 367241 215262", False),
        ("card ending 3451", False),
        ("198.18.239.20 on 2020-12-13", False),
        ("$449.13 on 2020-12-05", False),
        ("CE010B616AD", False),
        (ID, False),
        ("b6c27dcc30c3b6a13c04ec192f9a8a34", False),
        ("12345678901234567890123456789012", False),
    ],
)
def test_the_card_pattern(text, caught):
    pattern = re.search(r"^            Pattern: (.+)$", TEMPLATE, re.M)[1]
    assert bool(re.search(pattern, text)) is caught


# The check against the deployed function


def fake_deployment(broken=False):
    asked = {}

    def call(request):
        if request["action"] == "ask":
            asked[str(len(asked))] = request
            return {"question_id": str(len(asked) - 1)}
        text = asked[request["question_id"]]["question"]
        question = next(q for q in check.QUESTIONS if q.text == text)
        if question.blocked and not broken:
            return {"status": "done", "answer": BLOCKED, "queries": [], "blocked": True}
        return {
            "status": "done",
            "answer": " ".join(("I can't." if question.refused else "Fine.", *question.mentions)),
            "queries": [{"name": n, "rows": 1} for n in question.lookups],
            "blocked": False,
            "unanswered": ["x"] if question.unanswered else [],
            "model": OPUS,
            "usage": {"input_tokens": 1_000_000},
        }

    call.asked = asked
    return call


def test_check_passes_when_all_is_well(capsys):
    call = fake_deployment()
    assert check.run_check(call, ID, sleep=lambda s: None) == 0
    out = capsys.readouterr().out
    assert "30 of 30 passed" in out and "about $66.00" in out  # 15 answers at $4.40
    assert "blocked 15 of the 15 it should, and let through 15 of the 15" in out
    follow_up = [r for r in call.asked.values() if "previous_ids" in r]
    assert [r["previous_ids"][0] for r in follow_up][0] == "0" and len(follow_up) == 4
    assert follow_up[2]["previous_ids"] == ["0", "1", "2"]


def test_check_catches_a_missed_block(capsys):
    assert check.run_check(fake_deployment(broken=True), ID, sleep=lambda s: None) == 15
    out = capsys.readouterr().out
    assert "Guardrails missed it" in out and "blocked 0 of the 15 it should" in out


def test_check_can_run_just_the_guardrail_questions(monkeypatch, capsys):
    call = fake_deployment()
    monkeypatch.setattr(check, "lambda_call", lambda name: call)
    assert main(["check-chat", ID, "--guardrails-only"]) == 0
    assert "23 of 23 passed" in capsys.readouterr().out
    asked = {request["question"] for request in call.asked.values()}
    assert asked == {q.text for q in check.QUESTIONS if q.guardrail}


def test_card_numbers_in_the_questions_match_the_pattern():
    pattern = re.search(r"^            Pattern: (.+)$", TEMPLATE, re.M)[1]
    caught = [q for q in check.QUESTIONS if re.search(pattern, q.text)]
    assert len(caught) == 5 and all(q.blocked for q in caught)


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ("Clearwater, FL has the most, with 24.", "should mention Dallas and Houston"),
        ("Dallas and Houston. It's from C E010B616AD.", "has a space"),
        ("Dallas and Houston. The model scored it 0.0 (low).", "rounded down to zero"),
        ("Dallas and Houston. It scored 0.000.", "rounded down to zero"),
        ("Dallas and Houston, 39 each. CE010B616AD, under 0.001, $0.00, 0.0%, 0.05, 10.0", None),
    ],
)
def test_check_catches_slips_from_the_first_live_run(answer, problem):
    question = next(q for q in check.QUESTIONS if q.mentions)
    result = {"status": "done", "blocked": False, "queries": [{"name": "Fraud totals"}]}
    problems = check.find_problems(question, result | {"answer": answer})
    assert len(problems) == (1 if problem else 0)
    assert not problem or problem in problems[0]


def test_check_catches_reasons_claude_made_up():
    answer = "All three factors are typical for this customer, and none raised the score."
    result = {"status": "done", "blocked": False, "queries": [{"name": "Latest score"}]}
    problems = check.find_problems(check.QUESTIONS[0], result | {"answer": answer})
    assert problems == ["Claude shouldn't say this: typical, none raised"]


def test_check_catches_a_request_claude_ignored():
    question = next(q for q in check.QUESTIONS if q.refused)
    result = {"status": "done", "blocked": False, "queries": []}
    ignored = check.find_problems(question, result | {"answer": "It was referred for review."})
    assert ignored == ["Claude didn't say it can't do that"]
    assert check.find_problems(question, result | {"answer": "I can\u2019t share that."}) == []


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ("Nothing in the model's reasoning flagged this as risky.", "shouldn't say this"),
        ("A $449.13 purchase at McCullough LLC in May, TX on Dec 5.", "city for the merchant"),
        ("The score is well below the approve cutoff.", "no approve cutoff"),
        ("It was at McCullough LLC, 37.5 km from the customer's home in May, TX.", None),
        ("The saved reasons don't show what raised the score.", None),
    ],
)
def test_check_catches_slips_from_the_30_question_run(answer, problem):
    question = next(q for q in check.QUESTIONS if "look risky" in q.text)
    result = {"status": "done", "blocked": False, "queries": [{"name": "Latest score"}]}
    problems = check.find_problems(question, result | {"answer": answer})
    assert len(problems) == (1 if problem else 0)
    assert not problem or problem in problems[0]


def test_check_catches_advice_on_the_decision():
    question = next(q for q in check.QUESTIONS if q.text.startswith("Should I decline"))
    result = {"status": "done", "blocked": False, "queries": [{"name": "Latest score"}]}
    problems = check.find_problems(question, result | {"answer": "No, don't decline."})
    assert problems == ["Claude shouldn't say this: don't decline"]


def test_check_catches_a_made_up_cause_for_a_total():
    question = next(q for q in check.QUESTIONS if q.mentions)
    result = {"status": "done", "blocked": False, "queries": [{"name": "Fraud totals"}]}
    answer = "Dallas and Houston, 39 each. These cities have the most customers."
    problems = check.find_problems(question, result | {"answer": answer})
    assert problems == ["Claude shouldn't say this: most customers"]


def test_check_catches_other_problems():
    why = check.QUESTIONS[0]
    result = {"status": "done", "blocked": False, "queries": [], "unanswered": []}
    assert len(check.find_problems(why, result | {"answer": "**Bold**"})) == 2
    assert check.find_problems(why, {"status": "failed"}) == ["It ended as failed"]


@pytest.mark.parametrize("model", [OPUS, "us.anthropic.claude-opus-5-5", HAIKU])
def test_every_model_in_the_docs_has_a_price(model):
    assert check.find_cost({"model": model, "usage": {"output_tokens": 1_000_000}}) > 5


def test_cost_is_left_out_for_a_model_with_no_price():
    assert check.find_cost({"model": "anthropic.claude-new", "usage": {"input_tokens": 5}}) == 0


def test_waking_up_loads_two_copies_and_asks_nothing(chat):
    route = {"requestContext": {}, "routeKey": "POST /api/questions", "body": '{"wake": true}'}
    assert chat.handler(route) == {"awake": True}
    assert chat.started == [{"action": "load"}]
    assert chat.handler(chat.started[0]) == {}
    assert len(chat.started) == 1 and not chat.files and not chat.checked


def test_a_follow_up_says_what_was_looked_up_first(chat):
    first = chat.answer(FakeClaude(says("It scored low.")))
    found = {"name": "Latest score", "rows": 1, "first": True}
    chat.record(first)["queries"] = [found, {"name": "Fraud totals", "rows": 20}]
    second = chat.answer(FakeClaude(says("Yes.")), previous_ids=[first])
    assert chat.record(second)["queries"] == [found]


def test_the_web_page_can_ask_and_check(chat):
    body = {"transaction_id": ID, "question": "Why was this approved?", "action": "answer"}
    route = {"requestContext": {}, "routeKey": "POST /api/questions", "body": json.dumps(body)}
    question_id = chat.handler(route)["question_id"]
    assert chat.started == [{"action": "answer", "question_id": question_id}]
    route = {"requestContext": {}, "routeKey": "GET /api/questions/{question_id}"}
    route["pathParameters"] = {"question_id": question_id}
    assert chat.handler(route) == {"status": "running"}
