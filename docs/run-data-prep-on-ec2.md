# Run the data prep job on EC2

This is the only step that uses EC2. It turns card numbers into tokens with a KMS key, prepares the data, and uploads it to S3. To run it on your own computer instead, without AWS, see the [README](../README.md#run-it-locally).

## Before you start

You'll need:

- An Ubuntu instance in us-west-2 with [uv](https://docs.astral.sh/uv/) installed and this repo cloned
- A separate disk at `/data` with `fraudTrain.csv` and `fraudTest.csv` on it
- An HMAC_256 key in AWS KMS, and an S3 bucket
- An IAM instance role attached to the instance, which supplies the credentials. Don't put AWS access keys on the machine.

The role needs `kms:GenerateMac` on the key and `s3:PutObject` on the bucket's `prepared/` folder.

## Run it

```bash
uv sync --all-extras
```

```bash
cp .env.example .env
```

Fill in `.env` and remove the `AWS_PROFILE` line, which is only for local use. Set:

- `FRAUDLENS_RAW_DIR=/data`
- `FRAUDLENS_TOKENIZER=kms` and `KMS_KEY_ID`
- `FRAUDLENS_UPLOAD=true` and `S3_BUCKET`

Then:

```bash
uv run --env-file .env fraudlens prep
```

## Clean up

Once the upload is done, stop the instance and delete the raw data disk, since it holds the full card numbers.
