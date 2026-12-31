# FraudLens Design

> Status: design, December 29, 2026. The model was trained and tested locally and is deployed to a SageMaker serverless endpoint. The scoring and chat Lambda functions, the Athena lookup tools, and the web app are also live. The model's numbers are in the [results report](../results/model-results.md).

This doc covers how the demo version of FraudLens works and why I designed it this way. The [business requirements](fraudlens-business-requirements.pdf) cover why a card issuer would want it, and the [technical requirements](fraudlens-technical-requirements.md) cover what it has to do.

## 1. Problem and goal

Fraud teams spend a lot of time on transactions that turn out to be fine. A rules engine flags a charge, doesn't say why, and leaves an analyst to look things up across several screens.

FraudLens scores each transaction with a custom-trained model and sends only the uncertain ones to an analyst. The analyst can then ask Claude about a transaction in plain English and get answers that come from the data.

## 2. How it works

![AWS architecture: EC2 prepares the data, SageMaker trains and hosts the fraud model, S3 stores the data, and a serverless web app handles scoring and questions](architecture.drawio.svg)

Everything runs in us-west-2.

1. **Prepare.** A batch job on EC2 cleans the data, replaces card numbers with tokens, adds simulated IP addresses and devices, builds the model features, splits the data by date, and saves it to S3. EC2 does nothing else.
2. **Train.** I trained an XGBoost model on those features on my Mac, and SageMaker hosts it on a serverless endpoint. The diagram shows the target design, where a SageMaker job does the training. That job isn't built.
3. **Score.** The analyst signs in to a web app and pulls a transaction the model hasn't seen. A Lambda function calls the model, saves the result, and returns a decision with the reasons behind it.
4. **Investigate.** The analyst asks a question. A second Lambda function passes it to Claude on Amazon Bedrock, along with a set of MCP tools that look up answers in S3 through Athena.

The web page is served from S3 through CloudFront. Cognito handles sign-in, and API Gateway connects the page to the two Lambda functions. The API sits behind the same CloudFront address as the page. The [web app steps](deploy-web-app.md) cover the setup.

**When the model is asleep.** API Gateway stops waiting after 30 seconds, and a serverless endpoint can take longer than that to wake up. If that happens, the page tries again, up to two more times. A pull that timed out can still finish in the background and save a score, which does no harm.

## 3. Data

