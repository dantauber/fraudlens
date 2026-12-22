"""Features may only look backward. These check the fast version against a slow, obvious one."""

import numpy as np
import pandas as pd
import pytest

from fraudlens.prep.features import FEATURES, build_features


def make_transactions(rows=600, seed=3):
    rng = np.random.default_rng(seed)
    # Few cards and a coarse clock, so there are plenty of ties and busy hours.
    minutes = np.sort(rng.integers(0, 60 * 24 * 45, rows)) // 20 * 20
    category = rng.choice(["grocery_pos", "shopping_net", "travel"], rows)
    return pd.DataFrame(
        {
            "transacted_at": pd.Timestamp("2020-01-01") + pd.to_timedelta(minutes, unit="min"),
            "customer_code": rng.integers(0, 5, rows),
            "category": pd.Categorical(category),
            "merchant": pd.Categorical(rng.choice(["A", "B", "C"], rows)),
            "amount": rng.integers(100, 90_000, rows) / 100,
            "lat": 47.0,
            "long": -122.0,
            "merch_lat": 48.0,
            "merch_long": -122.0,
        }
    )


def slow_features(df, i):
    row = df.loc[i]
    past = df[(df.customer_code == row.customer_code) & (df.transacted_at < row.transacted_at)]
    age = row.transacted_at - past.transacted_at
    same_category = past[past.category == row.category]
    day, week = (past[age <= pd.Timedelta(days=d)] for d in (1, 7))
    return {
        "hours_since_last": age.min() / pd.Timedelta(hours=1) if len(past) else np.nan,
        "txn_count_1h": (age <= pd.Timedelta(hours=1)).sum(),
        "txn_count_24h": len(day),
        "txn_count_7d": len(week),
        "txn_count_30d": (age <= pd.Timedelta(days=30)).sum(),
        "amount_sum_24h": day.amount.sum(),
        "amount_sum_7d": week.amount.sum(),
        "amount_vs_avg": row.amount / past.amount.mean(),
        "amount_vs_max": row.amount / past.amount.max(),
        "amount_zscore": (row.amount - past.amount.mean()) / past.amount.std(),
        "category_prior_count": len(same_category),
        "amount_vs_category_avg": row.amount / same_category.amount.mean(),
        "merchant_prior_count": (past.merchant == row.merchant).sum(),
    }


def test_matches_slow_version():
    df = make_transactions()
    assert df.duplicated(["customer_code", "transacted_at"]).any()
    fast = build_features(df)
    slow = pd.DataFrame([slow_features(df, i) for i in df.index])
    pd.testing.assert_frame_equal(
        fast[slow.columns].astype("float64"), slow.astype("float64"), rtol=1e-4
    )


def test_later_transactions_change_nothing():
    df = make_transactions()
    whole = build_features(df)
    cut = df.transacted_at < df.transacted_at.iloc[300]
    pd.testing.assert_frame_equal(whole[cut], build_features(df[cut]))


def test_row_order_does_not_matter():
    df = make_transactions()
    shuffled = df.sample(frac=1, random_state=1)
    pd.testing.assert_frame_equal(
        build_features(df), build_features(shuffled).sort_index(), check_exact=True
    )


def test_first_transaction_has_no_history():
    first = build_features(make_transactions()).iloc[0]
    assert first["txn_count_30d"] == 0
    assert np.isnan(first["amount_vs_avg"]) and np.isnan(first["hours_since_last"])


def test_distance_is_blank_online():
    df = make_transactions()
    distance = build_features(df)["distance_from_home_km"]
    online = df.category == "shopping_net"
    assert distance[online].isna().all()
    assert distance[~online].to_numpy() == pytest.approx(111.2, abs=0.1)  # one degree north


def test_personal_details_are_not_features():
    banned = ("age", "gender", "name", "zip", "city", "state", "ip", "device", "fraud", "dob")
    for feature in FEATURES:
        assert not set(feature.split("_")) & set(banned), feature


def test_unknown_category_stops():
    df = make_transactions(10).assign(category=pd.Categorical(["crypto"] * 10))
    with pytest.raises(ValueError, match="crypto"):
        build_features(df)
