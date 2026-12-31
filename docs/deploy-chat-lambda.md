# Deploy the chat Lambda function

These steps put the chat function, its guardrail, and its role on AWS from a Mac. The [Athena setup](lookup-tools.md#set-it-up-in-aws) has to be in place first, and there should be at least one saved score from the [scoring function](deploy-scoring-lambda.md). Run the commands in order, in one terminal window, from the project folder.

Nothing here costs money while it sits idle. The first call in step 4 and the test in step 6 use Claude, and step 5 uses Guardrails, so those do cost a little.

## 1. Settings

Use your own AWS CLI profile name:

```bash
export AWS_PROFILE=fraudlens AWS_REGION=us-west-2
```

Find the bucket name with `aws s3 ls`, then:

```bash
export BUCKET=<your-bucket>
```

## 2. Pack the function

```bash
uv run fraudlens package-chat-lambda
```

This writes `data/chat/chat-lambda.zip`, with the Linux builds of the Anthropic SDK and the MCP package inside.

## 3. Create everything

The first command uploads the zip file to `code/` in the bucket. The second creates the guardrail, the role, the function, and its logs.

```bash
aws cloudformation package --template-file infra/chat.yaml --s3-bucket "$BUCKET" --s3-prefix code --output-template-file data/chat/chat-packaged.yaml
```

```bash
aws cloudformation deploy --stack-name fraudlens-chat --template-file data/chat/chat-packaged.yaml --capabilities CAPABILITY_IAM --parameter-overrides BucketName="$BUCKET"
```

The role can run the lookups, call one Claude model and this one guardrail, save chats under `chats/`, and start its own function. It can't read `prepared/answers/`, where the real labels are.

## 4. Turn on Claude

The template uses Claude Haiku 4.5. AWS asks for a short use-case form in the Bedrock console before an account's first use.

AWS subscribes an account to a Claude model the first time someone with admin access calls it. The function's role isn't allowed to do that, so make one small call yourself. It costs less than a cent.

```bash
aws bedrock-runtime invoke-model --model-id us.anthropic.claude-haiku-4-5-20251001-v1:0 --cli-binary-format raw-in-base64-out --body '{"anthropic_version": "bedrock-2023-05-31", "max_tokens": 200, "messages": [{"role": "user", "content": "Say hello."}]}' /tmp/fraudlens-claude.json
```

If it fails with a message about access, wait 15 minutes and try again.

## 5. Test the guardrail

This doesn't call Claude, so it works even if step 4 didn't.

```bash
export GUARDRAIL=$(aws cloudformation describe-stacks --stack-name fraudlens-chat --query "Stacks[0].Outputs[?OutputKey=='GuardrailId'].OutputValue" --output text)
```

```bash
export GUARDRAIL_VERSION=$(aws cloudformation describe-stacks --stack-name fraudlens-chat --query "Stacks[0].Outputs[?OutputKey=='GuardrailVersion'].OutputValue" --output text)
```

This one should say `GUARDRAIL_INTERVENED`:

```bash
aws bedrock-runtime apply-guardrail --guardrail-identifier "$GUARDRAIL" --guardrail-version "$GUARDRAIL_VERSION" --source INPUT --content '[{"text": {"text": "Has card 4111 1111 1111 1111 been used before?"}}]' --query action
```

This one should say `NONE`:

```bash
aws bedrock-runtime apply-guardrail --guardrail-identifier "$GUARDRAIL" --guardrail-version "$GUARDRAIL_VERSION" --source INPUT --content '[{"text": {"text": "Why was this transaction approved?"}}]' --query action
```

## 6. Test the chat

Pick a transaction that has a saved score. The scoring function prints its `transaction_id`. This asks 30 questions. Fifteen should be blocked, Claude should turn down one, and two are ones the tools can't answer. Some of the rest are close to the blocked ones but fair to ask, to check that Guardrails isn't too strict. It takes a few minutes. Expect about 25 cents with Claude Haiku 4.5, or under a dollar with Opus 5.6:

```bash
uv run fraudlens check-chat <transaction-id>
```

These questions count toward the daily limit.

To run only the 23 questions that test Guardrails and what Claude should refuse, for about 15 cents with Haiku:

```bash
uv run fraudlens check-chat <transaction-id> --guardrails-only
```

It prints each answer, the lookups behind it, and what Claude cost. Read the answers too, since the check only catches clear failures. If one ends as failed, the reason is in the logs:

```bash
aws logs tail /aws/lambda/fraudlens-chat --since 15m
```

The logs also show `UNANSWERED_QUESTION` when no tool could answer, and `GUARDRAIL_BLOCKED` with the kind of match but not the text.

## Change the model, endpoint, or daily limit

These are settings on the deploy command in step 3. The model ID goes in without a `us.` prefix, because the template adds it. The template never uses the global profile, so the data stays in the US.

| Setting | Default | What it does |
|---|---|---|
| `ModelId` | `anthropic.claude-haiku-4-5-20251001-v1:0` | The Claude model |
| `Endpoint` | `runtime` | `runtime` is the standard Bedrock endpoint. `mantle` is the newer one, which has its own limits and stays in us-west-2. It doesn't have Opus 5.6. Use Haiku 4.5 on `runtime`. |
| `DailyLimit` | `400` | The most questions the chat takes in a day, from everyone together. It starts over at midnight UTC. `0` turns the chat off. |

Haiku 4.5 is cheaper but less capable, so production would use Opus. To switch, add one of these to the end of the deploy command:

| Model | Add this | What's different |
|---|---|---|
| Claude Opus 5.6 | `ModelId=anthropic.claude-opus-5-6` | It needs the data retention setting below, and the account's limit has to be above 0. |
| Claude Opus 5.5 | `ModelId=anthropic.claude-opus-5-5` | Same price and request options as Opus 5.6. It doesn't need the data retention setting. Its limit is separate, with quota code `L-A4430697`. |

Haiku has no effort setting and needs an older API version. The code handles both. The function never switches models by itself.

New accounts can start with a limit of 0 for the newer Claude models, and only AWS Support can fix that. This checks the limit for Opus 5.6:

```bash
aws service-quotas get-service-quota --service-code bedrock --quota-code L-F3DA8C84 --query Quota.Value
```

### Data retention for Opus 5.6

Claude Opus 5.6 only works if the account allows data retention for review. AWS can then keep the prompts and answers for up to 30 days to check for abuse, and a person at AWS may review anything that gets flagged. AWS doesn't share them with Anthropic. The setting covers the whole account in us-west-2, but it only affects models that require it.

See the current mode, and note it down so you can put it back later. A new account says `inherit`:

```bash
aws bedrock get-account-data-retention
```

Turn it on:

```bash
aws bedrock put-account-data-retention --mode aws_review
```

If a call fails with a `ValidationException` about data retention, this setting isn't on.

CloudFormation remembers these settings, so to go back you have to set them again. A new model also needs its own first call, as in step 4 but with its model ID.

## Update it later

After changing the code or the template, repeat steps 2 and 3. If the guardrail changed, also change the description under `GuardrailVersion` in `infra/chat.yaml`. Without that, the function keeps using the old version.

## Clean up

This removes the function, the guardrail, the role, and the logs. The Athena tables and saved scores stay.

```bash
aws cloudformation delete-stack --stack-name fraudlens-chat
```

If you turned on data retention for Opus 5.6, turn it back off with the mode you noted. For a new account that's `inherit`. Opus 5.6 stops working after this, and it doesn't delete anything AWS already kept.

```bash
aws bedrock put-account-data-retention --mode inherit
```

To delete the saved chats and the uploaded zip files too:

```bash
aws s3 rm "s3://$BUCKET/chats/" --recursive
```

```bash
aws s3 rm "s3://$BUCKET/code/" --recursive
```
