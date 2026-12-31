# Deploy the web app

These steps put the analyst's page on AWS from a Mac, with sign-in and an API that connects it to the scoring and chat functions. Set up the [scoring function](deploy-scoring-lambda.md) and the [chat function](deploy-chat-lambda.md) first. The [SageMaker endpoint](deploy-model-endpoint.md) has to be running too. Run the commands in order, in one terminal window, from the project folder.

It costs close to nothing while it sits idle. Scoring uses the endpoint, and each chat question uses Claude, Guardrails, and Athena, so those cost a little.

## 1. Settings

Use your own AWS CLI profile name:

```bash
export AWS_PROFILE=fraudlens AWS_REGION=us-west-2
```

Find the bucket name with `aws s3 ls`, then:

```bash
export BUCKET=<your-bucket>
```

Check that the demo answers are there. The reveal needs this file:

```bash
aws s3 ls "s3://$BUCKET/prepared/answers/demo_queue/answers.parquet"
```

## 2. Update the scoring and chat functions

Skip this if both were deployed after the web app was added. Older copies can't read requests from the page.

```bash
uv run fraudlens package-lambda
```

```bash
aws lambda update-function-code --function-name fraudlens-scoring --zip-file fileb://data/model/scoring-lambda.zip --query LastUpdateStatus
```

```bash
uv run fraudlens package-chat-lambda
```

```bash
aws cloudformation package --template-file infra/chat.yaml --s3-bucket "$BUCKET" --s3-prefix code --output-template-file data/chat/chat-packaged.yaml
```

```bash
aws cloudformation deploy --stack-name fraudlens-chat --template-file data/chat/chat-packaged.yaml --capabilities CAPABILITY_IAM
```

The last command keeps the Claude model and the other settings from the last deploy. To check, this prints the model:

```bash
aws cloudformation describe-stacks --stack-name fraudlens-chat --query "Stacks[0].Parameters[?ParameterKey=='ModelId'].ParameterValue" --output text
```

If it isn't the one you want, run the deploy command again with the model at the end, like `--parameter-overrides ModelId=anthropic.claude-haiku-4-5-20251001-v1:0`. The [chat steps](deploy-chat-lambda.md#change-the-model-endpoint-or-daily-limit) list the options.

## 3. Create the web app

```bash
uv run fraudlens package-answers-lambda
```

```bash
aws cloudformation package --template-file infra/web.yaml --s3-bucket "$BUCKET" --s3-prefix code --output-template-file data/web/web-packaged.yaml
```

This one takes about five to ten minutes, mostly for CloudFront:

```bash
aws cloudformation deploy --stack-name fraudlens-web --template-file data/web/web-packaged.yaml --capabilities CAPABILITY_IAM --parameter-overrides BucketName="$BUCKET"
```

If it fails and says the account has to be verified before it can use CloudFront, open a case with AWS Support. That happens on some newer accounts.

## 4. Upload the page

```bash
export SITE=$(aws cloudformation describe-stacks --stack-name fraudlens-web --query "Stacks[0].Outputs[?OutputKey=='SiteBucket'].OutputValue" --output text)
```

The sample cases stay behind, since the live page doesn't use them:

```bash
aws s3 sync web "s3://$SITE" --exclude "sample-*" --exclude config.js --cache-control no-cache
```

The stack writes the page's settings, so there's nothing to fill in. None of them are secret.

```bash
aws cloudformation describe-stacks --stack-name fraudlens-web --query "Stacks[0].Outputs[?OutputKey=='PageConfig'].OutputValue" --output text > data/web/config.js
```

```bash
aws s3 cp data/web/config.js "s3://$SITE/config.js" --cache-control no-cache
```

## 5. Add yourself as an analyst

Nobody can sign themselves up. Put in your email address:

```bash
export ANALYST=<your-email>
```

```bash
export USERS=$(aws cloudformation describe-stacks --stack-name fraudlens-web --query "Stacks[0].Outputs[?OutputKey=='UserPoolId'].OutputValue" --output text)
```

```bash
aws cognito-idp admin-create-user --user-pool-id "$USERS" --username "$ANALYST" --user-attributes Name=email,Value="$ANALYST" Name=email_verified,Value=true --query User.UserStatus
```

AWS emails you a temporary password that works for seven days. Check your spam folder if it doesn't show up. You'll pick your own password the first time you sign in.

## 6. Try it

This prints the page's address:

```bash
aws cloudformation describe-stacks --stack-name fraudlens-web --query "Stacks[0].Outputs[?OutputKey=='PageAddress'].OutputValue" --output text
```

Open it, sign in, and pull a transaction. The first score can take a minute or so while the model wakes up. Then:

1. Pull one with each of the three picks.
2. Ask Claude why it got that decision, then ask a follow-up.
3. On a referred case, choose Fraud or Legitimate. Then reveal the true label.

If something fails, look at that function's log. The names are `fraudlens-scoring`, `fraudlens-chat`, and `fraudlens-answers`:

```bash
aws logs tail /aws/lambda/fraudlens-scoring --since 15m
```

## Who can read the true labels

Only the `fraudlens-answers` function, and only for the transactions in the demo queue. Its role can open that one file and nothing else in the data bucket. The scoring and chat roles still can't read any of `prepared/answers/`.

For the Fraud and Tricky picks, that function chooses a transaction and sends back only its ID. The scoring function and Claude aren't told which pick was used. The label goes to the page only when the analyst clicks reveal.

## Update it later

After changing the page, repeat step 4. After changing `infra/web.yaml` or the answers function, repeat step 3.

## Clean up

This deletes the page's own bucket, the sign-ins, the API, and the answers function. The data, the scores, and the other two functions stay.

```bash
aws s3 rm "s3://$SITE" --recursive
```

```bash
aws cloudformation delete-stack --stack-name fraudlens-web
```
