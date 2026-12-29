# FraudLens project rules

## Tooling

- Python 3.11. Use uv for dependencies and for running things (`uv run ...`).
- Lint and format with ruff, line length 100. Run `uv run ruff check` and `uv run ruff format` before committing.
- When dependencies change, run `uv lock` and commit `uv.lock`.

## Where things run

- **Mac (Intel): dev, offline tests, model training, and deploys.** Install with `uv sync --extra dev`. Don't install the sagemaker extra here.
- **EC2 (Ubuntu): the batch data prep step only.** Install with `uv sync --all-extras`. Credentials come from the attached IAM instance role.
- **SageMaker: the serverless endpoint.** The model is trained on the Mac. A SageMaker training job is in the target design but isn't built. Delete the endpoint after each run.
- **CloudFront, Cognito, and API Gateway: the front of the web app.** CloudFront serves the page from S3, Cognito handles login, and API Gateway routes requests to Lambda.
- **Lambda: the web app backend.** Scoring calls the SageMaker endpoint, and the model's score alone decides the result. There are no fraud rules. Chat calls Claude on Bedrock with Guardrails and runs the MCP tools, which query Athena. Credentials come from each function's IAM role.
- Everything on AWS runs in us-west-2.
- No AWS access keys on EC2, in Lambda, or in the repo.
- CI runs on Ubuntu with the dev extra only and has no AWS credentials.

## Tests

- Tests run offline and make no AWS calls. Mock or stub anything that would reach AWS.
- The sagemaker extra isn't installed on the Mac or in CI, so tests can't depend on it.

## Secrets and data

- Never commit secrets, `.env`, or anything in `data/`.
- `.env.example` holds placeholders only.
- Don't send customer names to Claude. Prompts and MCP tool results use a customer ID instead.

## Docs

- `docs/fraudlens-business-requirements.md` and `docs/fraudlens-technical-requirements.md` are written for the customer, Northwind. Keep portfolio details out of them, such as the simulated data, budget, demo, and ship date.
- Portfolio details go in `docs/portfolio-project-requirements.md`. The budget figure appears only there.
- The business requirements come from a Word doc, which is the source of truth. Change the Word doc and the `.md` together.
- No em-dashes.
- Keep the tone casual-professional.
