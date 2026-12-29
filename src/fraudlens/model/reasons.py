"""Turn SHAP values into plain-language reasons.

Several features often say the same thing. A big purchase is above the customer's average and near
their largest, for example. So related features are grouped, their SHAP values are added up (SHAP
values are made to be added), and each group gets one sentence.

SHAP picks which facts matter. The sentence only states the fact, taken from the feature values.
This file uses plain Python only, so the scoring Lambda function can use it without XGBoost.
"""

from collections.abc import Callable, Mapping
from math import isnan

Values = Mapping[str, float]


def _amount(v: Values) -> str:
    amount, ratio = f"${v['amount']:,.2f}", v["amount_vs_avg"]
    if isnan(ratio):
        return f"Amount is {amount}, and this card has no earlier purchases to compare it with"
    if ratio >= 3:
        level = "far above"
    elif ratio >= 1.5:
        level = "above"
    elif ratio >= 0.5:
        level = "close to"
    else:
        level = "well below"
    times = f" ({ratio:.1f} times their average)" if ratio >= 1.5 else ""
    return f"Amount of {amount} is {level} this customer's normal{times}"


def _amount_vs_category(v: Values) -> str:
    ratio, category = v["amount_vs_category_avg"], _category(v)
    if isnan(ratio):
        return f"This is the card's first purchase in {category}"
    if ratio >= 1.5:
        return f"Amount is {ratio:.1f} times what this customer usually spends on {category}"
    if ratio >= 0.5:
        return f"Amount is close to what this customer usually spends on {category}"
    return f"Amount is below what this customer usually spends on {category}"


def _time(v: Values) -> str:
    hour = int(v["hour"])
    clock = f"{hour % 12 or 12} {'AM' if hour < 12 else 'PM'}"
    if hour >= 22 or hour < 4:
        return f"Purchase was made late at night (around {clock})"
    return f"Purchase was made around {clock}"


def _type(v: Values) -> str:
    return f"The purchase type is {_category(v)}"


def _distance(v: Values) -> str:
    km = v["distance_from_home_km"]
    if isnan(km):
        return "Online purchase, so there's no distance from home to check"
    return f"The merchant is about {km:,.0f} km from the customer's home"


def _pace(v: Values) -> str:
    hour, day = int(v["txn_count_1h"]), int(v["txn_count_24h"])
    if hour >= 2:
        return f"The card was already used {hour} times in the past hour"
    if day == 0:
        return "The card wasn't used in the past 24 hours"
    return f"The card was already used {_times(day)} in the past 24 hours"


def _recent_spending(v: Values) -> str:
    return (
        f"The card had already spent ${v['amount_sum_24h']:,.0f} in the past 24 hours "
        f"and ${v['amount_sum_7d']:,.0f} in the past 7 days"
    )


def _usual_activity(v: Values) -> str:
    return f"The card was used {_times(int(v['txn_count_30d']))} in the past 30 days"


def _familiarity(v: Values) -> str:
    if v["merchant_prior_count"] > 0:
        return f"The card was used at this merchant {_times(int(v['merchant_prior_count']))} before"
    count = int(v["category_prior_count"])
    if count == 0:
        return f"The card has no earlier purchases in {_category(v)}"
    return f"First purchase at this merchant, with {count} earlier in {_category(v)}"


def _times(n: int) -> str:
    return "once" if n == 1 else f"{n} times"


CATEGORY_NAMES = {
    "entertainment": "entertainment",
    "food_dining": "food and dining",
    "gas_transport": "gas and transport",
    "grocery_net": "online groceries",
    "grocery_pos": "store groceries",
    "health_fitness": "health and fitness",
    "home": "home goods",
    "kids_pets": "kids and pets",
    "misc_net": "miscellaneous online purchases",
    "misc_pos": "miscellaneous store purchases",
    "personal_care": "personal care",
    "shopping_net": "online shopping",
    "shopping_pos": "store shopping",
    "travel": "travel",
}


def _category(v: Values) -> str:
    return next(name for key, name in CATEGORY_NAMES.items() if v[f"category_{key}"] == 1)


# Every feature belongs to exactly one group. A test checks that none are missed.
GROUPS: dict[str, tuple[Callable[[Values], str], tuple[str, ...]]] = {
    "amount": (_amount, ("amount", "amount_vs_avg", "amount_vs_max", "amount_zscore")),
    "amount_vs_category": (_amount_vs_category, ("amount_vs_category_avg",)),
    "time": (_time, ("hour", "day_of_week")),
    "type": (_type, ("is_online", *(f"category_{c}" for c in CATEGORY_NAMES))),
    "distance": (_distance, ("distance_from_home_km",)),
    "pace": (_pace, ("hours_since_last", "txn_count_1h", "txn_count_24h")),
    "recent_spending": (_recent_spending, ("amount_sum_24h", "amount_sum_7d")),
    "usual_activity": (_usual_activity, ("txn_count_7d", "txn_count_30d")),
    "familiarity": (_familiarity, ("category_prior_count", "merchant_prior_count")),
}


def top_reasons(
    features: Values, shap: Values, count: int = 3, raised: bool = True, least: float = 0
) -> list[dict[str, str | float]]:
    """The biggest reasons for one transaction, strongest first.

    raised=True gives what pushed the score up, for a refer or decline. raised=False gives what
    kept it down, for an approval. A push has to be bigger than least to make the list, so there can
    be fewer than count.
    """
    sign = 1 if raised else -1
    pushes = {
        name: sign * sum(float(shap[f]) for f in members) for name, (_, members) in GROUPS.items()
    }
    strongest = sorted(pushes, key=pushes.get, reverse=True)[:count]
    return [
        {"code": name, "text": GROUPS[name][0](features), "push": sign * pushes[name]}
        for name in strongest
        if pushes[name] > least
    ]
