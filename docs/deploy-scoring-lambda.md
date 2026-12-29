# Deploy the scoring Lambda function

These steps put the scoring function on AWS from a Mac. The SageMaker endpoint `fraudlens-scoring` has to be [running](deploy-model-endpoint.md), and the prepared data has to be in S3. Run the commands in order, in one terminal window, from the project folder.

## 1. Settings

Use your own AWS CLI profile name:

```bash
export AWS_PROFILE=fraudlens AWS_REGION=us-west-2
```

Find the bucket name with `aws s3 ls`, then:

```bash
export BUCKET=<your-bucket>
```

```bash
export ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
```

## 2. Pack the function

```bash
uv run fraudlens package-lambda
```

This writes `data/model/scoring-lambda.zip`, with the cutoffs from training inside.

## 3. Create the role

The role can read the demo queue and the customer names, add files under `scores/`, call this one endpoint, and write its own logs. It can't read `prepared/answers/`, where the real labels are.

```bash
aws iam create-role --role-name fraudlens-scoring-lambda --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"lambda.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
```

```bash
cat > /tmp/fraudlens-scoring-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": [
        "arn:aws:s3:::${BUCKET}/prepared/demo_queue/queue.parquet",
        "arn:aws:s3:::${BUCKET}/prepared/customers/customers.parquet"
      ]
    },
    {
      "Effect": "Allow",
      "Action": "s3:PutObject",
      "Resource": "arn:aws:s3:::${BUCKET}/scores/*"
    },
    {
      "Effect": "Allow",
      "Action": "sagemaker:InvokeEndpoint",
      "Resource": "arn:aws:sagemaker:us-west-2:${ACCOUNT}:endpoint/fraudlens-scoring"
    },
    {
      "Effect": "Allow",
      "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
      "Resource": "arn:aws:logs:us-west-2:${ACCOUNT}:log-group:/aws/lambda/fraudlens-scoring:*"
    }
  ]
}
EOF
```

```bash
aws iam put-role-policy --role-name fraudlens-scoring-lambda --policy-name scoring --policy-document file:///tmp/fraudlens-scoring-policy.json
```

## 4. Create the function

The log group comes first, so logs are deleted after 30 days:

```bash
aws logs create-log-group --log-group-name /aws/lambda/fraudlens-scoring
```

```bash
aws logs put-retention-policy --log-group-name /aws/lambda/fraudlens-scoring --retention-in-days 30
```

The layer is AWS's own pandas layer, which has the library that reads the Parquet files:

```bash
aws lambda create-function \
  --function-name fraudlens-scoring \
  --runtime python3.11 \
  --architectures x86_64 \
  --handler fraudlens.scoring.handler.handler \
  --role arn:aws:iam::${ACCOUNT}:role/fraudlens-scoring-lambda \
  --zip-file fileb://data/model/scoring-lambda.zip \
  --layers arn:aws:lambda:us-west-2:336392948345:layer:AWSSDKPandas-Python311:35 \
  --environment "Variables={BUCKET=${BUCKET},ENDPOINT_NAME=fraudlens-scoring}" \
  --memory-size 1024 \
  --timeout 150
```

If it says the role can't be assumed, wait 10 seconds and run it again. New roles take a moment to work.

```bash
aws lambda wait function-active-v2 --function-name fraudlens-scoring
```

## 5. Test it

```bash
aws lambda invoke --function-name fraudlens-scoring --cli-binary-format raw-in-base64-out --cli-read-timeout 160 --payload '{"pick": "random"}' /tmp/fraudlens-score.json
```

```bash
python3 -m json.tool /tmp/fraudlens-score.json
```

The first call can be slow while the function and the endpoint wake up. Check that `model_available` is `true`. If it's `false`, the function couldn't use the endpoint, so it sent the transaction to an analyst. The error is in the logs:

```bash
aws logs tail /aws/lambda/fraudlens-scoring --since 10m
```

To see the saved results:

```bash
aws s3 ls s3://${BUCKET}/scores/ --recursive
```

To score a certain transaction, send `{"transaction_id": "..."}` as the payload.

## Update it later

After changing the code or the model:

```bash
uv run fraudlens package-lambda
```

```bash
aws lambda update-function-code --function-name fraudlens-scoring --zip-file fileb://data/model/scoring-lambda.zip
```

## Clean up

This removes the function, its logs, and its role. The saved scores and the endpoint stay.

```bash
aws lambda delete-function --function-name fraudlens-scoring
```

```bash
aws logs delete-log-group --log-group-name /aws/lambda/fraudlens-scoring
```

```bash
aws iam delete-role-policy --role-name fraudlens-scoring-lambda --policy-name scoring
```

```bash
aws iam delete-role --role-name fraudlens-scoring-lambda
```
