# XGBoost 3.5.0 compared with 3.0.5

**Result:** 3.5 doesn't improve this model. The differences are small enough to be luck, so there's
no accuracy reason to switch.

Everything here uses the validation set. The test set wasn't scored, because picking a version based
on it would make it useless as a fair check. The data is simulated (Sparkov).

## The normal training run

Same data, settings, and random seed as the current model. Each version chose its own best settings
and cutoffs.

| Validation set | 3.0.5 (current) | 3.5.0 |
|---|---|---|
| PR-AUC | 0.9747 | 0.9749 |
| Chosen settings | depth 8, min child weight 1 | depth 4, min child weight 10 |
| Trees | 332 | 610 |
| Refer / decline cutoffs | 0.113 / 0.960 | 0.109 / 0.842 |
| Fraud declined automatically | 915 of 1,163 | 969 of 1,163 |
| Fraud sent to an analyst | 190 | 136 |
| Fraud approved by mistake | 58 | 58 |
| Good transactions declined | 9 | 9 |
| Good transactions sent to an analyst | 113 | 157 |

3.5 looks better at automatic declines here, but that doesn't hold up below.

## Repeated with other random seeds

Training has some randomness in it, so one run can't show whether a small difference is real. Both
versions were trained again with two more seeds.

| Seed | 3.0.5 best PR-AUC | 3.5.0 best PR-AUC | 3.0.5 fraud declined | 3.5.0 fraud declined |
|---|---|---|---|---|
| 20261222 (normal run) | 0.9747 | 0.9749 | 915 | 969 |
| 1 | 0.9757 | 0.9745 | 971 | 960 |
| 2 | 0.9756 | 0.9742 | 975 | 963 |

Across all 18 matching pairs (6 settings, 3 seeds), 3.5 scored higher in 7 and lower in 11. The
average difference was -0.0006, and single pairs moved by up to 0.0033 either way. Three seeds is a
small sample, so this rules out a big gain, not a tiny one.

## Would a 3.5 model run on SageMaker?

A model saved by 3.5.0 was loaded into older versions on the Mac:

| Loaded in | Result |
|---|---|
| 3.2.0 | Same scores on 2,000 transactions, and matching SHAP values on 100 |
| 3.0.5 | Loads with no error, but the scores are wrong and far too high |

In 3.0.5, 36 of 1,500 good transactions would have been flagged, against 0 in 3.5. The cause is that
3.5 saves the model's starting point in a format 3.0.5 doesn't read. The SHAP values still look
right, so nothing warns you.

This wasn't tested in AWS's own container.

## What changed on this branch

- XGBoost 3.5.0, which needs Python 3.12 or newer. The branch runs on 3.13.
- numpy 2.5.5, scikit-learn 1.10.0, and scipy 1.18.1 came along with the newer Python. The 3.0.5 runs
  in the comparison used these too, and matched the current model's PR-AUC for all six settings.
- No model code changes were needed. All 76 tests pass.
- 3.5's new default for categorical splits doesn't apply, since the purchase types are already
  separate yes/no columns. Neither does the `scale_pos_weight` change, since the model doesn't set it.
