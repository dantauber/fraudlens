# FraudLens

FraudLens is a card fraud analyzer designed for AWS. A custom-trained machine learning model scores how risky a transaction is. Then Claude explains the result and answers the fraud analyst's questions in plain English.

> **Status: in progress.** The fraud model is trained locally and deployed to a SageMaker serverless endpoint, where its scores match the local ones. The repo also has the design docs, diagrams, data prep job, tests, and CI. The scoring Lambda function and the Athena lookup tools are live on AWS. The chat function, which is Claude with those tools and Guardrails, is written and tested offline but isn't deployed yet. The rest of the AWS setup on this page is the plan.

This is a portfolio project. The client in the requirements docs, Northwind Card Services, is fictional, and all of the transaction data is simulated.

## Who does what

| | Job | Runs on |
|---|---|---|
| **Fraud model** | Scores each transaction from 0 to 1 for risk. Custom-trained on this project's data with XGBoost. | Amazon SageMaker |
| **Claude** | Explains the result and answers follow-up questions. It doesn't score transactions. | Amazon Bedrock |
| **Analyst** | Reviews the transaction, asks questions, and makes the call on anything referred for review. | Web browser |

There are no fraud rules. The model's score alone decides the result:

- **Decline:** the score is very high. No one has to sign off on it.
- **Refer:** the score is in the middle, so an analyst reviews it.
- **Approve:** the score is low.

The analyst sees the top reasons behind each result. SHAP shows which features pushed the model's score up. The score cutoffs were picked from the validation data: 0.960 and up is declined, 0.113 up to 0.960 is referred, and anything lower is approved.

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

A few cards in Sparkov have nothing but fraud on them, which could flatter the results, so the second column leaves them out. The scores are high partly because Sparkov's fraud follows simple patterns. Real fraud would be much harder to catch. The [full report](results/model-results.md) covers the cutoffs, the tuning, and example reasons.

## Architecture

![Planned AWS architecture: EC2 prepares the data, SageMaker trains the fraud model, S3 stores the data, and a serverless web app handles scoring and questions](docs/architecture.drawio.svg)

1. **Prepare.** A batch job on EC2 cleans the data, swaps card numbers for tokens using a KMS key, adds simulated IP addresses and devices, builds the model features, and saves everything to S3. EC2 is only used for this step.
2. **Train.** SageMaker trains the fraud model on those features and hosts it on a serverless endpoint.
3. **Score.** The analyst signs in through Cognito to a serverless web app, served by CloudFront, and pulls a transaction the model hasn't seen. A Lambda function calls the model, turns the score into a decision, and returns the result.
4. **Investigate.** The analyst asks questions. A second Lambda function gives Claude a set of MCP tools, which look up the answers in S3 using Athena. Bedrock Guardrails check the questions and answers.

Everything runs in the us-west-2 region. To keep costs down, the SageMaker endpoint gets deleted after each run.

### Two diagram versions

There are two versions of the architecture diagram. Both are current and show the same design:

- [architecture.drawio.svg](docs/architecture.drawio.svg) (shown above) is the portfolio version, with the simulated demo data. The README and design doc use it.
- [architecture-customer.drawio.svg](docs/architecture-customer.drawio.svg) is written as if for a real customer, using their own transaction history. The business and technical requirements use it.

If the design changes, update both.

## What an analyst can ask

- Why was this transaction flagged?
- What other transactions look like this one?
- Who else has used this IP address or device?
- Which home cities have the most fraud?
- Is the model fair across age groups?

**Why MCP tools?** These questions are about rows in a table, and they need exact answers. Each tool runs a preset SQL query, so Claude works from real query results and doesn't write its own SQL. Each answer shows which queries ran. If the data can't answer a question, Claude says so and the question gets logged.

## Data

The main dataset is [Sparkov](https://www.kaggle.com/datasets/kartik2112/fraud-detection), a public set of simulated card transactions from 2019 and 2020 (CC0 license). It's split by date, so the model is always tested on transactions newer than the ones it learned from.

| Split | Dates | Rows | Purpose |
|---|---|---|---|
| Training | Jan 2019 to Mar 2020 | 1,097,693 | Train the model |
| Validation | Apr to June 21, 2020 | 198,982 | Tune it and set thresholds |
| Test | June 21 to Nov 2020 | 416,181 | Final metrics, run once |
| Demo | Dec 2020 | 139,538 | Transactions for the demo |

What to keep in mind:

- **Simulated data doesn't predict real fraud.** The results show how the approach works on this dataset, not how it would do at a real card issuer.
- **The IP addresses and devices are made up.** Sparkov doesn't have them, so this project adds them for the analyst's questions. The model doesn't use them.
- **The demo has extra fraud on purpose.** It uses about 200 transactions, and about half are fraud. Metrics come only from the test set, which keeps its natural fraud rate of about 0.5%.

## Security and responsible AI

- **Card numbers:** full card numbers stay in the EC2 prepare step. Everything after that uses tokens.
- **Age and gender:** used only for group totals, such as checking the model for fairness. They're never used to score a transaction or judge one person. The model also leaves out ZIP code and city.
- **Customer details:** analysts can see a customer's name and home city. The app gives Claude a customer ID instead of the name. Street address and job are dropped during data prep.
- **Bedrock Guardrails:** block full card numbers, CVVs, and PINs in the chat, along with questions that ask Claude to judge someone by age, gender, or other protected traits.
- **PCI:** designed to align with PCI DSS v4.0.1. It hasn't been assessed.

## Business process

The [to-be process](docs/bpmn/to-be.svg) shows where scoring and the AI assistant fit into a fraud team's work. The [as-is process](docs/bpmn/as-is.svg) shows the same work without them. Both are BPMN diagrams, and the editable files are in [docs/bpmn](docs/bpmn/).

## Run it locally

For now, this gets you the data prep job, the model, and the tests. You'll need [uv](https://docs.astral.sh/uv/), and only the endpoint check at the end calls AWS.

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

The endpoint runs that file in AWS's XGBoost 3.2-0 container. The settings it needs are at the top of [package.py](src/fraudlens/model/package.py). Once it's deployed, this sends it 30 transactions and compares the scores, SHAP values, and decisions with the local model. It needs AWS credentials:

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

To deploy the functions on AWS, follow the [scoring Lambda steps](docs/deploy-scoring-lambda.md) then the [chat Lambda steps](docs/deploy-chat-lambda.md), then the [web app steps](docs/deploy-web-app.md).

## Still to come

By December 31, 2026:

- [ ] Data preparation job
- [x] Trained model and test results
- [x] Model on a SageMaker endpoint
- [x] Scoring Lambda function
- [x] Claude's lookup tools, running on Athena
- [ ] Chat Lambda function with Guardrails (written, not deployed)
- [ ] Model training on SageMaker (it was trained locally)
- [ ] Web app with sign-in, connected to scoring and chat (written, not deployed)
- [ ] Screenshots and a demo video

First week of January 2027:

- [ ] Write-up comparing a small model with Claude

In the design for production, but not planned here: a live transaction feed, a real-time model endpoint, and EventBridge alerts.

## Docs

Written as they would be for a customer:

- [Business requirements](docs/fraudlens-business-requirements.md) (draft)
- [Technical requirements and architecture](docs/fraudlens-technical-requirements.md) (draft)

About this project:

- [Design doc](docs/DESIGN.md)
- [Portfolio project requirements](docs/portfolio-project-requirements.md) (draft): data, budget, demo, and timeline

## License

MIT. See [LICENSE](LICENSE).
