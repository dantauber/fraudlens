"""The lookup tools, called through MCP the way the chat will, on a small prepared data set."""

import asyncio
import json
import re
from types import SimpleNamespace
from typing import get_args

import pandas as pd
import pytest
from mcp import Client

from fraudlens.lookup import queries, tools
from fraudlens.lookup.runner import LocalRunner
from fraudlens.prep.config import PrepConfig
from fraudlens.prep.features import CATEGORIES
from fraudlens.prep.pipeline import run

SCORE = {
    "scoring_id": "a",
    "scored_at": "2026-12-28 10:00:00",
    "transaction_id": "0" * 32,
    "customer_id": "C0123456789",
    "decision": "refer",
    "score": 0.4,
    "model_decision": "refer",
    "model_available": True,
    "reasons": [{"source": "model", "code": "amount", "text": "Large amount.", "push": 1.5}],
    "cutoffs": {"refer": 0.113, "decline": 0.96},
}


@pytest.fixture(scope="module")
def prepared(raw_dir, tmp_path_factory):
    out = tmp_path_factory.mktemp("lookup") / "prepared"
    run(PrepConfig(raw_dir=raw_dir, out_dir=out), {"fraud": 10, "normal": 5, "unusual": 5})
    return out


@pytest.fixture(scope="module")
def transactions(prepared):
    files = sorted((prepared / "transactions").rglob("*.parquet"))
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)


@pytest.fixture(scope="module")
def runner(prepared, tmp_path_factory):
    scores = tmp_path_factory.mktemp("scores")
    newer = SCORE | {"scoring_id": "b", "scored_at": "2026-12-29 09:00:00", "decision": "decline"}
    down = SCORE | {
        "transaction_id": "1" * 32,
        "score": None,
        "model_decision": None,
        "model_available": False,
    }
    for number, score in enumerate((newer, SCORE, down)):
        folder = scores / f"scored_date={score['scored_at'][:10]}"
        folder.mkdir(exist_ok=True)
        (folder / f"{number}.json").write_text(json.dumps(score))
    return LocalRunner(prepared, scores)


@pytest.fixture
def call(runner):
    def call(tool, **inputs):
        async def go():
            async with Client(tools.build_server(runner)) as client:
                return await client.call_tool(tool, inputs)

        result = asyncio.run(go())
        if result.is_error:
            raise ValueError(result.content[0].text)
        return result.structured_content

    return call


def test_every_tool_is_read_only_and_described(runner):
    async def listed():
        async with Client(tools.build_server(runner)) as client:
            return (await client.list_tools()).tools

    found = asyncio.run(listed())
    assert [t.name for t in found] == list(tools.TOOLS)
    assert all(t.annotations.read_only_hint and t.description for t in found)


def test_categories_match_the_data_prep():
    assert get_args(tools.Category) == CATEGORIES


def test_a_december_transaction_never_shows_its_label(call, transactions):
    december = transactions[transactions["transacted_at"] >= "2020-12-01"].iloc[0]
    found = call("get_transaction", transaction_id=december["transaction_id"])["transaction"]
    assert found["known_outcome"] == "not known yet"
    assert found["amount"] == pytest.approx(december["amount"])
    assert found["customer_home_city"] == december["home_city"]
    assert not {"home_city", "card_token", "card_last4", "name", "is_fraud"} & found.keys()


def test_an_unknown_transaction_says_so(call):
    assert "no transaction" in call("get_transaction", transaction_id="f" * 32)["note"]


def test_the_newest_score_is_used(call):
    score = call("get_score", transaction_id="0" * 32)["score"]
    assert (score["decision"], score["times_scored"]) == ("decline", 2)
    assert score["raised_the_score"] == ["Large amount."]
    assert score["score"] == "0.400"
    assert (score["refer_cutoff"], score["decline_cutoff"]) == (0.113, 0.96)


def test_claude_is_told_when_nothing_that_raised_the_score_is_saved():
    def note_for(push):
        reasons = [{"text": "Busy card", "push": -1.6}, {"text": "Late", "push": push}]
        row = {"score": 0.1, "cutoffs": {}, "reasons": reasons, "model_available": True}
        runner = SimpleNamespace(run=lambda query: [row])
        return tools.LookupTools(runner).get_score("0" * 32)["note"]

    assert tools.NOTHING_RAISED_NOTE in note_for(-0.2)
    assert tools.NOTHING_RAISED_NOTE not in note_for(0.9)