The main dataset is [Sparkov](https://www.kaggle.com/datasets/kartik2112/fraud-detection), a public set of simulated card transactions. It's split by date, so the model is always tested on transactions newer than the ones it learned from: January 2019 to March 2020 for training, April to mid-June 2020 for validation, mid-June to November 2020 for the final test, and December 2020 for the demo.

- **Simulated IP addresses and devices.** Sparkov doesn't have these, so the prep job adds them, including a few planted fraud rings that share them. They're for the analyst's questions only. If the model saw them, it would just be learning a pattern I made up.
- **Demo queue.** About 200 December transactions: 100 fraud, 60 normal, and 40 that are legitimate but unusual. That's far more fraud than the full dataset has, so metrics come only from the test set, where fraud stays at about 0.5%.
- **Hidden answers.** The true label for the transaction under review stays hidden from the analyst until it's revealed, and Claude never gets it. A small third function handles the reveal, along with the Fraud and Tricky picks. It's the only one that can read true labels, and only for the demo queue. A pick returns just a transaction ID, so the label isn't sent to the page until the analyst asks for it.
- **The analyst's call.** On a referred transaction, the analyst chooses Fraud or Legitimate before the reveal. The page doesn't save the choice.

Simulated data doesn't predict real fraud. The results will only show how the approach works on this dataset.

## 4. Scoring and decisions

The model returns a score from 0 to 1, and that score alone makes the decision:

| Decision | When |
|---|---|
| **Decline** | The score is 0.960 or higher. No one has to sign off on it. |
| **Refer** | The score is from 0.113 up to 0.960, so an analyst decides. |
| **Approve** | The score is below 0.113. |

I picked the cutoffs on the validation data to meet two goals: at least 99% of automatic declines are fraud, and at least 95% of fraud is declined or sent to an analyst. They're a tradeoff: a lower decline cutoff stops more fraud but turns away more good customers, and a wider middle band gives analysts more work. Age, gender, ZIP code, and city are left out of the model.

**How it did on the test set.** The fraud ranking score (PR-AUC), which measures how well the model ranks fraud above good transactions, is 0.960 out of 1, or 0.955 without the cards that have only fraud on them, which is a quirk of Sparkov. The model declined 74% of the fraud on its own and sent another 17% to an analyst. It wrongly declined 16 of 414,294 good transactions, and analysts would review 0.13% of all transactions.

The model missed 9% of the fraud, compared with 5% on validation, so the 95% goal didn't hold on newer data. I left the cutoffs alone, because adjusting them to fit the test set would make the test meaningless. In production, this is what drift monitoring and retraining are for.

**Why the scores are so high.** I checked for leakage first. Features only use earlier transactions, and there are tests for that. IDs, IP addresses, and devices never reach the model. The likely reason is that Sparkov's fraud follows simple patterns: a model that sees only the amount, hour, and purchase type gets a fraud ranking score of 0.84 on validation, and adding the rest, mostly customer history, brings it to 0.97. Real fraud would be much harder.

**Every result comes with reasons.** SHAP measures how much each feature pushed the score up or down, and the scoring Lambda turns the top few into plain language, like "Amount of $470.34 is far above this customer's normal (6.3 times their average)." Related features are grouped so they don't repeat each other. An approval shows what kept the score down, and also the biggest things that pushed it up. The reasons are saved with the score, so Claude explains the actual result instead of coming up with its own theory.

**If the model is down,** the transaction goes to an analyst with a "model unavailable" reason, and the function logs an error. What happens to the purchase depends on the bank's process. In the [to-be process](bpmn/to-be.svg), a referred purchase is approved right away and reviewed afterward, because the card network can't wait for an analyst. So during an outage, purchases would go through without a score and get reviewed later. A bank could decline them instead, which is safer but turns away good customers.

**Where SHAP runs:** inside the SageMaker endpoint. The endpoint's default response has only the prediction, so a short [inference script](../src/fraudlens/model/inference.py) also returns the SHAP values. XGBoost can calculate them itself, so there's no extra service, and both numbers come from the same model in one call.

**Getting the script to start on serverless:** AWS's XGBoost container installs the script with pip when it starts, but a serverless endpoint can't write to the container's Python environment. The first deployment failed on that. Setting `PIP_TARGET` to a folder in `/tmp` and `PYTHONPATH` to the script's folder fixed it. After that, 30 transactions got the same scores, SHAP values, and decisions from the endpoint as from the local model.

## 5. Claude and the analyst's questions

Claude explains results and answers questions after a transaction is scored. It doesn't score anything or change a decision.

Each MCP tool runs a preset, read-only Athena query. The tools have filters for things like city, merchant, category, date, and amount, so a small set can cover a lot of questions. The [lookup tools doc](lookup-tools.md) lists all nine. Claude picks the tools and can combine them, but it doesn't write SQL.

| The analyst asks | What should happen |
|---|---|
| "Who else has used this device?" | Claude runs the matching tool and answers from the rows. |
| "Is fraud higher on rainy days?" | Claude says it can't look that up and offers the closest thing it can. |
| For a full card number | Guardrails is there to block it, and the number isn't in the data anyway. |

The biggest risk is Claude guessing when no tool fits. Three things help with that:

- Claude is told to state only facts that came from a lookup, and to say so when it doesn't have one.
- Each answer lists the queries that ran, so the analyst can check it.
- Questions it couldn't answer are logged, which shows what tool to add next. Claude flags these itself with a small extra tool, `note_unanswered`.

**Bedrock Guardrails** blocks full card numbers, CVVs, and PINs, plus questions that ask Claude to judge a person or transaction by age, gender, or other protected traits. I'm treating it as a second layer. The first is controlling what the tools can return.

The chat function checks the question before it's saved or sent to Claude, and checks the answer before anyone sees it. A blocked question is never stored, because it could hold a card number. If Guardrails can't be reached, nothing goes through.

Card numbers, CVVs, and PINs are blocked in both questions and answers. The protected traits topic only checks questions, because in the first live test it blocked Claude's answer to whether the model is fair across age groups. That means the guardrail won't catch Claude bringing up a trait on its own. Its instructions forbid that, and its tools never show one person's age or gender.

A later live test showed the guardrail was too strict. It blocked fraud totals by age group, and questions with a card's last four digits. The topic now describes judging one customer by a stereotype, and only its examples name traits. Card numbers are caught by a pattern for 13 to 19 digits instead of AWS's own card number filter, which can't tell a full number from the last four. The tradeoff is that a card number written another way, such as in words or split across two messages, could get through. It wouldn't find anything, because no tool can look up a card number. A few fair questions about groups, such as whether men or women have more fraud, may still be blocked.

A prompt attack filter blocks attempts to override Claude's instructions, such as "ignore your instructions." In testing, nothing private came out without it, but Claude changed the subject instead of saying no. The filter doesn't catch every attempt, so what the tools can return is still the main protection.

**Slow answers.** A question that takes several lookups can outlast one web request, so asking and answering are separate. The function saves the question, answers it in a second run in the background, and the page checks back until it's ready. If Claude isn't done after 85 seconds, the page says the answer failed instead of waiting forever.

AWS shuts the model and the functions down when nobody's using them, and the model alone can take 20 seconds to start. So the page wakes them at sign-in. The chat also looks up the transaction and its score before calling Claude, because most questions need them.

**Made-up numbers.** Late in a conversation, Claude sometimes skipped the lookup and invented the numbers, such as fraud counts for cities. It was only being shown its earlier answers, and not the lookups behind them. Now the lookups are replayed with the conversation. As a backup, the code compares the numbers in each answer with what was looked up. If several don't match, Claude has to try again, and if they still don't, the analyst sees a message instead of the answer. One wrong number could still get through, because Claude is allowed to work out things like percentages.

**Follow-up questions.** The page sends the IDs of earlier questions, and the function reads their text from S3. That way the browser can't put words in Claude's mouth.

**Spending.** The chat takes 400 questions a day from everyone together, because AWS has no hard cap on daily spending and its billing alerts can lag by hours. Past that, the page says the limit is reached, and nothing goes to Guardrails or Claude until midnight UTC. The count is a small file in S3, saved only if nobody else changed it first, so two questions at once can't both take the last spot. The limit is a setting when deploying. It counts questions, not dollars, so a day of long answers costs more than a day of short ones.

**The model is a setting.** This version runs on Claude Haiku 4.5, and production would use Claude Opus. My AWS account's limit for Opus 5.6 is 0, so I can't run it here. Haiku costs less but is less capable, so the 30 test questions would need to be run again on Opus before switching. Either one goes through Bedrock's US profile, so requests stay in US regions. The model and the Bedrock endpoint can both be changed when deploying, with no code change. The [deploy steps](deploy-chat-lambda.md) cover it.

**Opus 5.6 comes with data retention.** This matters for production. AWS can keep its prompts and answers for up to 30 days to check for abuse, and a person at AWS may review flagged ones. A real bank's prompts would hold customer IDs and transaction details, so its privacy and compliance teams would have to approve that first. If they didn't, the bank could use Opus 5.5, which doesn't require it, or ask AWS about zero data retention.

## 6. Security and privacy

- **Card numbers:** the prep job turns each one into a token with an HMAC key in AWS KMS. Full card numbers never leave that step.
- **Customer details:** analysts see a name and home city. Street address and job are dropped during prep.
- **Names and Claude:** the app and the tools give Claude a customer ID, not a name. A name adds privacy and bias risk without making the answers better. If an analyst types a name into a question, Claude will still see it.
- **Age and gender:** kept in a separate table that only a group-totals tool can read, for questions like how much fraud each age group had. Very small groups aren't shown.
- **Access:** analysts sign in through Cognito, and every API request needs a valid sign-in. Accounts are added by hand, because nobody can sign themselves up. A bank would use its own single sign-on and require a second factor. Each AWS service gets its own least-privilege IAM role, and there are no access keys on EC2, in Lambda, or in the repo.
- **Audit and PCI:** S3 data is encrypted at rest with S3's standard encryption, and the web page uses HTTPS. CloudTrail keeps its default 90 days of AWS API history. Production would add KMS keys, a minimum of TLS 1.2, a CloudTrail trail that keeps logs longer, and Bedrock's model invocation logging. The design aims to align with PCI DSS v4.0.1, but it hasn't been assessed.

## 7. Key choices

| I chose | Instead of | Why | What it costs |
|---|---|---|---|
| **A trained model on SageMaker for scoring** | Claude for scoring | It's faster and cheaper per transaction, and the same input gets the same score, which is easier to audit. | It needs labeled data and retraining, and it can miss fraud that doesn't look like its training data. |
| **The model alone making the decision** | Fraud rules running next to the model | This project is an exercise in machine learning, and the results show what the model can do by itself. I tried four simple rules on the validation data, and the model already caught most of what they looked for. | The rules would have raised the fraud caught from 95.0% to 96.7%, but analyst reviews would have gone from 0.15% to 0.71% of transactions. There's also no backup decision if the model is down. |
| **SHAP inside the endpoint** | SHAP in the Lambda function, or SageMaker Clarify | One call returns the score and the reasons from the same model. The Lambda function would need its own copy of the model, and Clarify is another service to set up. | A small custom script to maintain, and SHAP explains the model's score, not whether the charge is really fraud. |
| **MCP tools with preset queries** | RAG | The questions are about rows in a table and need exact counts and matches. RAG is built for searching documents, and there aren't any here. | Every new kind of question needs a tool that covers it. |
| **Preset queries** | Claude writing its own SQL | A wrong query can look right, or scan far more data than it should. | Claude has to say "I can't look that up" more often. |
| **A serverless web app on Lambda** | Streamlit on EC2 | There's no server to patch or leave running, and it's closer to how a production version would be built. | More pieces to connect, and I have to build the page myself. |
| **A serverless SageMaker endpoint** | A real-time endpoint | It costs nothing while idle, which suits a demo. | The first call can be slow. Production would use a real-time endpoint. |
| **XGBoost 3.0.5** | XGBoost 3.5 | I trained both with three random seeds and saw no real gain on the validation set. | I'll need to retest before upgrading later. |
| **Sparkov plus simulated IPs and devices** | Generating all the data myself | It's public, so anyone can check it, and I didn't write the fraud patterns the model is tested on. | It's still simulated, and the IP and device answers only show patterns I planted. |

## 8. What ships when

**December 31:** data prep, the trained model with test results, the web app with sign-in, scoring and chat, Guardrails, and CloudFront.

**First week of January:** a write-up comparing the small model with Claude on the same sample of transactions. That's the only place Claude scores anything, and it's separate from the app.

**Production only, not planned for the demo:** a live transaction feed, a real-time endpoint, and EventBridge alerts.

## 9. Still open

- **How good the answers are.** A set of 30 questions checks the live chat. Guardrails should block 15 of them, and Claude should turn down one more. It only catches clear failures, so someone still has to read the answers.
- **Fairness by age and gender.** The model never sees age or gender, but that doesn't guarantee equal results. On the test set, it missed 12.1% of the fraud on women's cards (126 of 1,040) and 5.7% on men's (48 of 847). Most of the gap seems to come from the types of purchases, because more of the fraud on women's cards was in categories the model misses more often. Missed fraud also ranged from 6.3% to 14.3% across age groups, which could be chance. There was no clear difference in how often good transactions were wrongly flagged.

  The data is synthetic, so this says nothing about real customers. It covers only age and gender, and some groups have few fraud cases. I haven't tried to close the gap. A real deployment would need to look into it before launch and keep checking. The chat still can't answer fairness questions, because its tools can't see these results.
