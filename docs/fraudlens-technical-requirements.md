# FraudLens Technical Requirements and Architecture

Purpose: the technical requirements and architecture for FraudLens, the fraud scoring solution proposed for Northwind Card Services.

> Status: draft. TODO marks what's still open. Northwind is a fictional client.

## Scope

This doc covers how FraudLens works: its components, data flow, and security. The [business requirements](fraudlens-business-requirements.pdf) cover why it's needed and what it has to do.

FraudLens would be delivered in two stages:

- **Proof of value (POV):** a working slice of the solution that scores held-back historical transactions, so Northwind can judge it before connecting the live feed.
- **Production:** real-time scoring of every card transaction from the core banking feed.

Everything below describes the POV unless it says "production".

## Architecture overview

![FraudLens architecture on AWS](architecture-customer.drawio.svg)

1. **Prepare.** A batch job on EC2 cleans the historical transactions, swaps card numbers for tokens, builds features, splits the data by date, and saves it to S3.
2. **Train.** The fraud model is trained with XGBoost and hosted on a SageMaker endpoint. The diagram shows training as a SageMaker job, which is the production setup.
3. **Score.** A Lambda function calls the model, turns the score into a decision, and returns approve, decline, or refer.
4. **Investigate.** A second Lambda function gives Claude MCP tools that look up answers in S3 using Athena. Bedrock Guardrails check the questions and answers.

All services run in the us-west-2 (Oregon) region. The business process is in the [as-is](bpmn/as-is.svg) and [to-be](bpmn/to-be.svg) diagrams.

### What changes in production

| Area | POV | Production |
|---|---|---|
| Transactions | Held-back historical transactions, pulled by the analyst | Core banking real-time feed, through a REST scoring API |
| Model training | Run by hand outside AWS, then uploaded to S3 | SageMaker training job |
| Model hosting | SageMaker serverless endpoint | SageMaker real-time endpoint, to avoid cold starts |
| Claude model | Claude Haiku 4.5 | Claude Opus. Opus 5.6 requires data retention for abuse review, so Northwind's privacy and compliance teams would need to approve that first. |
| Encryption and audit | S3's standard encryption, HTTPS, and CloudTrail's default 90 days of history | KMS keys, TLS 1.2 or higher, a CloudTrail trail with longer retention, and Bedrock model invocation logging |
| Alerts | Shown in the web app | EventBridge also routes decline and alert events |
| Existing rules engine | Not connected | Compared with the model in shadow mode. After that, the model makes the decisions. |

## Components

### Data prep job

A batch job on EC2 (Ubuntu), run when needed. This is the only thing EC2 is used for. Card numbers become tokens here, using an HMAC key in AWS KMS.

### Risk scoring model

- **Model:** custom-trained on Northwind's historical transactions with XGBoost. It returns a score from 0 to 1.
- **Labels:** confirmed fraud from chargebacks, which can lag 30 to 60 days.
- **Evaluation:** data is split by date, so the model is always tested on transactions newer than the ones it learned from. Final metrics come from a test set that's only run once.
- **Left out of the model:** age, gender, ZIP code, city, IP address, and device.

The model uses these features. Each one only looks at the transaction itself and the card's earlier transactions:

| Group | Features |
|---|---|
| Transaction | Amount, hour, day of the week, purchase category, online or in store, distance from home to the merchant |
| Recent activity | Hours since the last transaction, number of transactions in the past hour, 24 hours, 7 days, and 30 days, and dollars spent in the past 24 hours and 7 days |
| Compared with the card's history | Amount compared with the card's average, its largest purchase, and its average in the same category |
| Familiarity | Earlier transactions in the same category and at the same merchant |

### Decision logic

The model's score alone decides the result.

| Result | When |
|---|---|
| Decline | The score is 0.960 or higher. The model can decline on its own. |
| Refer | The score is from 0.113 up to 0.960, so it goes to an analyst. |
| Approve | The score is below 0.113. |

The cutoffs were picked on the validation data, with two goals: at least 99% of automatic declines are fraud, and at least 95% of fraud is declined or sent to an analyst. They'd be set again whenever the model is retrained.

If the model is unavailable, the transaction is referred to an analyst with a "model unavailable" reason, and the error is logged.

In the [to-be process](bpmn/to-be.svg), a referred purchase is approved right away and reviewed afterward, because the card network can't wait for an analyst. That includes purchases referred because the model is down. Northwind could choose to decline those instead.

Every flag and decline carries a reason code. SHAP shows which features pushed the score up, and the top few are turned into plain-language reasons for the analyst. An approval shows what kept the score down, plus up to two things that pushed it up if they mattered.

SHAP runs inside the SageMaker endpoint. A short custom inference script returns the score along with the SHAP values, which XGBoost calculates itself. The scoring Lambda function turns the top few into reasons and saves them with the score.

Related features are grouped so the reasons don't repeat each other. Examples of the wording:

| Reason | Example |
|---|---|
| Amount | Amount of $470.34 is far above this customer's normal (6.3 times their average) |
| Amount for the category | Amount is 4.1 times what this customer usually spends on store groceries |
| Time | Purchase was made late at night (around 11 PM) |
| Purchase type | The purchase type is online shopping |
| Distance | The merchant is about 80 km from the customer's home |
| Pace | The card was already used 3 times in the past hour |
| Recent spending | The card had already spent $900 in the past 24 hours and $1,400 in the past 7 days |
| Usual activity | The card was used 12 times in the past 30 days |
| Familiarity | The card was used at this merchant 2 times before |

### Data and query layer

