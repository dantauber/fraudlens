# FraudLens Design

> Status: design, December 22, 2026. The model was trained and tested locally and is deployed to a SageMaker serverless endpoint. The scoring Lambda function and a first set of rules are written but not deployed. The rest isn't on AWS yet. The model's numbers are in the [results report](../results/model-results.md).

This doc covers how the demo version of FraudLens works and why I designed it this way. The [business requirements](fraudlens-business-requirements.md) cover why a card issuer would want it, and the [technical requirements](fraudlens-technical-requirements.md) cover what it has to do.

## 1. Problem and goal

Fraud teams spend a lot of time on transactions that turn out to be fine. A rules engine flags a charge, doesn't say why, and leaves an analyst to look things up across several screens.

FraudLens scores each transaction with a custom-trained model and sends only the uncertain ones to an analyst. The analyst can then ask Claude about a transaction in plain English and get answers that come from the data.

## 2. How it works

![Planned AWS architecture: EC2 prepares the data, SageMaker trains and hosts the fraud model, S3 stores the data, and a serverless web app handles scoring and questions](architecture.drawio.svg)

Everything runs in us-west-2.

1. **Prepare.** A batch job on EC2 cleans the data, replaces card numbers with tokens, adds simulated IP addresses and devices, builds the model features, splits the data by date, and saves it to S3. EC2 does nothing else.
2. **Train.** SageMaker trains an XGBoost model on those features and hosts it on a serverless endpoint.
3. **Score.** The analyst signs in to a web app and pulls a transaction the model hasn't seen. A Lambda function runs the rules, calls the model, saves the result, and returns a decision with the reasons behind it.
4. **Investigate.** The analyst asks a question. A second Lambda function passes it to Claude on Amazon Bedrock, along with a set of MCP tools that look up answers in S3 through Athena.

The web page is served from S3 through CloudFront. Cognito handles sign-in, and API Gateway connects the page to the two Lambda functions.

## 3. Data

