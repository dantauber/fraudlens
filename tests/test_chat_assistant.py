"""How the chat works through a question, with stand-ins for Claude and Athena."""

import asyncio
import itertools
import json

import pytest
from fake_claude import FakeClaude, looks_up, says

from fraudlens.chat import assistant
from fraudlens.chat.assistant import AnswerFailed, answer_question
from fraudlens.lookup.runner import LookupFailed

ID = "0" * 32
CUSTOMER = "C0123456789"
MODEL = "us.anthropic.claude-opus-5-6"
SCORE = {
    "transaction_id": ID,
    "customer_id": CUSTOMER,
    "decision": "approve",
    "score": 0.0003,
    "reasons": "[]",
    "cutoffs": '{"refer": 0.113, "decline": 0.96}',
    "model_available": True,
}
GET_SCORE = ("get_score", {"transaction_id": ID})


class FakeRunner:
    def __init__(self, error=None):
        self.error, self.ran = error, []

    def run(self, query):
        self.ran.append(query.name)
        if self.error:
            raise self.error
        return [dict(SCORE)]


def ask(claude, runner=None, **options):
    options = {"model": MODEL, "transaction_id": ID, "question": "Why?"} | options
    options = {"look_up_first": False} | options  # most tests are about what Claude looks up
    return asyncio.run(answer_question(claude, runner or FakeRunner(), **options))


