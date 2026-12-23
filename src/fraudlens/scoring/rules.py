"""The fraud rules, and how they combine with the model's score.

A rule looks at the same features as the model and either fires or doesn't. Its action is "refer"
or "decline", and the strictest result wins, so a rule can never turn a decline into an approval.

Every rule refers for now, because none has earned an automatic decline. Three of them are mostly
wrong on the validation data. large_new_category was right all 54 times there, but only a third of
the time on the training data. `fraudlens check-rules` shows the validation numbers.

Plain Python only, so the scoring Lambda function can use it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from fraudlens.model.decision import Cutoffs, decide

Values = Mapping[str, float]
STRICTNESS = ("approve", "refer", "decline")


@dataclass(frozen=True)
class Rule:
    code: str
    name: str
    action: str  # "refer" or "decline"
    fires: Callable[[Values], bool]


def _late_night(v: Values) -> bool:
    return v["hour"] >= 22 or v["hour"] < 4


# A blank feature is NaN, and any comparison with NaN is False, so a rule can't fire on a blank.
RULES = (
    Rule(
        "large_for_customer",
        "Amount is $500 or more and at least 10 times this customer's average",
        "refer",
        lambda v: v["amount"] >= 500 and v["amount_vs_avg"] >= 10,
    ),
    Rule(
        "large_late_night",
        "Purchase of $500 or more between 10 PM and 4 AM",
        "refer",
        lambda v: v["amount"] >= 500 and _late_night(v),
    ),
    Rule(
        "rapid_use",
        "Card was already used 4 or more times in the past hour",
        "refer",
        lambda v: v["txn_count_1h"] >= 4,
    ),
    Rule(
        "large_new_category",
        "First purchase of this type on the card, for $200 or more",
        "refer",
        lambda v: v["amount"] >= 200 and v["category_prior_count"] == 0,
    ),
)


def fired_rules(features: Values, rules: tuple[Rule, ...] = RULES) -> list[Rule]:
    return [rule for rule in rules if rule.fires(features)]


def combine(score: float | None, fired: list[Rule], cutoffs: Cutoffs) -> str:
    """The final decision. With no score, because the model is down, only the rules count."""
    decisions = [rule.action for rule in fired]
    decisions.append("approve" if score is None else decide(score, cutoffs))
    return max(decisions, key=STRICTNESS.index)
