"""Turn a score into approve, refer, or decline.

This is the model's side only. scoring/rules.py adds the fraud rules. Plain Python, so the scoring
Lambda function can use it too.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Cutoffs:
    refer: float  # scores at or above this go to an analyst
    decline: float  # scores at or above this are declined without one

    def __post_init__(self) -> None:
        if not 0 < self.refer <= self.decline <= 1:
            raise ValueError("Cutoffs must be between 0 and 1, with refer at or below decline.")


def decide(score: float, cutoffs: Cutoffs) -> str:
    if score >= cutoffs.decline:
        return "decline"
    if score >= cutoffs.refer:
        return "refer"
    return "approve"
