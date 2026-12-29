"""The reasons have to be true, cover every feature, and point the right way."""

import math

import pytest

from fraudlens.model.reasons import CATEGORY_NAMES, GROUPS, top_reasons
from fraudlens.prep.features import CATEGORIES, FEATURES

NO_PUSH = dict.fromkeys(FEATURES, 0.0)


def transaction(category="shopping_net", **changes):
    """An ordinary $50 purchase, with any changes on top."""
    values = dict.fromkeys(FEATURES, 0.0) | {
        "amount": 50.0,
        "hour": 14.0,
        "amount_vs_avg": 1.0,
        "amount_vs_max": 0.2,
        "amount_vs_category_avg": 1.0,
        "distance_from_home_km": 40.0,
        "category_prior_count": 6.0,
        f"category_{category}": 1.0,
    }
    return values | changes


def text_for(group, **changes):
    member = GROUPS[group][1][0]
    return top_reasons(transaction(**changes), NO_PUSH | {member: 1.0})[0]["text"]


def test_every_feature_is_in_exactly_one_group():
    grouped = [feature for _, members in GROUPS.values() for feature in members]
    assert sorted(grouped) == sorted(FEATURES)
    assert set(CATEGORY_NAMES) == set(CATEGORIES)


def test_related_features_are_added_up():
    # Neither amount feature is the biggest alone, but together they are.
    shap = NO_PUSH | {"amount_vs_avg": 1.0, "amount_vs_max": 1.0, "hour": 1.5}
    reasons = top_reasons(transaction(amount_vs_avg=6.2), shap)
    assert [r["code"] for r in reasons] == ["amount", "time"]
    assert reasons[0]["push"] == 2.0
    assert reasons[0]["text"] == (
        "Amount of $50.00 is far above this customer's normal (6.2 times their average)"
    )


def test_direction():
    shap = NO_PUSH | {"amount": 2.0, "hour": -1.0}
    assert [r["code"] for r in top_reasons(transaction(), shap)] == ["amount"]
    lowered = top_reasons(transaction(), shap, raised=False)
    assert [(r["code"], r["push"]) for r in lowered] == [("time", -1.0)]


def test_small_pushes_can_be_left_out():
    shap = NO_PUSH | {"amount": 2.0, "hour": 0.3}
    assert [r["code"] for r in top_reasons(transaction(), shap, least=0.5)] == ["amount"]


def test_returns_only_the_strongest():
    shap = dict.fromkeys(FEATURES, 1.0) | {"txn_count_24h": 50.0}
    reasons = top_reasons(transaction(), shap, count=2)
    assert len(reasons) == 2
    assert reasons[0]["code"] == "pace"


@pytest.mark.parametrize(
    ("group", "changes", "expected"),
    [
        # SHAP can point at an amount that isn't high. The sentence still has to be true.
        ("amount", {"amount_vs_avg": 0.2}, "well below this customer's normal"),
        ("amount", {"amount_vs_avg": math.nan}, "no earlier purchases"),
        ("amount_vs_category", {"amount_vs_category_avg": math.nan}, "first purchase in online"),
        ("time", {"hour": 23.0}, "late at night (around 11 PM)"),
        ("time", {"hour": 0.0}, "late at night (around 12 AM)"),
        ("time", {"hour": 12.0}, "around 12 PM"),
        ("distance", {"distance_from_home_km": math.nan}, "Online purchase"),
        ("pace", {"txn_count_24h": 1.0}, "used once in the past 24 hours"),
        ("familiarity", {"category_prior_count": 0.0}, "no earlier purchases in online shopping"),
    ],
)
def test_wording(group, changes, expected):
    assert expected in text_for(group, **changes)


@pytest.mark.parametrize("category", CATEGORIES)
def test_every_group_has_wording_for_every_category(category):
    for sentence, _ in GROUPS.values():
        assert sentence(transaction(category=category))
