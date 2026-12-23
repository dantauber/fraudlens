"""Measure how the model and its cutoffs do on a set of labeled transactions.

Accuracy isn't here on purpose. Fraud is about 0.5% of transactions, so a model that approves
everything would be 99.5% accurate and catch nothing.
"""

import numpy as np
from sklearn.metrics import average_precision_score

from fraudlens.model.decision import Cutoffs


def measure(scores: np.ndarray, is_fraud: np.ndarray, cutoffs: Cutoffs) -> dict:
    declined = scores >= cutoffs.decline
    referred = (scores >= cutoffs.refer) & ~declined
    flagged = declined | referred
    good = ~is_fraud

    def count(mask: np.ndarray) -> int:
        return int(mask.sum())

    return {
        "rows": len(scores),
        "fraud": count(is_fraud),
        "good": count(good),
        # Average precision, the usual way to sum up a precision-recall curve in one number.
        "pr_auc": float(average_precision_score(is_fraud, scores)),
        "fraud_declined": count(declined & is_fraud),
        "fraud_referred": count(referred & is_fraud),
        "fraud_approved": count(~flagged & is_fraud),
        "good_declined": count(declined & good),
        "good_referred": count(referred & good),
        "good_approved": count(~flagged & good),
        "decline_precision": _share(count(declined & is_fraud), count(declined)),
        "decline_recall": _share(count(declined & is_fraud), count(is_fraud)),
        "flagged_precision": _share(count(flagged & is_fraud), count(flagged)),
        "flagged_recall": _share(count(flagged & is_fraud), count(is_fraud)),
        "review_rate": _share(count(referred), len(scores)),
    }


def _share(part: int, whole: int) -> float:
    return part / whole if whole else 0.0
