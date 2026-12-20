# FraudLens

A card fraud analyzer using Python risk signals, Claude on Amazon Bedrock, an MCP server, and a small model vs Claude comparison

This is the project scaffold. The analyzer itself isn't built yet.

## Setup

You'll need [uv](https://docs.astral.sh/uv/). It installs Python 3.11 for you if you don't have it.

### Local dev (macOS)

For building and offline tests. Nothing here calls AWS.

```bash
uv sync --extra dev
```

### Cloud runs (EC2, Ubuntu)

For anything that uses Bedrock, SageMaker, or Athena. Attach an IAM instance role to the instance and let it supply the credentials. Don't put AWS access keys on the machine.

```bash
uv sync --all-extras
cp .env.example .env
```

Fill in `.env` and remove the `AWS_PROFILE` line, which is only for local use.

## Run

```bash
uv run fraudlens
```

For now this prints the help text.

To run the checks:

```bash
uv run ruff check
uv run pytest
```

## License

MIT. See [LICENSE](LICENSE).