def test_looks_up_the_score_and_answers():
    claude, runner = FakeClaude(looks_up(GET_SCORE), says("It scored 0.000.")), FakeRunner()
    answer = ask(claude, runner)
    assert answer.text == "It scored 0.000."
    assert runner.ran == ["latest_score"]
    assert answer.queries == [{"name": "Latest score", "rows": 1, "inputs": {"transaction_id": ID}}]
    assert answer.usage["input_tokens"] == 20 and answer.usage["cache_read_input_tokens"] == 200

    first, second = claude.sent
    assert ID in first["messages"][0]["content"][0]["text"]
    assert first["messages"][0]["content"][1]["text"] == "Why?"
    result = second["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "get_score-0"
    assert json.loads(result["content"])["query"] == "latest_score"


def test_earlier_turns_never_change():
    """Bedrock rejects a request if anything before Claude's thinking was edited."""
    claude = FakeClaude(looks_up(GET_SCORE), looks_up(GET_SCORE), says("Done."))
    ask(claude)
    for before, after in itertools.pairwise(claude.sent):
        assert after["messages"][: len(before["messages"])] == before["messages"]
        assert (after["system"], after["tools"]) == (before["system"], before["tools"])
    assert claude.sent[1]["messages"][1]["content"][0].signature == "signed"


def test_looks_up_the_transaction_before_calling_claude():
    claude, runner = FakeClaude(says("It scored low.")), FakeRunner()
    first = ask(claude, runner, look_up_first=True)
    assert sorted(runner.ran) == ["latest_score", "transaction"]
    asked, calls, results = claude.sent[0]["messages"]
    assert [c["name"] for c in calls["content"]] == ["get_transaction", "get_score"]
    assert [c["id"] for c in calls["content"]] == [r["tool_use_id"] for r in results["content"]]
    assert [q["name"] for q in first.queries] == ["Transaction", "Latest score"]

    # The next question gets the same results and doesn't look them up again.
    again, runner = FakeClaude(says("Yes.")), FakeRunner()
    follow_up = {"history": first.messages, "known_queries": first.queries}
    second = ask(again, runner, question="Really?", look_up_first=True, **follow_up)
    assert runner.ran == [] and second.queries == first.queries
    messages = again.sent[0]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant", "user"]
    assert messages[:3] == [asked, calls, results]


def test_a_failed_first_lookup_is_left_to_claude():
    claude = FakeClaude(says("The lookup failed."))
    answer = ask(claude, FakeRunner(LookupFailed("Too slow.")), look_up_first=True)
    assert answer.queries == [] and len(claude.sent[0]["messages"]) == 1


def test_the_next_question_sees_the_lookups_and_not_the_thinking():
    answer = ask(FakeClaude(looks_up(GET_SCORE), says("It scored low.")))
    json.dumps(answer.messages)
    parts = [part["type"] for message in answer.messages for part in message["content"]]
    assert parts == ["text", "tool_use", "tool_result", "text"]


MADE_UP = "Los Angeles has the most, with 437 of 4,453. New York has 414."


def test_made_up_numbers_send_claude_back_to_look():
    claude = FakeClaude(says(MADE_UP), looks_up(GET_SCORE), says("It scored under 0.001."))
    answer = ask(claude)
    assert answer.text == "It scored under 0.001."
    assert claude.sent[1]["messages"][-1]["content"][0]["text"] == assistant.NOT_LOOKED_UP
    assert "437" not in json.dumps(answer.messages)


def test_numbers_made_up_twice_are_never_shown():
    answer = ask(FakeClaude(says(MADE_UP), says(MADE_UP)))
    assert answer.text == assistant.NOT_BACKED_UP and answer.declined
    assert answer.messages == []  # so the next question can't repeat them


@pytest.mark.parametrize(
    "text",
    [
        "The cutoffs are 0.113 and 0.96, or 0.1 rounded.",
        "It's 64% fraud.",
        "1. Dallas\n2. Houston\nThat's for December 5 at 11 PM.",
    ],
)
def test_real_and_worked_out_numbers_are_fine(text):
    claude = FakeClaude(looks_up(GET_SCORE), says(text))
    assert ask(claude).text == text


def test_runs_several_lookups_at_once():
    claude = FakeClaude(looks_up(GET_SCORE, GET_SCORE), says("Done."))
    answer = ask(claude)
    assert len(answer.queries) == 2
    results = claude.sent[1]["messages"][-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["get_score-0", "get_score-1"]


def test_notes_a_question_the_tools_cannot_answer():
    note = ("note_unanswered", {"missing": "weather data"})
    answer = ask(FakeClaude(looks_up(note), says("I can't look that up.")))
    assert answer.unanswered == ["weather data"]
    assert answer.queries == []


@pytest.mark.parametrize(
    ("text", "logged"),
    [
        ("I can't look up weather data.", True),
        ("The tools can\u2019t show whether the model is fair.", True),
        ("Weather data isn't available.", True),
        ("The outcome isn't known yet.", False),
        ("Dallas and Houston, with 39 each.", False),
    ],
)
def test_logs_an_unanswered_question_claude_forgot_to_note(text, logged):
    answer = ask(FakeClaude(says(text)))
    assert answer.unanswered == ([assistant.NOT_NOTED] if logged else [])


def test_a_failed_lookup_is_not_an_unanswered_question():
    claude = FakeClaude(looks_up(GET_SCORE), says("I can't check that. The lookup failed."))
    assert ask(claude, FakeRunner(LookupFailed("Too slow."))).unanswered == []


@pytest.mark.parametrize(
    "call", [GET_SCORE, ("get_score", {"transaction_id": "nope"}), ("no_such_tool", {})]
)
def test_claude_is_told_when_a_lookup_fails(call):
    claude = FakeClaude(looks_up(call), says("The lookup failed."))
    answer = ask(claude, FakeRunner(LookupFailed("The lookup took too long and was stopped.")))
    assert claude.sent[1]["messages"][-1]["content"][0]["is_error"] is True
    assert answer.queries == [] and answer.text == "The lookup failed."


def test_has_to_answer_in_the_last_round():
    rounds = assistant.MAX_ROUNDS
    claude = FakeClaude(*[looks_up(GET_SCORE)] * (rounds - 1), says("Here's what I found."))
    ask(claude)
    choices = [sent["tool_choice"]["type"] for sent in claude.sent]
    assert choices == ["auto"] * (rounds - 1) + ["none"]
    assert claude.sent[-1]["messages"][-1]["content"][-1]["text"] == assistant.OUT_OF_LOOKUPS


def test_has_to_answer_when_time_runs_out():
    claude = FakeClaude(looks_up(GET_SCORE), says("Here's what I found."))
    times = iter([0, 1, assistant.LOOKUP_SECONDS])
    ask(claude, clock=lambda: next(times))
    assert [sent["tool_choice"]["type"] for sent in claude.sent] == ["auto", "none"]


def test_a_refusal_gets_a_plain_message():
    answer = ask(FakeClaude(says("Partial", stop_reason="refusal")))
    assert answer.declined and answer.text == assistant.DECLINED


@pytest.mark.parametrize("reply", [says("Cut o", stop_reason="max_tokens"), says(), says("  ")])
def test_half_an_answer_counts_as_failed(reply):
    with pytest.raises(AnswerFailed):
        ask(FakeClaude(reply, reply))


def test_an_empty_answer_gets_one_more_try():
    claude = FakeClaude(says(), says("Yes."))
    assert ask(claude).text == "Yes."
    assert claude.sent[1]["messages"][-1]["content"][-1]["text"] == assistant.NOTHING_SAID


def test_earlier_questions_come_first():
    claude = FakeClaude(says("Yes."))
    ask(
        claude, question="Is that normal?", history=ask(FakeClaude(says("It scored low."))).messages
    )
    messages = claude.sent[0]["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert ID in messages[0]["content"][0]["text"]
    assert messages[1]["content"][0]["text"] == "It scored low."
    assert messages[2]["content"] == [{"type": "text", "text": "Is that normal?"}]


def test_haiku_gets_the_settings_it_takes():
    opus, haiku = FakeClaude(says("Hi.")), FakeClaude(says("Hi."))
    ask(opus, effort="low")
    ask(haiku, model="us.anthropic.claude-haiku-4-5-20251001-v1:0")
    assert opus.sent[0]["output_config"] == {"effort": "low"}
    assert "extra_body" not in opus.sent[0]
    assert "output_config" not in haiku.sent[0]
    assert haiku.sent[0]["extra_body"] == {"anthropic_version": "bedrock-2023-05-31"}


def test_the_prompt_follows_the_writing_rules():
    assert "\u2014" not in assistant.SYSTEM
    assert "no fraud rules" in assistant.SYSTEM
