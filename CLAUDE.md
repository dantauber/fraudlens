# FraudLens project rules

## Tooling

- Python 3.11. Use uv for dependencies and for running things (`uv run ...`).
- Lint and format with ruff, line length 100. Run `uv run ruff check` and `uv run ruff format` before committing.
- When dependencies change, run `uv lock` and commit `uv.lock`.

## Where things run

- **Mac (Intel): dev and offline tests only.** Install with `uv sync --extra dev`. Don't install the sagemaker extra here.
- **EC2 (Ubuntu): anything that calls AWS**, including Bedrock, SageMaker, and Athena. Install with `uv sync --all-extras`. Credentials come from the attached IAM instance role.
- No AWS access keys on the instance or in the repo.
- CI runs on Ubuntu with the dev extra only and has no AWS credentials.

## Tests

- Tests run offline and make no AWS calls. Mock or stub anything that would reach AWS.
- The sagemaker extra isn't installed on the Mac or in CI, so tests can't depend on it.

## Secrets and data

- Never commit secrets, `.env`, or anything in `data/`.
- `.env.example` holds placeholders only.

## Docs

- No em-dashes.
- Keep the tone casual-professional. It shouldn't read as AI-generated.