@pytest.mark.parametrize(
    ("score", "text"),
    [(0.0003126, "under 0.001"), (0.001, "0.001"), (0.96, "0.960"), (0.9996, "over 0.999")],
)
def test_scores_are_ready_to_quote(score, text):
    assert tools._score_text(score) == text


def test_reasons_say_which_way_they_pushed():
    down = {"code": "model_unavailable", "text": "The model was unavailable"}
    saved = [{"text": "Late", "push": 1.9}, {"text": "Busy card", "push": -1.6}, down]
    assert tools._reasons(saved) == {
        "raised_the_score": ["Late"],
        "lowered_the_score": ["Busy card"],
        "reasons": ["The model was unavailable"],
    }


def test_a_score_without_the_model(call):
    score = call("get_score", transaction_id="1" * 32)["score"]
    assert score["score"] is None and score["model_available"] is False
    assert "doesn't have a saved score" in call("get_score", transaction_id="2" * 32)["note"]


def test_similar_transactions_are_earlier_and_close(call, transactions):
    one = transactions[transactions["transacted_at"] >= "2020-10-01"].iloc[0]
    found = call("find_similar_transactions", transaction_id=one["transaction_id"], limit=5)
    expected = transactions[
        (transactions["transacted_at"] < one["transacted_at"])
        & (transactions["category"] == one["category"])
        & ((transactions["amount"] - one["amount"]).abs() <= one["amount"] * 0.25)
    ]
    assert found["total_matches"] == len(expected) > 5
    assert found["total_known_fraud"] == (expected["is_fraud"] == 1).sum()
    assert len(found["transactions"]) == 5
    gaps = [abs(t["amount"] - one["amount"]) for t in found["transactions"]]
    assert gaps == sorted(gaps)
    for name in ("amount", "distance_from_home_km"):
        values = [t[name] for t in found["transactions"] if t[name] is not None]
        assert found[f"{name}_range"] == {"lowest": min(values), "highest": max(values)}


def test_search_filters_match_pandas(call, transactions):
    found = call(
        "search_transactions",
        home_city="city3",
        home_state="wa",
        is_online=True,
        min_amount=20,
        max_amount=500,
        start_date="2020-02-01",
        end_date="2020-12-05",
        limit=3,
    )
    t = transactions
    expected = t[
        (t["home_city"] == "City3")
        & t["is_online"]
        & t["amount"].between(20, 500)
        & t["transacted_at"].between("2020-02-01", "2020-12-05 23:59:59")
    ]
    assert found["total_matches"] == len(expected) > 3
    assert found["total_not_known_yet"] == expected["is_fraud"].isna().sum() > 0
    newest = expected.sort_values("transacted_at").iloc[-1]
    assert found["transactions"][0]["transaction_id"] == newest["transaction_id"]


def test_search_by_outcome_leaves_out_december(call):
    for outcome in ("fraud", "not_fraud"):
        found = call("search_transactions", outcome=outcome, start_date="2020-12-01")
        assert found["total_matches"] == 0


@pytest.mark.parametrize(
    "inputs",
    [
        {},
        {"start_date": "2020-05-02", "end_date": "2020-05-01"},
        {"customer_id": "C' OR 1=1 --"},
        {"category": "anything"},
        {"home_state": "WA", "limit": 500},
    ],
)
def test_search_refuses_bad_filters(call, inputs):
    with pytest.raises(ValueError):
        call("search_transactions", **inputs)


def test_quotes_in_text_stay_text(call):
    assert call("search_transactions", merchant="x' OR '1'='1")["total_matches"] == 0
    assert call("find_customer_id", name="' OR ''='")["customer_ids"] == []


def test_customer_history_adds_up(call, transactions):
    customer = transactions["customer_id"].iloc[0]
    mine = transactions[transactions["customer_id"] == customer]
    found = call("get_customer_history", customer_id=customer)
    assert found["total_transactions"] == len(mine)
    assert found["total_known_fraud"] == (mine["is_fraud"] == 1).sum()
    assert found["total_not_known_yet"] == mine["is_fraud"].isna().sum()
    assert found["total_amount"] == pytest.approx(mine["amount"].sum(), abs=0.1)
    assert found["overall_average_amount"] == pytest.approx(mine["amount"].mean(), abs=0.01)