The main dataset is [Sparkov](https://www.kaggle.com/datasets/kartik2112/fraud-detection), a public set of simulated card transactions. It's split by date, so the model is always tested on transactions newer than the ones it learned from: January 2019 to March 2020 for training, April to mid-June 2020 for validation, mid-June to November 2020 for the final test, and December 2020 for the demo.

- **Simulated IP addresses and devices.** Sparkov doesn't have these, so the prep job adds them, including a few planted fraud rings that share them. They're for the analyst's questions only. If the model saw them, it would just be learning a pattern I made up.
- **Demo queue.** About 200 December transactions: 100 fraud, 60 normal, and 40 that are legitimate but unusual. That's far more fraud than the full dataset has, so metrics come only from the test set, where fraud stays at about 0.5%.
- **Hidden answers.** The true label for the transaction under review stays hidden from the analyst and from Claude until it's revealed.

Simulated data doesn't predict real fraud. The results will only show how the approach works on this dataset.

## 4. Scoring and decisions

The model returns a score from 0 to 1. The rules run next to it, and the strictest result wins, so a rule can never undo a decline:

| Decision | When |
|---|---|
| **Decline** | The score is 0.960 or higher, or a rule calls for it. The model can decline on its own. |
| **Refer** | The score is from 0.113 up to 0.960, so an analyst decides. |
| **Approve** | The score is below 0.113 and no rule objects. |

I picked the cutoffs on the validation data to meet two goals: at least 99% of automatic declines are fraud, and at least 95% of fraud is declined or sent to an analyst. They're a tradeoff: a lower decline cutoff stops more fraud but turns away more good customers, and a wider middle band gives analysts more work. Age, gender, ZIP code, and city are left out of the model.

**How it did on the test set.** PR-AUC is 0.960, or 0.955 without the cards that have only fraud on them, which is a quirk of Sparkov. The model declined 74% of the fraud on its own and sent another 17% to an analyst. It wrongly declined 16 of 414,294 good transactions, and analysts would review 0.13% of all transactions.

The model missed 9% of the fraud, compared with 5% on validation, so the 95% goal didn't hold on newer data. I left the cutoffs alone, because adjusting them to fit the test set would make the test meaningless. In production, this is what drift monitoring and retraining are for.

**Why the scores are so high.** I checked for leakage first. Features only use earlier transactions, and there are tests for that. IDs, IP addresses, and devices never reach the model. The likely reason is that Sparkov's fraud follows simple patterns: a model that sees only the amount, hour, and purchase type gets a validation PR-AUC of 0.84, and adding the rest, mostly customer history, brings it to 0.97. Real fraud would be much harder.

**The rules.** This is a first set, and it isn't final. All four send a transaction to an analyst. None of them declines on its own.

| Rule | Fires when | Fired | Of those, fraud | New cases for an analyst | New fraud caught |
|---|---|---|---|---|---|
| `large_for_customer` | $500 or more, and at least 10 times the customer's average | 1,372 | 418 (30%) | 910 | 17 |
| `large_late_night` | $500 or more, between 10 PM and 4 AM | 886 | 478 (54%) | 369 | 12 |
| `rapid_use` | The card was already used 4 or more times in the past hour | 68 | 23 (34%) | 45 | 0 |
| `large_new_category` | First purchase of this type on the card, for $200 or more | 54 | 54 (100%) | 0 | 0 |

These counts are from the validation data (198,982 transactions, 1,163 fraud). "New" means the model alone would have approved it. Together, the rules raise the share of fraud that's declined or referred from 95.0% to 96.7%. The cost is more work: cases for an analyst go from 303 to 1,421, or from 0.15% to 0.71% of transactions. That's still under the 1.5% target, but the model already catches most of what the rules look for. `large_new_category` looks perfect here, but only a third of what it flagged in the training data was fraud, so it doesn't decline either.

**If the model is down,** the rules decide alone, so a transaction that no rule flags is approved. The result says the model was unavailable, and the function logs an error.

**Every result comes with reasons.** Rules name themselves. For the model, SHAP measures how much each feature pushed the score up or down, and the scoring Lambda turns the top few into plain language, like "Amount of $470.34 is far above this customer's normal (6.3 times their average)." Related features are grouped so they don't repeat each other. The reasons are saved with the score, so Claude explains the actual result instead of coming up with its own theory.

**Where SHAP runs:** inside the SageMaker endpoint. The endpoint's default response has only the prediction, so a short [inference script](../src/fraudlens/model/inference.py) also returns the SHAP values. XGBoost can calculate them itself, so there's no extra service, and both numbers come from the same model in one call.

**Getting the script to start on serverless:** AWS's XGBoost container installs the script with pip when it starts, but a serverless endpoint can't write to the container's Python environment. The first deployment failed on that. Setting `PIP_TARGET` to a folder in `/tmp` and `PYTHONPATH` to the script's folder fixed it. After that, 30 transactions got the same scores, SHAP values, and decisions from the endpoint as from the local model.

## 5. Claude and the analyst's questions

Claude explains results and answers questions after a transaction is scored. It doesn't score anything or change a decision.

Each MCP tool runs a preset, read-only Athena query. The tools have filters for things like city, merchant, category, date, and amount, so a small set can cover a lot of questions. Claude picks the tools and can combine them, but it doesn't write SQL.

| The analyst asks | What should happen |
|---|---|
| "Who else has used this device?" | Claude runs the matching tool and answers from the rows. |
| "Is fraud higher on rainy days?" | Claude says it can't look that up and offers the closest thing it can. |
| For a full card number | Guardrails is there to block it, and the number isn't in the data anyway. |

The biggest risk is Claude guessing when no tool fits. Three things help with that:

- Claude is told to state only facts that came from a lookup, and to say so when it doesn't have one.
- Each answer lists the queries that ran, so the analyst can check it.
- Questions it couldn't answer are logged, which shows what tool to add next.

**Bedrock Guardrails** blocks full card numbers, CVVs, and PINs, plus questions that ask Claude to judge a person or transaction by age, gender, or other protected traits. I'm treating it as a second layer. The first is controlling what the tools can return.

## 6. Security and privacy

- **Card numbers:** the prep job turns each one into a token with an HMAC key in AWS KMS. Full card numbers never leave that step.
- **Customer details:** analysts see a name and home city. Street address and job are dropped during prep.
- **Names and Claude:** the app and the tools give Claude a customer ID, not a name. A name adds privacy and bias risk without making the answers better. If an analyst types a name into a question, Claude will still see it.
- **Age and gender:** kept in a separate table that only a group-totals tool can read, for questions like whether the model is fair across age groups. Very small groups aren't shown.
- **Access:** analysts sign in through Cognito. Each AWS service gets its own least-privilege IAM role, and there are no access keys on EC2, in Lambda, or in the repo.
- **Audit and PCI:** S3 data is encrypted at rest, and CloudTrail logs AWS API activity. The design aims to align with PCI DSS v4.0.1, but it hasn't been assessed.

## 7. Key choices

| I chose | Instead of | Why | What it costs |
|---|---|---|---|
| **A trained model on SageMaker for scoring** | Claude for scoring | It's faster and cheaper per transaction, and the same input gets the same score, which is easier to audit. | It needs labeled data and retraining, and it can miss fraud that doesn't look like its training data. |
| **SHAP inside the endpoint** | SHAP in the Lambda function, or SageMaker Clarify | One call returns the score and the reasons from the same model. The Lambda function would need its own copy of the model, and Clarify is another service to set up. | A small custom script to maintain, and SHAP explains the model's score, not whether the charge is really fraud. |
| **MCP tools with preset queries** | RAG | The questions are about rows in a table and need exact counts and matches. RAG is built for searching documents, and there aren't any here. | Every new kind of question needs a tool that covers it. |
| **Preset queries** | Claude writing its own SQL | A wrong query can look right, or scan far more data than it should. | Claude has to say "I can't look that up" more often. |
| **A serverless web app on Lambda** | Streamlit on EC2 | There's no server to patch or leave running, and it's closer to how a production version would be built. | More pieces to connect, and I have to build the page myself. |
| **A serverless SageMaker endpoint** | A real-time endpoint | It costs nothing while idle, which suits a demo. | The first call can be slow. Production would use a real-time endpoint. |
| **XGBoost 3.0.5** | XGBoost 3.5 | I trained both with three random seeds and saw no real gain on the validation set. | I'll need to retest before upgrading later. |
| **Sparkov plus simulated IPs and devices** | Generating all the data myself | It's public, so anyone can check it, and I didn't write the fraud patterns the model is tested on. | It's still simulated, and the IP and device answers only show patterns I planted. |

## 8. What ships when

**December 31:** data prep, the trained model with test results, the web app with sign-in, scoring and chat, Guardrails, and CloudFront.

**First week of January:** a write-up comparing the small model with Claude on the same sample of transactions. That's the only place Claude scores anything, and it's separate from the app.

**Production only, not planned for the demo:** a live transaction feed, a real-time endpoint, and EventBridge alerts.

## 9. Still open

- **The final rules and tool list.** The four rules above are a starting point. They change the final decisions, so the test set results above are for the model alone.
- **Slow chat answers.** A question that takes several Athena queries could outlast one web request, so the page may need to check back for the answer.
