"""Build the model features.

The rule that matters most: a feature may only use transactions from before the one being scored.
Two transactions on one card in the same second don't see each other, because there's no telling
which came first.

Left out on purpose: age, gender, name, ZIP, city, state, IP address, and device.
"""

import numpy as np
import pandas as pd

CATEGORIES = (
    "entertainment",
    "food_dining",
    "gas_transport",
    "grocery_net",
    "grocery_pos",
    "health_fitness",
    "home",
    "kids_pets",
    "misc_net",
    "misc_pos",
    "personal_care",
    "shopping_net",
    "shopping_pos",
    "travel",
)

# What each feature means. The order here is the column order the model sees.
FEATURES = {
    "amount": "Transaction amount in dollars",
    "hour": "Hour of the day, 0 to 23",
    "day_of_week": "Day of the week, Monday is 0",
    "is_online": "1 for an online purchase",
    "distance_from_home_km": "Distance from home to the merchant. Blank for online purchases",
    "hours_since_last": "Hours since this card's previous transaction",
    "txn_count_1h": "Transactions on this card in the past hour",
    "txn_count_24h": "Transactions on this card in the past 24 hours",
    "txn_count_7d": "Transactions on this card in the past 7 days",
    "txn_count_30d": "Transactions on this card in the past 30 days",
    "amount_sum_24h": "Dollars spent on this card in the past 24 hours",
    "amount_sum_7d": "Dollars spent on this card in the past 7 days",
    "amount_vs_avg": "Amount divided by this card's earlier average",
    "amount_vs_max": "Amount divided by this card's earlier largest purchase",
    "amount_zscore": "Standard deviations above or below this card's earlier average",
    "category_prior_count": "Earlier transactions on this card in this category",
    "amount_vs_category_avg": "Amount divided by this card's earlier average in this category",
    "merchant_prior_count": "Earlier transactions on this card at this merchant",
    **{f"category_{c}": f"1 if the category is {c}" for c in CATEGORIES},
}

HOUR = 3600
DAY = 24 * HOUR


def is_online(category: pd.Series) -> np.ndarray:
    """Sparkov marks online categories with a _net ending."""
    return category.astype(str).str.endswith("_net").to_numpy()


def distance_km(lat1, lon1, lat2, lon2) -> np.ndarray:
    """Great-circle distance."""
    lat1, lon1, lat2, lon2 = (np.radians(np.asarray(x)) for x in (lat1, lon1, lat2, lon2))
    a = (
        np.sin((lat2 - lat1) / 2) ** 2
        + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    )
    return 6371.0 * 2 * np.arcsin(np.sqrt(a))


class _History:
    """Looks up each row's earlier rows in the same group (a card, or a card and category).

    Rows are sorted by group and then time, so a row's history is one continuous slice, and
    running totals turn any count or sum over it into a subtraction.
    """

    def __init__(self, group: np.ndarray, seconds: np.ndarray, cents: np.ndarray):
        self.order = np.lexsort((seconds, group))
        g, t = group[self.order], seconds[self.order]
        # One sortable number per row: the group, then the time inside it.
        self._t = t - t.min() + 1
        self._span = int(self._t.max()) + 1
        self._g = g.astype("int64")
        self._key = self._g * self._span + self._t
        self.start = np.searchsorted(self._key, self._g * self._span, side="left")
        # First row in the same second. Everything before it is strictly earlier.
        self.end = np.searchsorted(self._key, self._key, side="left")
        self.seconds, self.group, self.cents = t, g, cents[self.order]
        # Whole cents keep the running totals exact.
        self._sum = np.concatenate([[0], np.cumsum(self.cents)])

    def window_start(self, seconds: int) -> np.ndarray:
        since = np.maximum(self._t - seconds, 0)
        return np.searchsorted(self._key, self._g * self._span + since, side="left")

    def count(self, start: np.ndarray | None = None) -> np.ndarray:
        return self.end - (self.start if start is None else start)

    def dollars(self, start: np.ndarray | None = None) -> np.ndarray:
        start = self.start if start is None else start
        return (self._sum[self.end] - self._sum[start]) / 100

    def sum_squares(self) -> np.ndarray:
        squares = np.concatenate([[0], np.cumsum(self.cents**2)])
        return (squares[self.end] - squares[self.start]) / 10_000

    def last(self, values: np.ndarray) -> np.ndarray:
        """The value on the row just before this one, or NaN if there isn't one."""
        found = values[np.maximum(self.end - 1, 0)].astype("float64")
        return np.where(self.count() > 0, found, np.nan)

    def unsort(self, values: np.ndarray) -> np.ndarray:
        """Put values back in the original row order."""
        out = np.empty_like(values)
        out[self.order] = values
        return out


