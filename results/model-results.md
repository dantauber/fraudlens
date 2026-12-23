# Fraud model results

> Written by `fraudlens evaluate`. Don't edit it by hand, since the next run replaces it.

These results are for simulated data (Sparkov), so they show that the approach works on this
dataset. They don't predict how it would do on real card fraud.

## On the test set

The test set is 416,181 transactions from June 21 to November 2020, all newer than
anything the model was trained or tuned on. 1,887 of them are fraud
(0.45%).

| | All cards | Without fraud-only cards |
|---|---|---|
| PR-AUC | 0.960 | 0.955 |
| Fraud declined automatically (recall) | 1,394 of 1,887 (73.87%) | 1,266 of 1,748 (72.43%) |
| Fraud sent to an analyst | 319 of 1,887 (16.91%) | 311 of 1,748 (17.79%) |
| Fraud approved by mistake | 174 of 1,887 (9.22%) | 171 of 1,748 (9.78%) |
| Fraud declined or referred (recall) | 90.8% | 90.2% |
| Precision of automatic declines | 98.9% | 98.8% |
| Precision of declines and referrals | 88.5% | 87.6% |
| Good transactions declined | 16 of 414,294 (1 in 25,893) | 16 of 414,294 (1 in 25,893) |
| Cases for an analyst | 526 of 416,181 (0.13%) | 518 of 416,042 (0.12%) |

**Fraud-only cards:** 14 cards in the test set have nothing but fraud on
them in the whole dataset. That's a quirk of Sparkov. A real card would have normal purchases too,
so the second column leaves those cards out.

How to read the rows:

- **PR-AUC** sums up how well the model ranks fraud above good transactions, from 0 to 1. Random
  guessing would score about 0.005 here.
- **Precision** is how much of what was flagged is really fraud.
- **Recall** is how much of the fraud was flagged.
- Accuracy is left out because approving everything would be
  99.5% accurate and catch no fraud.

## The cutoffs

| Decision | Score |
|---|---|
| Decline | 0.960 or higher |
| Refer to an analyst | 0.113 up to 0.960 |
| Approve | Below 0.113 |

They were picked on the validation set, before the test set was scored, to meet two goals:

- At least 99% of automatic declines are fraud.
- At least 95% of fraud is declined or sent to an analyst.

The rules aren't built yet, so these decisions come from the model score alone.

| | Validation | Test |
|---|---|---|
| PR-AUC | 0.975 | 0.960 |
| Fraud declined automatically (recall) | 915 of 1,163 (78.68%) | 1,394 of 1,887 (73.87%) |
| Fraud sent to an analyst | 190 of 1,163 (16.34%) | 319 of 1,887 (16.91%) |
| Fraud approved by mistake | 58 of 1,163 (4.99%) | 174 of 1,887 (9.22%) |
| Fraud declined or referred (recall) | 95.0% | 90.8% |
| Precision of automatic declines | 99.0% | 98.9% |
| Precision of declines and referrals | 90.1% | 88.5% |
| Good transactions declined | 9 of 197,819 (1 in 21,979) | 16 of 414,294 (1 in 25,893) |
| Cases for an analyst | 303 of 198,982 (0.15%) | 526 of 416,181 (0.13%) |

How the goals held up on the test set:

- Automatic declines that are fraud: 98.9% against a goal of 99%, missed.
- Fraud declined or sent to an analyst: 90.8% against a goal of 95%, missed.

The cutoffs stay as they are either way. Adjusting them to fit the test set would make it useless
as a fair check.

## Tuning

Every setting was trained on the training set and graded on the validation set.

| Tree depth | Min child weight | Trees | Validation PR-AUC |
|---|---|---|---|
| 4 | 1 | 450 | 0.9718 |
| 4 | 10 | 583 | 0.9720 |
| 6 | 1 | 442 | 0.9743 |
| 6 | 10 | 513 | 0.9718 |
| 8 | 1 | 332 | 0.9747 (chosen) |
| 8 | 10 | 251 | 0.9708 |

A model that only sees the amount, hour, and purchase type gets a validation PR-AUC of
0.843, against 0.975 for the full model. Sparkov's
fraud follows simple patterns, which is a big part of why the scores are this high.

XGBoost 3.0.5.

## Example reasons

The middle-scoring validation transaction from each decision. Reasons for a decline or a referral
are what pushed the score up. Reasons for an approval are what kept it down.

**Decline, score over 0.999**

- The purchase type is gas and transport
- Amount of $10.32 is well below this customer's normal
- Purchase was made late at night (around 3 AM)

**Refer, score 0.465**

- The card had already spent $1,011 in the past 24 hours and $3,480 in the past 7 days
- Purchase was made late at night (around 10 PM)
- Amount of $470.34 is far above this customer's normal (6.3 times their average)

**Approve, score under 0.001**

- Amount of $69.85 is close to this customer's normal
- Purchase was made around 6 AM
- The card was used at this merchant once before
