"""Pick the approve / refer / decline cutoffs. Only ever called with validation data.

Two goals set the two cutoffs:

- Decline: at least 99% of what the model declines on its own must be fraud. That's what keeps
  automatic declines to very high scores.
- Refer: at least 95% of fraud must be declined or sent to an analyst. Going lower catches a bit
  more, but the extra cases are mostly good transactions.
"""

import math

import numpy as np

from fraudlens.model.decision import Cutoffs

DECLINE_PRECISION = 0.99
CATCH_TARGET = 0.95


def pick_cutoffs(scores: np.ndarray, is_fraud: np.ndarray) -> Cutoffs:
    # Walk down from the highest score, keeping count of the fraud found so far.
    order = np.argsort(-scores, kind="stable")
    ranked = scores[order].astype("float64")
    fraud_found = np.cumsum(is_fraud[order])
    precision = fraud_found / np.arange(1, len(ranked) + 1)
    caught = fraud_found / fraud_found[-1]
    # Tied scores can't be split by a cutoff, so only the last row of each tie counts.
    usable = np.append(ranked[1:] != ranked[:-1], True)

    precise_enough = np.flatnonzero(usable & (precision >= DECLINE_PRECISION))
    if not len(precise_enough):
        raise ValueError(f"No cutoff gets decline precision to {DECLINE_PRECISION:.0%}.")
    decline = ranked[precise_enough[-1]]
    refer = ranked[np.flatnonzero(usable & (caught >= CATCH_TARGET))[0]]

    # Three decimals are easier to talk about. Rounding decline up and refer down only makes the
    # model more careful.
    decline = min(math.ceil(decline * 1000) / 1000, 1.0)
    refer = max(math.floor(refer * 1000) / 1000, 0.001)
    return Cutoffs(refer=min(refer, decline), decline=decline)
