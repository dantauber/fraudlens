# Portfolio Project Technical Requirements

Purpose: how FraudLens gets built and demoed as a portfolio project. This covers what only applies because it's a portfolio project, such as the simulated data, budget, demo, and deadlines.

> Status: draft. The data prep job ran on EC2, and the fraud model was trained on a Mac. The model is deployed to a SageMaker serverless endpoint. The scoring and chat Lambda functions, the Athena lookup tools, and the web app are live. TODO marks what's still open.

The [business requirements](fraudlens-business-requirements.md) and [technical requirements](fraudlens-technical-requirements.md) are written the way they'd be for a real customer.

## Goals

Show an end-to-end fraud analyzer on AWS: a custom-trained model that scores transactions, and Claude explaining the results and answering an analyst's questions. The audience is recruiters and interviewers.

## Timeline

| When | What |
|---|---|
| December 31, 2026 | Working demo, README, design doc, screenshots, and demo video |
| First week of January 2027 | Comparison of a small model with Claude, and the write-up |

The December 31 version includes:

- Data prep job on EC2
- Custom-trained model on a SageMaker endpoint, with SHAP for the reasons behind each score
- Web app on CloudFront, Cognito, API Gateway, and Lambda
- Claude on Bedrock with MCP tools and Guardrails

This is the POV described in the customer docs. The production items in those docs won't be built.

## Sample data sources

- **Main dataset:** [Sparkov](https://www.kaggle.com/datasets/kartik2112/fraud-detection), a public set of simulated card transactions from 2019 and 2020 (CC0 license). It stands in for Northwind's historical transactions.
- **Added by this project:** simulated IP addresses and devices, which Sparkov doesn't have. The EC2 data prep job adds them. They're for the analyst's questions, and the model doesn't use them.

Simulated data doesn't predict real fraud. The write-up and README both need to say so.

## Data preparation

The [technical requirements](fraudlens-technical-requirements.md) describe the data prep job. For this project, it also:

- Adds the simulated IP addresses and devices
- Drops street address and job
- Keeps name and home city, which analysts can see, and adds a customer ID for Claude to use instead of the name
- Keeps age range and gender for group totals only
- Builds the demo queue

Data is split by date:

| Split | Dates | Rows | Purpose |
|---|---|---|---|
| Training | Jan 2019 to Mar 2020 | 1,097,693 | Train the model |
| Validation | Apr to June 21, 2020 | 198,982 | Tune it and set thresholds |
| Test | June 21 to Nov 2020 | 416,181 | Final metrics, run once |
| Demo | Dec 2020 | 139,538 | Transactions for the demo |

`data/` is never committed.

The June cutoff is June 21, 2020 at 12:14 PM, the same point where Sparkov splits its own train and test files.

## Environments

Everything on AWS runs in us-west-2.

| Where | What runs there |
|---|---|
| Mac | Development, model training, and deploys. The tests run offline and make no AWS calls. |
| EC2 (Ubuntu) | The batch data prep step only |
| SageMaker | The serverless endpoint. A SageMaker training job is in the target design but isn't built. |
| CloudFront and S3 | The web page |
| Cognito | Login |
| API Gateway and Lambda | The web app backend: scoring and chat |
| Bedrock | Claude Haiku 4.5, with Guardrails. Production would use Claude Opus. |
| Athena | SQL queries over the data in S3 |

### Mac setup

See the [README](../README.md#run-it-locally).

### EC2 setup

For the data prep step. Attach an IAM instance role to the instance and let it supply the credentials. Don't put AWS access keys on the machine.

```bash
uv sync --all-extras
cp .env.example .env
```

Fill in `.env` and remove the `AWS_PROFILE` line, which is only for local use. For a real run, set:

- `FRAUDLENS_RAW_DIR=/data`, the separate disk that holds the raw files
- `FRAUDLENS_TOKENIZER=kms` and `KMS_KEY_ID`
- `FRAUDLENS_UPLOAD=true` and `S3_BUCKET`

Then run the job:

```bash
uv run --env-file .env fraudlens prep
```

The instance role needs `kms:GenerateMac` on the key and `s3:PutObject` on the bucket's `prepared/` folder. Delete the raw data disk once the upload is done.

## AWS account and cost controls

- **Budget cap:** $100 for the POV.
- **Billing alert:** an AWS budget sends an alert at 85% and 100% of $5 a month.
- **Shutdown:** stop the EC2 instance when the data prep job is done. The SageMaker endpoint is serverless, so it can stay up with no compute charge while it's idle. The [endpoint](deploy-model-endpoint.md#delete-it), [scoring](deploy-scoring-lambda.md#clean-up), and [chat](deploy-chat-lambda.md#clean-up) steps cover how to remove each part.

## Repo and tooling

- Python 3.11, with uv for dependencies
- ruff for linting and formatting, pytest for tests
- GitHub Actions runs ruff and pytest on every push and pull request
- Tests run offline and make no AWS calls
- Code is in `src/fraudlens`, tests are in `tests`, and docs are in `docs`
- `fraudlens prep` runs the data prep job, `fraudlens train` trains the model, and `fraudlens evaluate` scores the test set. The web app is the main interface.

Each change gets its own branch and pull request, and merges into `main` once CI passes.

## Demo setup

The demo queue has about 200 transactions from December 2020:

| Type | Count |
|---|---|
| Fraud | About 100 |
| Normal | About 60 |
| Legitimate but unusual | About 40 |

- The presenter can pull a random transaction, a fraud one, or a tricky one.
- The true answer stays hidden until the presenter reveals it.
- The extra fraud is deliberate, and the demo should say so. Metrics come only from the test set, where fraud stays at its natural rate of about 0.5%.

Sample questions for Claude are in the MCP tools section of the [technical requirements](fraudlens-technical-requirements.md#mcp-tools).

The step-by-step demo script is written. It's a Word doc kept outside the repo.

## Comparison: small model vs Claude

This happens in the first week of January and isn't part of the December 31 version. The result is a short write-up comparing a small model with Claude.

TODO: Sample size.

## Deliverables

By December 31:

- GitHub repo with a README and design doc
- Screenshots
- Demo video
- LinkedIn post, which Dan will post himself

First week of January:

- Comparison write-up

TODO: Where the video and write-up get published.

## Fictional case study disclaimer

"Northwind Card Services is a fictional client, and all of the transaction data is simulated."

## Open questions

- When does the repo go public?
