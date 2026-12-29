# FraudLens Technical Requirements and Architecture

Purpose: the technical requirements and architecture for FraudLens, the fraud scoring solution proposed for Northwind Card Services.

> Status: draft. TODO marks what's still open. Northwind is a fictional client.

## Scope

This doc covers how FraudLens works: its components, data flow, and security. The [business requirements](fraudlens-business-requirements.md) cover why it's needed and what it has to do.

FraudLens would be delivered in two stages:

- **Proof of value (POV):** a working slice of the solution that scores held-back historical transactions, so Northwind can judge it before connecting the live feed.
- **Production:** real-time scoring of every card transaction from the core banking feed.

Everything below describes the POV unless it says "production".

## Architecture overview

![FraudLens architecture on AWS](architecture-customer.drawio.svg)

1. **Prepare.** A batch job on EC2 cleans the historical transactions, swaps card numbers for tokens, builds features, splits the data by date, and saves it to S3.
2. **Train.** SageMaker trains the fraud model and hosts it on an endpoint.
3. **Score.** A Lambda function calls the model, turns the score into a decision, and returns approve, decline, or refer.
4. **Investigate.** A second Lambda function gives Claude MCP tools that look up answers in S3 using Athena. Bedrock Guardrails check the questions and answers.

All services run in the us-west-2 (Oregon) region. The business process is in the [as-is](bpmn/as-is.svg) and [to-be](bpmn/to-be.svg) diagrams.

### What changes in production

| Area | POV | Production |
|---|---|---|
| Transactions | Held-back historical transactions, pulled by the analyst | Core banking real-time feed, through a REST scoring API |
| Model hosting | SageMaker serverless endpoint, deleted after each run | SageMaker real-time endpoint, to avoid cold starts |
| Alerts | Shown in the web app | EventBridge also routes decline and alert events |
| Existing rules engine | Not connected | Compared with the model in shadow mode. After that, the model makes the decisions. |

## Components

### Data prep job

A batch job on EC2 (Ubuntu), run when needed. This is the only thing EC2 is used for. Card numbers become tokens here, using an HMAC key in AWS KMS.

### Risk scoring model

- **Model:** custom-trained on Northwind's historical transactions with SageMaker's built-in XGBoost algorithm. It returns a score from 0 to 1.
- **Labels:** confirmed fraud from chargebacks, which can lag 30 to 60 days.
- **Evaluation:** data is split by date, so the model is always tested on transactions newer than the ones it learned from. Final metrics come from a test set that's only run once.
- **Left out of the model:** age, gender, ZIP code, city, IP address, and device.

TODO: Final feature list.

### Decision logic

The model's score alone decides the result.

| Result | When |
|---|---|
| Decline | The score is very high. The model can decline on its own. |
| Refer | The score is in the middle, so it goes to an analyst. |
| Approve | The score is low. |

If the model is unavailable, the transaction is referred to an analyst with a "model unavailable" reason, and the error is logged.

Every flag and decline carries a reason code. SHAP shows which features pushed the score up, and the top few are turned into plain-language reasons for the analyst.

SHAP runs inside the SageMaker endpoint. A short custom inference script returns the score along with the SHAP values, which XGBoost calculates itself. The scoring Lambda function turns the top few into reasons and saves them with the score.

TODO: The wording for each reason.

TODO: Score cutoffs, picked from the validation data.

### Data and query layer

S3 holds the clean transactions, features, models, held-back transactions, and score history. Athena queries the clean transactions and score history with SQL, using the Glue Data Catalog.

TODO: Table schemas and file formats.

### Web app

A serverless web app where the analyst signs in, pulls a transaction, sees the result, and asks questions.

- **CloudFront** serves the web page from S3 over HTTPS.
- **Cognito** handles sign-in.
- **API Gateway** checks the login and sends requests to the scoring and chat Lambda functions.

The transaction view includes the customer's name and home city. The name is for the analyst's screen only.

TODO: Screens and API routes.

### AI assistant

Claude on Amazon Bedrock explains the result and answers the analyst's questions after a transaction is scored. It doesn't score transactions. The chat Lambda function calls it.

- Claude gets a customer ID instead of the customer's name. If an analyst types a name into a question, Claude will see it.
- Claude only states facts it looked up with a tool.
- Each answer shows which queries ran.
- If the data can't answer a question, Claude says so, and the question is logged so the team can decide whether to add a tool for it.

### MCP tools

Each tool runs a preset, read-only SQL query in Athena. Claude doesn't write its own SQL. The tools need to cover questions like these:

- Why was this transaction flagged?
- What other transactions look like this one?
- Who else has used this IP address or device?
- Which home cities have the most fraud?
- Is the model fair across age groups?

Only a group-totals tool can read age range and gender.

Tool results never include customer names. If an analyst asks about someone by name, a lookup tool matches the name and returns only the customer ID.

TODO: Tool names, inputs, and outputs.

## Data flow

1. The analyst signs in and pulls a held-back transaction, one the model hasn't seen before.
2. The scoring Lambda function gets a score from the model and turns it into a decision.
3. The analyst sees approve, decline, or refer with the reasons, and the score is saved to the score history.
4. The analyst asks questions. Claude calls the MCP tools and answers from the rows that come back.

In production, step 1 is replaced by the core banking feed, and only referred transactions go to an analyst.

## Non-functional requirements

Production targets are in section 5.2 of the [business requirements](fraudlens-business-requirements.md).

TODO: Latency, throughput, and availability targets for the POV.

## Security and compliance

- **Access:** least-privilege IAM roles for each service, and Cognito sign-in for analysts. No long-lived AWS access keys.
- **Card numbers:** full card numbers stay in the EC2 prep step. After that, only the token, the BIN, and the last four digits are kept.
- **Encryption:** KMS at rest and TLS 1.2 or higher in transit.
- **Personal data:** analysts see the customer's name and home city. Tools and scoring results give Claude a customer ID, not a name. Street address is dropped during data prep.
- **Age and gender:** group totals only. They're never used to score a transaction or judge one person.
- **Bedrock Guardrails:** filters block full card numbers, CVVs, and PINs, and attempts to override the assistant's instructions. A denied topic blocks questions that ask Claude to judge a person or transaction by age, gender, or other protected traits.
- **PCI:** designed to align with PCI DSS v4.0.1. It hasn't been assessed.

## Monitoring and logging

CloudTrail logs AWS API activity, each score is saved to the score history in S3, and questions the assistant can't answer are logged.

TODO: Application logs, metrics, and alerts.

## Testing strategy

- **Code:** automated tests run offline on every change, with AWS calls mocked.
- **Model:** final metrics come from the test set.
- **Assistant:** a set of questions checks Claude's answers and the guardrails, including questions it should refuse and questions the data can't answer.

TODO: Integration tests.

## Open questions

- What are the score cutoffs?