def _ratio(top: np.ndarray, bottom: np.ndarray) -> np.ndarray:
    """Divide, with NaN where there's nothing to divide by. XGBoost treats NaN as missing."""
    return np.divide(top, bottom, out=np.full(len(top), np.nan), where=bottom > 0)


def build_features(df: pd.DataFrame) -> pd.DataFrame:
    """Return the features, one row per transaction, in the same order as df."""
    unknown = set(df["category"].unique()) - set(CATEGORIES)
    if unknown:
        raise ValueError(f"Unknown categories: {sorted(unknown)}")

    seconds = df["transacted_at"].to_numpy().astype("datetime64[s]").astype("int64")
    cents = np.rint(df["amount"].to_numpy() * 100).astype("int64")
    customer = df["customer_code"].to_numpy().astype("int64")
    amount = df["amount"].to_numpy()
    online = is_online(df["category"])

    out: dict[str, np.ndarray] = {
        "amount": amount,
        "hour": df["transacted_at"].dt.hour.to_numpy(),
        "day_of_week": df["transacted_at"].dt.day_of_week.to_numpy(),
        "is_online": online,
        "distance_from_home_km": np.where(
            online, np.nan, distance_km(df["lat"], df["long"], df["merch_lat"], df["merch_long"])
        ),
    }

    card = _History(customer, seconds, cents)
    out["hours_since_last"] = card.unsort((card.seconds - card.last(card.seconds)) / HOUR)
    for name, length in (("1h", HOUR), ("24h", DAY), ("7d", 7 * DAY), ("30d", 30 * DAY)):
        start = card.window_start(length)
        out[f"txn_count_{name}"] = card.unsort(card.count(start))
        if name in ("24h", "7d"):
            out[f"amount_sum_{name}"] = card.unsort(card.dollars(start))

    n, total = card.count(), card.dollars()
    mean = _ratio(total, n)
    variance = _ratio(card.sum_squares() - n * np.nan_to_num(mean) ** 2, n - 1)
    # A card with only one or two near-identical purchases has no usable spread.
    std = np.sqrt(np.where(variance > 1e-6, variance, np.nan))
    sorted_amount = card.cents / 100
    running_max = pd.Series(sorted_amount).groupby(card.group).cummax().to_numpy()
    out["amount_vs_avg"] = card.unsort(_ratio(sorted_amount, mean))
    out["amount_vs_max"] = card.unsort(sorted_amount / card.last(running_max))
    out["amount_zscore"] = card.unsort((sorted_amount - mean) / std)

    category = pd.Categorical(df["category"], categories=CATEGORIES).codes.astype("int64")
    by_category = _History(customer * len(CATEGORIES) + category, seconds, cents)
    category_avg = _ratio(by_category.dollars(), by_category.count())
    out["category_prior_count"] = by_category.unsort(by_category.count())
    out["amount_vs_category_avg"] = by_category.unsort(
        _ratio(by_category.cents / 100, category_avg)
    )

    merchant, names = pd.factorize(df["merchant"])
    by_merchant = _History(customer * len(names) + merchant, seconds, cents)
    out["merchant_prior_count"] = by_merchant.unsort(by_merchant.count())

    for i, name in enumerate(CATEGORIES):
        out[f"category_{name}"] = category == i

    return pd.DataFrame({name: out[name].astype("float32") for name in FEATURES}, index=df.index)