S3 holds the clean transactions, features, models, held-back transactions, and score history. Athena queries the clean transactions and score history with SQL, using the Glue Data Catalog.

| Table | What's in it | Format |
|---|---|---|
| `transactions` | One row per transaction: IDs, card token, BIN, last four digits, merchant, category, amount, home city and state, IP address, device, and whether it was fraud. Split by month. | Parquet |
| `customers` | Customer ID, name, home city, and home state | Parquet |
| `demographics` | Customer ID, age range, and gender. Only the group-totals tool reads it. | Parquet |
| `scores` | One row per saved score: IDs, time, decision, score, reasons, and cutoffs. Split by date. | JSON |

### Web app

A serverless web app where the analyst signs in, pulls a transaction, sees the result, and asks questions.

- **CloudFront** serves the web page from S3 over HTTPS.
- **Cognito** handles sign-in.
- **API Gateway** checks the login and sends requests to the scoring and chat Lambda functions.

The transaction view includes the customer's name and home city. The name is for the analyst's screen only.

The app is one screen after sign-in, with the transaction and its result on one side and the chat on the other. The main routes:

| Route | What it does |
|---|---|
| `POST /api/score` | Scores a transaction and returns the decision and reasons |
| `POST /api/questions` | Sends a question to Claude |
| `GET /api/questions/{question_id}` | Checks whether the answer is ready |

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
- How much fraud was there in each age group?

Only a group-totals tool can read age range and gender.

Tool results never include customer names. If an analyst asks about someone by name, a lookup tool matches the name and returns only the customer ID.

| Tool | What it returns | Inputs |
|---|---|---|
| `get_transaction` | One transaction's details | Transaction ID |
| `get_score` | The newest saved decision, score, and reasons | Transaction ID |
| `find_similar_transactions` | Earlier transactions like this one, and how many were fraud | Transaction ID, how close the amount has to be |
| `search_transactions` | Transactions that match the filters | Customer, home city or state, merchant, category, online or not, amount, dates, known outcome |
| `get_customer_history` | How a customer usually spends | Customer ID, last day to include |
| `find_customers_sharing` | Customers who used the same IP address or device | IP address or device ID |
| `fraud_totals` | Fraud counts and rates by group | Group, filters, smallest group to show, sort order |
| `demographic_totals` | Fraud totals by age range or gender | Group, category |
| `find_customer_id` | The customer ID for a name | Full name, home city |

## Data flow

1. The analyst signs in and pulls a held-back transaction, one the model hasn't seen before.
2. The scoring Lambda function gets a score from the model and turns it into a decision.
3. The analyst sees approve, decline, or refer with the reasons, and the score is saved to the score history.
4. The analyst asks questions. Claude calls the MCP tools and answers from the rows that come back.

In production, step 1 is replaced by the core banking feed, and only referred transactions go to an analyst.

## Non-functional requirements

Production targets are in section 5.2 of the [business requirements](fraudlens-business-requirements.pdf).

The POV doesn't have its own latency, throughput, or availability targets, because a serverless endpoint can take a while to wake up.

## Security and compliance

- **Access:** least-privilege IAM roles for each service, and Cognito sign-in for analysts. No long-lived AWS access keys.
- **Card numbers:** full card numbers stay in the EC2 prep step. After that, only the token, the BIN, and the last four digits are kept.
- **Encryption:** the POV uses S3's standard encryption at rest and HTTPS in transit. Production uses KMS keys at rest and TLS 1.2 or higher in transit.
- **Personal data:** analysts see the customer's name and home city. Tools and scoring results give Claude a customer ID, not a name. Street address is dropped during data prep.
- **Age and gender:** group totals only. They're never used to score a transaction or judge one person.
- **Bedrock Guardrails:** filters block full card numbers, CVVs, and PINs, and attempts to override the assistant's instructions. A denied topic blocks questions that ask Claude to judge a person or transaction by age, gender, or other protected traits.
- **PCI:** designed to align with PCI DSS v4.0.1. It hasn't been assessed.

## Monitoring and logging

- **AWS activity:** the POV relies on CloudTrail's default 90 days of history. Production adds a trail that keeps logs longer.
- **Scores:** each score is saved to the score history in S3.
- **Application logs:** each Lambda function writes to CloudWatch, and the logs are kept for 30 days. They show when the model was unavailable, when a guardrail blocked a question, and which questions the assistant couldn't answer. Blocked text isn't logged.
- **Alerts:** the POV has none. The production alerts are in section 5.2 of the [business requirements](fraudlens-business-requirements.pdf).

## Testing strategy

- **Code:** automated tests run offline on every change, with AWS calls mocked.
- **Model:** final metrics come from the test set.
- **Assistant:** a set of questions checks Claude's answers and the guardrails, including questions it should refuse and questions the data can't answer.

- **Integration:** these checks run by hand after a deploy:
  - Send 30 transactions to the live endpoint and compare the scores, reasons, and decisions with the original model.
  - Run every lookup tool once against Athena.
  - Ask the live assistant the test questions.

## Open questions

- How should Northwind handle differences between groups of customers? The model doesn't use age or gender, but in the POV's test it missed 12.1% of the fraud on women's cards and 5.7% on men's. Most of the gap seems to come from the types of purchases. Missed fraud also ranged from 6.3% to 14.3% across age groups, which could be chance. Production needs this check on Northwind's own data before launch, and regularly after that. The assistant can't answer fairness questions, because its tools can't see these results.
- For a purchase the model couldn't score, should Northwind approve it and review it later, or decline it?
