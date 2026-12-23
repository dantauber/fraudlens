"""Check the web page's sample data, so the samples don't drift from how scoring really works."""

import json
import re
from pathlib import Path

import pytest

from fraudlens.model.decision import Cutoffs, decide
from fraudlens.model.reasons import CATEGORY_NAMES, GROUPS

WEB = Path(__file__).parent.parent / "web"
STRICTNESS = ("approve", "refer", "decline")


def read_json(name: str) -> dict:
    """The JSON a sample file assigns to a window variable."""
    text = (WEB / name).read_text()
    return json.loads(text[text.index(" = ") + 3 :].rstrip().removesuffix(";"))


SAMPLES = read_json("sample-data.js")
CASES = SAMPLES["cases"]
IDS = [case["transaction"]["transaction_id"] for case in CASES]


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_decision_fits_the_score_and_rules(case):
    result = case["result"]
    allowed = decide(result["score"], Cutoffs(**result["cutoffs"]))
    assert result["model_decision"] == allowed
    if any(reason["source"] == "rule" for reason in result["reasons"]):
        allowed = max(allowed, "refer", key=STRICTNESS.index)
    assert result["decision"] == allowed


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_cases_use_real_categories_and_reason_codes(case):
    assert case["transaction"]["category"] in CATEGORY_NAMES
    codes = {r["code"] for r in case["result"]["reasons"] if r["source"] == "model"}
    assert codes <= set(GROUPS)


@pytest.mark.parametrize("case", CASES, ids=IDS)
def test_claude_never_uses_the_customers_name(case):
    answers = json.dumps(case["answers"])
    assert not any(part in answers for part in case["transaction"]["customer_name"].split())


def test_labels_are_only_in_the_answers_file():
    answers = read_json("sample-answers.js")
    assert set(answers) == set(IDS)
    for case in CASES:
        assert not {"is_fraud", "kind"} & (case["transaction"].keys() | case["result"].keys())
    assert "sample-answers.js" not in (WEB / "index.html").read_text()


def test_picks_match_the_labels():
    answers = read_json("sample-answers.js")
    assert all(answers[id] for id in SAMPLES["picks"]["fraud"])
    assert not any(answers[id] for id in SAMPLES["picks"]["tricky"])


def test_category_names_match_the_reasons():
    block = re.search(r"CATEGORY_NAMES = \{(.*?)\};", (WEB / "app.js").read_text(), re.S)
    assert dict(re.findall(r'(\w+): "([^"]+)"', block[1])) == CATEGORY_NAMES
