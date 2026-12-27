"""Write the results report. Every number in it comes from the saved training and test files."""

from pathlib import Path

from fraudlens.model.cutoffs import CATCH_TARGET, DECLINE_PRECISION


def write_report(path: Path, training: dict, metrics: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_report(training, metrics))


def build_report(training: dict, metrics: dict) -> str:
    whole, without = metrics["all"], metrics["without_fraud_only_cards"]
    validation, cutoffs, best = training["validation"], training["cutoffs"], training["best"]
    refer, decline = cutoffs["refer"], cutoffs["decline"]
    return f"""# Fraud model results

> Written by `fraudlens evaluate`. Don't edit it by hand, since the next run replaces it.

These results are for simulated data (Sparkov), so they show that the approach works on this
dataset. They don't predict how it would do on real card fraud.

## On the test set

The test set is {whole["rows"]:,} transactions from June 21 to November 2020, all newer than
anything the model was trained or tuned on. {whole["fraud"]:,} of them are fraud
({whole["fraud"] / whole["rows"]:.2%}).

{_results_table({"All cards": whole, "Without fraud-only cards": without})}

**Fraud-only cards:** {metrics["fraud_only_cards"]} cards in the test set have nothing but fraud on
them in the whole dataset. That's a quirk of Sparkov. A real card would have normal purchases too,
so the second column leaves those cards out.

How to read the rows:

- **PR-AUC** sums up how well the model ranks fraud above good transactions, from 0 to 1. Random
  guessing would score about {whole["fraud"] / whole["rows"]:.3f} here.
- **Precision** is how much of what was flagged is really fraud.
- **Recall** is how much of the fraud was flagged.
- Accuracy is left out because approving everything would be
  {whole["good"] / whole["rows"]:.1%} accurate and catch no fraud.

## The cutoffs

| Decision | Score |
|---|---|
| Decline | {decline:.3f} or higher |
| Refer to an analyst | {refer:.3f} up to {decline:.3f} |
| Approve | Below {refer:.3f} |

They were picked on the validation set, before the test set was scored, to meet two goals:

- At least {DECLINE_PRECISION:.0%} of automatic declines are fraud.
- At least {CATCH_TARGET:.0%} of fraud is declined or sent to an analyst.

The rules aren't built yet, so these decisions come from the model score alone.

{_results_table({"Validation": validation, "Test": whole})}

{_goal_check(whole)}

## Tuning

Every setting was trained on the training set and graded on the validation set.

{_candidates_table(training["candidates"], best)}

A model that only sees the amount, hour, and purchase type gets a validation PR-AUC of
{training["simple_model_pr_auc"]:.3f}, against {best["pr_auc"]:.3f} for the full model. Sparkov's
fraud follows simple patterns, which is a big part of why the scores are this high.

XGBoost {training["xgboost_version"]}.

## Example reasons

The middle-scoring validation transaction from each decision. Reasons for a decline or a referral
are what pushed the score up. Reasons for an approval are what kept it down.

{_examples(training["examples"])}
"""


def _results_table(columns: dict[str, dict]) -> str:
    def of(part: int, whole: int) -> str:
        return f"{part:,} of {whole:,} ({part / whole:.2%})" if whole else "none"

    rows = {
        "PR-AUC": lambda m: f"{m['pr_auc']:.3f}",
        "Fraud declined automatically (recall)": lambda m: of(m["fraud_declined"], m["fraud"]),
        "Fraud sent to an analyst": lambda m: of(m["fraud_referred"], m["fraud"]),
        "Fraud approved by mistake": lambda m: of(m["fraud_approved"], m["fraud"]),
        "Fraud declined or referred (recall)": lambda m: f"{m['flagged_recall']:.1%}",
        "Precision of automatic declines": lambda m: f"{m['decline_precision']:.1%}",
        "Precision of declines and referrals": lambda m: f"{m['flagged_precision']:.1%}",
        "Good transactions declined": lambda m: _one_in(m["good_declined"], m["good"]),
        "Cases for an analyst": lambda m: of(m["fraud_referred"] + m["good_referred"], m["rows"]),
    }
    lines = [f"| | {' | '.join(columns)} |", "|---|" + "---|" * len(columns)]
    for label, value in rows.items():
        lines.append(f"| {label} | {' | '.join(value(m) for m in columns.values())} |")
    return "\n".join(lines)


def _one_in(part: int, whole: int) -> str:
    return f"{part:,} of {whole:,} (1 in {whole // part:,})" if part else f"0 of {whole:,}"


def _goal_check(test: dict) -> str:
    def verdict(result: float, goal: float) -> str:
        return f"{result:.1%} against a goal of {goal:.0%}, {'met' if result >= goal else 'missed'}"

    return f"""How the goals held up on the test set:

- Automatic declines that are fraud: {verdict(test["decline_precision"], DECLINE_PRECISION)}.
- Fraud declined or sent to an analyst: {verdict(test["flagged_recall"], CATCH_TARGET)}.

The cutoffs stay as they are either way. Adjusting them to fit the test set would make it useless
as a fair check."""


def _candidates_table(candidates: list[dict], best: dict) -> str:
    lines = ["| Tree depth | Min child weight | Trees | Validation PR-AUC |", "|---|---|---|---|"]
    for c in candidates:
        chosen = " (chosen)" if c == best else ""
        lines.append(
            f"| {c['max_depth']} | {c['min_child_weight']} | {c['trees']} "
            f"| {c['pr_auc']:.4f}{chosen} |"
        )
    return "\n".join(lines)


def _examples(examples: list[dict]) -> str:
    blocks = []
    for e in examples:
        reasons = "\n".join(f"- {r['text']}" for r in e["reasons"])
        shown = score_text(e["score"])
        blocks.append(f"**{e['decision'].capitalize()}, score {shown}**\n\n{reasons}")
    return "\n\n".join(blocks)


def score_text(score: float) -> str:
    """Three decimals, without rounding a score all the way to 0 or 1."""
    return "under 0.001" if score < 0.001 else "over 0.999" if score > 0.999 else f"{score:.3f}"
