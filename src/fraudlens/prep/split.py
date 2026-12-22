"""Split transactions by date, so the model is always tested on newer ones than it learned from."""

import numpy as np
import pandas as pd

VALIDATION_START = pd.Timestamp("2020-04-01")
# The point where Sparkov's own train file ends and its test file begins.
TEST_START = pd.Timestamp("2020-06-21 12:14:00")
DEMO_START = pd.Timestamp("2020-12-01")

SPLITS = ("train", "validation", "test", "demo")


def assign_split(transacted_at: pd.Series) -> pd.Series:
    starts = np.array([VALIDATION_START, TEST_START, DEMO_START], dtype="datetime64[s]")
    codes = np.searchsorted(starts, transacted_at.to_numpy().astype("datetime64[s]"), side="right")
    return pd.Series(pd.Categorical.from_codes(codes, categories=SPLITS), index=transacted_at.index)