def test_sharing_finds_everyone_on_a_device(call, transactions):
    users = transactions.dropna(subset=["device_id"]).groupby("device_id", observed=True)
    users = users["customer_id"].agg(lambda ids: set(ids))
    device = users.map(len).idxmax()
    found = call("find_customers_sharing", device_id=device)
    assert {c["customer_id"] for c in found["customers"]} == users[device]
    assert len(users[device]) > 1 and found["total_matches"] == len(users[device])


def test_sharing_needs_exactly_one_input(call):
    with pytest.raises(ValueError, match="not both"):
        call("find_customers_sharing")
    with pytest.raises(ValueError, match="not both"):
        call("find_customers_sharing", ip_address="198.18.0.1", device_id="dev_0123456789ab")


def test_fraud_totals_use_known_outcomes_only(call, transactions):
    known = transactions.dropna(subset=["is_fraud"])
    found = call("fraud_totals", group_by="category", min_transactions=1, limit=50)
    by_name = {g["group_name"]: g for g in found["groups"]}
    assert sum(g["transactions"] for g in by_name.values()) == len(known)
    shopping = known[known["category"] == "shopping_net"]
    assert by_name["shopping_net"]["fraud_rate_percent"] == pytest.approx(
        100 * shopping["is_fraud"].mean(), abs=0.001
    )


@pytest.mark.parametrize("group_by", queries.GROUPS)
def test_every_grouping_runs(call, group_by):
    found = call("fraud_totals", group_by=group_by, min_transactions=1)
    counts = [g["known_fraud"] for g in found["groups"]]
    assert counts and counts == sorted(counts, reverse=True)
    assert found["sorted_by"] == "fraud_count"


def test_totals_say_what_they_do_not_show(call):
    assert "don't give a cause" in call("fraud_totals", group_by="category")["note"]
    groups = call("demographic_totals", group_by="gender")
    assert "model is fair" in groups["note"] and groups["sorted_by"] == "group"


def test_fraud_totals_can_sort_by_rate(call):
    found = call("fraud_totals", group_by="category", order_by="fraud_rate", min_transactions=1)
    rates = [g["fraud_rate_percent"] for g in found["groups"]]
    assert rates == sorted(rates, reverse=True) and found["sorted_by"] == "fraud_rate"


def test_small_demographic_groups_are_left_out(call, prepared, monkeypatch):
    # No age range in the test data reaches the real minimum, and both genders do.
    assert call("demographic_totals", group_by="age_range")["groups"] == []
    assert len(call("demographic_totals", group_by="gender")["groups"]) == 2

    monkeypatch.setattr(queries, "MIN_GROUP_CUSTOMERS", 8)
    people = pd.read_parquet(prepared / "demographics" / "demographics.parquet")
    sizes = people["age_range"].value_counts()
    big = set(sizes[sizes >= 8].index)
    assert 0 < len(big) < len(sizes)
    found = call("demographic_totals", group_by="age_range")["groups"]
    assert {g["age_range"] for g in found} == big


def test_only_the_group_tool_takes_demographics(runner):
    """Nothing about one person can reach the demographics table, and it can't be filtered."""
    server_tools = asyncio.run(_tools(runner))
    inputs = server_tools["demographic_totals"].input_schema["properties"]
    assert set(inputs) == {"group_by", "category"}
    for name, tool in server_tools.items():
        if name != "demographic_totals":
            assert not re.search("gender|age_range", json.dumps(tool.input_schema)), name


async def _tools(runner):
    async with Client(tools.build_server(runner)) as client:
        return {t.name: t for t in (await client.list_tools()).tools}


def test_a_name_returns_only_an_id(call, prepared):
    person = pd.read_parquet(prepared / "customers" / "customers.parquet").iloc[0]
    found = call("find_customer_id", name=person["name"].upper())
    assert found["customer_ids"] == [person["customer_id"]]
    assert person["name"].lower() not in json.dumps(found).lower()
    wrong_city = call("find_customer_id", name=person["name"], home_city="Nowhere")
    assert wrong_city["customer_ids"] == []
