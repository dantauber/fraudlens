# FraudLens

FraudLens is a card fraud analyzer built on AWS. A machine learning model I trained scores how risky a transaction is and decides whether to approve it, decline it, or send it to an analyst. Claude then explains the decision and answers the analyst's questions in plain English, using lookups on the data.

This is a portfolio project. The client in the requirements docs, Northwind Card Services, is fictional, and all of the transaction data is synthetic.

<!-- SCREENSHOT 1, main image: a referred transaction with its score, reasons, and Claude's answer to "Why was this referred?"
Save it as docs/screenshots/overview.png, then move the next line out of this comment.
![The FraudLens page with a referred transaction on the left and Claude's explanation on the right](docs/screenshots/overview.png)
-->

## What's running

As of December 29, 2026, in us-west-2:

| Part | Status |
|---|---|
| Data prep job on EC2 | Done. It's a batch job, so nothing stays running. |
| Fraud model on a SageMaker serverless endpoint | Live. Trained on a Mac, not on SageMaker. |
| Scoring Lambda function | Live |
| Claude's lookup tools (MCP), running on Athena | Live |
| Chat Lambda function, with Claude and Bedrock Guardrails | Live, running Claude Haiku 4.5 |
| Web page with sign-in (CloudFront, Cognito, API Gateway) | Live. Only analysts I add can sign in. |

The endpoint is serverless, so there's no compute charge while it's idle. The [endpoint steps](docs/deploy-model-endpoint.md) cover creating and deleting it.

**About the Claude model:** this version runs on Claude Haiku 4.5, and a production version would use Claude Opus. My AWS account's limit for Opus 5.6 is 0, so I can't run it here. The model is a setting, so changing it takes a redeploy and no code changes.

## Who does what

| | Job | Runs on |
|---|---|---|
| **Fraud model** | Scores each transaction from 0 to 1 for risk, and the score decides the result. Trained on this project's data with XGBoost. | Amazon SageMaker |
| **Claude** | Explains the result and answers follow-up questions. It doesn't score transactions or change decisions. | Amazon Bedrock |
| **Analyst** | Reviews the transaction, asks questions, and makes the call on anything referred for review. | Web browser |

There are no fraud rules. The model's score alone decides the result:

- **Decline:** the score is very high. No one has to sign off on it.
- **Refer:** the score is in the middle, so an analyst reviews it.
- **Approve:** the score is low.

The analyst sees the top reasons behind each result. SHAP shows which features pushed the model's score up or down. An approval lists what kept the score down, plus anything big that pushed it up. The score cutoffs were picked from the validation data: 0.960 and up is declined, 0.113 up to 0.960 is referred, and anything lower is approved. If the model is down, the transaction goes to an analyst without a score.

<!-- SCREENSHOT 2, a decision: a declined transaction with the score bar and the reasons.
Save it as docs/screenshots/decision.png, then move the next line out of this comment.
![A declined transaction, with its score, the cutoffs, and the reasons behind it](docs/screenshots/decision.png)
-->

## Model results

These are from the test set: 416,181 transactions newer than anything the model learned from, with fraud at its natural rate of 0.45%.

| | All cards | Without fraud-only cards |
|---|---|---|
| PR-AUC (1.0 is perfect, guessing is about 0.005) | 0.960 | 0.955 |
| Fraud declined automatically | 73.9% | 72.4% |
| Fraud sent to an analyst | 16.9% | 17.8% |
| Fraud missed | 9.2% | 9.8% |
| Automatic declines that were fraud | 98.9% | 98.8% |
| Good transactions declined | 16 of 414,294 | 16 of 414,294 |
| Transactions sent to an analyst | 0.13% | 0.12% |

A few cards in Sparkov have nothing but fraud on them, which could flatter the results, so the second column leaves them out. The scores are high partly because Sparkov's fraud follows simple patterns. Real fraud would be much harder to catch.

I set two goals when I picked the cutoffs, and the test set narrowly missed one and clearly missed the other. Automatic declines were 98.9% fraud against a goal of 99%, and 90.8% of fraud was declined or sent to an analyst against a goal of 95%. I left the cutoffs alone, because tuning them to the test set would make the test meaningless. The [full report](results/model-results.md) covers the cutoffs, the tuning, and example reasons.

## Architecture

![AWS architecture: EC2 prepares the data, SageMaker trains and hosts the fraud model, S3 stores the data, and a serverless web app handles scoring and questions](docs/architecture.drawio.svg)

The diagram shows the target design. It includes a SageMaker training job that isn't built, and [What's running](#whats-running) has the current status.

1. **Prepare.** A batch job cleans the data, swaps card numbers for tokens, adds made-up IP addresses and devices, builds the model features, and splits the data by date. I ran it on EC2 on December 22, with a KMS key for the tokens, and the row counts matched a run on my Mac. EC2 is only used for this step.
2. **Train.** I trained the model on a Mac and deployed it to a SageMaker serverless endpoint. Training on SageMaker is part of the target design and isn't built.
3. **Score.** A Lambda function takes a transaction the model hasn't seen, calls the endpoint, turns the score into a decision, saves it to S3, and returns it with the reasons.
4. **Investigate.** A second Lambda function gives Claude a set of MCP tools, which look up answers in S3 using Athena. Bedrock Guardrails check the questions and answers.

The web page puts steps 3 and 4 in front of the analyst. CloudFront serves it, Cognito handles sign-in, and API Gateway connects it to the Lambda functions.

### Two diagram versions

There are two versions of the architecture diagram. Both show the same design:

- [architecture.drawio.svg](docs/architecture.drawio.svg) (shown above) is the portfolio version, with the simulated demo data. The README and design doc use it.
- [architecture-customer.drawio.svg](docs/architecture-customer.drawio.svg) is written as if for a real customer, using their own transaction history. The business and technical requirements use it.

If the design changes, update both.

## What an analyst can ask

- Why was this transaction flagged?
- What other transactions look like this one?
- Who else has used this IP address or device?
- Which home cities have the most fraud?
- How much fraud was there in each age group?

<!-- SCREENSHOT 3, the chat: Claude's answer to a follow-up question, with "Lookups behind this answer" showing.
Save it as docs/screenshots/chat.png, then move the next line out of this comment.
![Claude answering a follow-up question, with the lookups it ran listed below the answer](docs/screenshots/chat.png)
-->

**Why MCP tools?** These questions are about rows in a table, and they need exact answers. Each tool runs a preset SQL query, so Claude works from real query results and doesn't write its own SQL. Each answer shows which queries ran. If the tools can't answer a question, Claude is told to say so and log it. Whether the model is fair to each age group is one of those, because that would take saved scores for far more transactions.

## Data

The main dataset is [Sparkov](https://www.kaggle.com/datasets/kartik2112/fraud-detection), a public set of synthetic card transactions from 2019 and 2020 (CC0 license). It was made with Brandon Harris's [Sparkov Data Generation](https://github.com/namebrandon/Sparkov_Data_Generation) tool. It's split by date, so the model is always tested on transactions newer than the ones it learned from.

| Split | Dates | Rows | Purpose |
|---|---|---|---|
| Training | Jan 2019 to Mar 2020 | 1,097,693 | Train the model |
| Validation | Apr to June 21, 2020 | 198,982 | Tune it and set thresholds |
| Test | June 21 to Nov 2020 | 416,181 | Final metrics, run once |
| Demo | Dec 2020 | 139,538 | Transactions for the demo |

What to keep in mind:

- **Synthetic data doesn't predict real fraud.** The results show how the approach works on this dataset, not how it would do at a real card issuer.
- **The IP addresses and devices are made up.** Sparkov doesn't have them, so this project adds them for the analyst's questions. The model doesn't use them.
- **The demo mix is made up too.** It's 200 transactions I picked: 100 fraud, 60 normal, and 40 that are legitimate but unusual. Real traffic has nowhere near that much fraud. Metrics come only from the test set, which keeps the dataset's own fraud rate of about 0.5%.

## Security and responsible AI

- **Card numbers:** full card numbers stay in the prepare step. Everything after that uses tokens.
- **Age and gender:** used only for group totals, such as how much fraud each age group had. They're never used to score a transaction or judge one person. The model also leaves out ZIP code and city.
- **Customer details:** analysts can see a customer's name and home city. The app gives Claude a customer ID instead of the name. Street address and job are dropped during data prep.
- **Bedrock Guardrails:** block full card numbers, CVVs, and PINs in the chat, along with questions that ask Claude to judge someone by age, gender, or other protected traits. They also block attempts to override Claude's instructions.
- **Access:** each Lambda function has its own IAM role, and there are no AWS keys in the code. Only the small function behind the page's reveal button can read the true labels for the demo.
- **PCI:** designed to align with PCI DSS v4.0.1. It hasn't been assessed.

<!-- SCREENSHOT 4, a guardrail: a blocked question, such as one that asks Claude to judge the customer by gender, and the reply.
Save it as docs/screenshots/guardrail.png, then move the next line out of this comment.
![Guardrails blocking a question that asks Claude to judge a customer by gender](docs/screenshots/guardrail.png)
-->

## Business process

The [to-be process](docs/bpmn/to-be.svg) shows where scoring and the AI assistant fit into a fraud team's work. The [as-is process](docs/bpmn/as-is.svg) shows the same work without them. Both are BPMN diagrams, and the editable files are in [docs/bpmn](docs/bpmn/).

## Run it locally

This gets you the data prep job, the model, the lookup tools, a sample version of the page, and the tests. You'll need [uv](https://docs.astral.sh/uv/). Only the endpoint check calls AWS.

```bash
uv sync --extra dev
```

To prepare the data, download `fraudTrain.csv` and `fraudTest.csv` from [Kaggle](https://www.kaggle.com/datasets/kartik2112/fraud-detection) into `data/`, then run:

```bash
uv run fraudlens prep
```

It takes about a minute, uses about 2 GB of memory, and writes to `data/prepared/`. Git ignores everything in `data/`.

To train the model, then score the test set and write the report:

```bash
uv run fraudlens train
```

```bash
uv run fraudlens evaluate
```

Training takes about four minutes and saves the model to `data/model/`. The report goes to `results/model-results.md`.

To pack the model and its scoring script into `data/model/model.tar.gz`, the file SageMaker loads:

```bash
uv run fraudlens package
```

The endpoint runs that file in AWS's XGBoost 3.2-0 container. The [endpoint steps](docs/deploy-model-endpoint.md) cover the setup. Once it's deployed, this sends it 30 transactions and compares the scores, SHAP values, and decisions with the local model. It needs AWS credentials:

```bash
uv run fraudlens check-endpoint
```

To see why the model scored a transaction the way it did, give `explain` a transaction ID from any split. It prints the score, the reasons, what each feature did, and the real label:

```bash
uv run fraudlens explain <transaction-id>
```

Leave out the ID to get a random validation transaction, or pick another split with `--split demo`.

To try Claude's lookup tools on the local data, without AWS:

```bash
uv run python -m fraudlens.lookup --check --local data/prepared
```

The [lookup tools doc](docs/lookup-tools.md) lists the tools and has the Athena setup.

To see the analyst page, open it in a browser. On a Mac:

```bash
open web/index.html
```

This copy runs on made-up sample cases and says so on screen. The deployed page uses the real model and Claude instead.

To run the checks:

```bash
uv run ruff check
uv run pytest
```

To deploy everything on AWS, start with the [model endpoint steps](docs/deploy-model-endpoint.md) and the [Athena setup](docs/lookup-tools.md#set-it-up-in-aws). Then follow the [scoring Lambda steps](docs/deploy-scoring-lambda.md), then the [chat Lambda steps](docs/deploy-chat-lambda.md), then the [web app steps](docs/deploy-web-app.md).

## Progress

By December 31, 2026:

- [x] Data preparation job, run on EC2
- [x] Trained model and test results
- [x] Model on a SageMaker endpoint
- [x] Scoring Lambda function
- [x] Claude's lookup tools, running on Athena
- [x] Chat Lambda function with Guardrails
- [x] Web app with sign-in, connected to scoring and chat
- [ ] Screenshots and a demo video

First week of January 2027:

- [ ] Write-up comparing a small model with Claude

In the design for production, but not planned here: model training on SageMaker, a live transaction feed, a real-time model endpoint, and EventBridge alerts.

## Docs

Written as they would be for a customer:

- [Business requirements](docs/fraudlens-business-requirements.md) (draft)
- [Technical requirements and architecture](docs/fraudlens-technical-requirements.md) (draft)

About this project:

- [Design doc](docs/DESIGN.md)
- [Portfolio project requirements](docs/portfolio-project-requirements.md) (draft): data, demo, and timeline

## How I built it

I built this with [Claude Code](https://claude.com/claude-code), Anthropic's coding assistant.

## License

MIT. See [LICENSE](LICENSE).
