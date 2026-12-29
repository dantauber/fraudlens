# Deploy the model endpoint

These steps put the trained model on a SageMaker serverless endpoint from a Mac. Train the model first with `uv run fraudlens train`, and have an S3 bucket ready. Run the commands in order, in one terminal window, from the project folder.

A serverless endpoint has no compute charge while it's idle. The test in step 5 should cost less than a cent.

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

## 2. Pack and upload the model

```bash
uv run fraudlens package
```

```bash
aws s3 cp data/model/model.tar.gz "s3://$BUCKET/models/v1/model.tar.gz"
```

## 3. Create the role

The role can read the model file, pull AWS's XGBoost container, and write logs and metrics.

```bash
aws iam create-role --role-name fraudlens-sagemaker-endpoint --assume-role-policy-document '{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Principal":{"Service":"sagemaker.amazonaws.com"},"Action":"sts:AssumeRole"}]}'
```

```bash
cat > /tmp/fraudlens-endpoint-policy.json <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "s3:GetObject",
      "Resource": "arn:aws:s3:::${BUCKET}/models/*"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ecr:BatchCheckLayerAvailability",
        "ecr:GetDownloadUrlForLayer",
        "ecr:BatchGetImage"
      ],
      "Resource": "arn:aws:ecr:us-west-2:246618743249:repository/sagemaker-xgboost"
    },
    {
      "Effect": "Allow",
      "Action": [
        "ecr:GetAuthorizationToken",
        "cloudwatch:PutMetricData",
        "logs:CreateLogGroup",
        "logs:CreateLogStream",
        "logs:PutLogEvents",
        "logs:DescribeLogStreams"
      ],
      "Resource": "*"
    }
  ]
}
EOF
```

```bash
aws iam put-role-policy --role-name fraudlens-sagemaker-endpoint --policy-name endpoint --policy-document file:///tmp/fraudlens-endpoint-policy.json
```

## 4. Create the endpoint

The model uses AWS's XGBoost 3.2-0 container. `246618743249` is AWS's own account for it in us-west-2. The [package.py](../src/fraudlens/model/package.py) notes explain the settings.

```bash
cat > /tmp/fraudlens-container.json <<EOF
{
  "Image": "246618743249.dkr.ecr.us-west-2.amazonaws.com/sagemaker-xgboost:3.2-0",
  "ModelDataUrl": "s3://${BUCKET}/models/v1/model.tar.gz",
  "Environment": {
    "SAGEMAKER_PROGRAM": "inference.py",
    "SAGEMAKER_SUBMIT_DIRECTORY": "/opt/ml/model/code",
    "SAGEMAKER_MODEL_SERVER_WORKERS": "1",
    "PIP_TARGET": "/tmp/fraudlens-code",
    "PYTHONPATH": "/opt/ml/model/code"
  }
}
EOF
```

```bash
aws sagemaker create-model --model-name fraudlens-model-v1 --execution-role-arn "arn:aws:iam::${ACCOUNT}:role/fraudlens-sagemaker-endpoint" --primary-container file:///tmp/fraudlens-container.json
```

If it says the role can't be assumed, wait 10 seconds and run it again. New roles take a moment to work.

This sets 2 GB of memory and up to five requests at once:

```bash
aws sagemaker create-endpoint-config --endpoint-config-name fraudlens-scoring-v1 --production-variants '[{"VariantName":"AllTraffic","ModelName":"fraudlens-model-v1","ServerlessConfig":{"MemorySizeInMB":2048,"MaxConcurrency":5}}]'
```

```bash
aws sagemaker create-endpoint --endpoint-name fraudlens-scoring --endpoint-config-name fraudlens-scoring-v1
```

This waits until it's ready, which usually takes a few minutes:

```bash
aws sagemaker wait endpoint-in-service --endpoint-name fraudlens-scoring
```

## 5. Test it

This sends 30 transactions and compares the scores, SHAP values, and decisions with the local model. The first call can be slow while the endpoint wakes up.

```bash
uv run fraudlens check-endpoint
```

The last line should be "The endpoint matches the local model." If something failed, the reason is in the logs:

```bash
aws logs tail /aws/sagemaker/Endpoints/fraudlens-scoring --since 1h
```

## Delete it

This removes the endpoint. While it's gone, every transaction the app scores goes to an analyst without a score.

```bash
aws sagemaker delete-endpoint --endpoint-name fraudlens-scoring
```

To bring it back, run the last two commands in step 4 again.

To remove the rest too:

```bash
aws sagemaker delete-endpoint-config --endpoint-config-name fraudlens-scoring-v1
```

```bash
aws sagemaker delete-model --model-name fraudlens-model-v1
```

```bash
aws iam delete-role-policy --role-name fraudlens-sagemaker-endpoint --policy-name endpoint
```

```bash
aws iam delete-role --role-name fraudlens-sagemaker-endpoint
```
