# Northwind Card Services: FraudLens Requirements

**FraudLens: AI-Assisted Solution on AWS**

> Converted from `fraudlens-business-requirements.docx` (v0.5, 12/29/2026). The Word doc is the source of truth; re-convert if it changes.

*Fictional case study. Northwind, its stakeholders, and its data are invented for this portfolio project.*

|  |  |
|----|----|
| **Prepared by** | Dan Tauber, Solutions Architect |
| **Version / Date / Status** | v0.5 \| 12/29/2026 \| Draft |
| **Discovery** | Five sessions (09/29 to 12/09): sponsor and Fraud Ops interview, fraud analyst workshop, architecture and data workshop, compliance / security / model risk interview, and a findings playback |

## 1. Executive Summary

- **Problem:** A static rules engine flags about 4% of card transactions for manual review, and most turn out to be legitimate. The 12-person Fraud Ops team can't absorb growth from new markets or the 2-3x holiday peak without adding headcount, and flags give analysts no reason to work from.

- **Proposed solution:** Real-time fraud scoring on AWS for every card transaction, with a reason code on every flag and decline. Low-risk transactions are approved automatically, very high-risk ones are declined automatically, and the ones in between go to analysts, on a single-screen case view. The model starts in shadow mode, where it's compared with the existing rules engine, and then takes over the decisions.

- **Expected outcome:** Manual reviews cut from about 4% to 1.5% or less of transactions, false declines 30% below baseline, and a reason code on 100% of decisions, with the same 12-person team handling 3x volume through the holiday peak.

## 2. Customer Context and Stakeholders

Northwind Card Services is a privately held US fintech that issues co-branded credit and debit cards to about 2 million active cardholders, averaging 40 million transactions a month, and runs on AWS. It now plans to expand into new markets, and the 12-person Fraud Ops team must absorb the extra volume and the 2-3x holiday peak while keeping fraud blocked and meeting PCI DSS and regulator expectations that every decline can be explained.

| **Stakeholder** | **Role** | **RACI** | **Primary Concern** |
|----|----|----|----|
| Margaret Okafor | Executive sponsor | A | Reduce losses without hurting approvals |
| Daniel Reyes | Operations lead (Fraud Ops Director, business owner) | R | Analyst workload, queue times, and fraud catch rate |
| Aisha Bello | Security (Information Security) | C | PCI DSS scope, access control, encryption |
| Priya Raman | Engineering lead (customer-side architect) | R | Fits Northwind's AWS standards and existing systems |
| Thomas Whitfield | Compliance / Regulatory Affairs | C | Every decline can be explained to customers and regulators |
| Elena Petrova | Legal / Model Risk Management | C | Model governance and validation before go-live |
| Laura Mendoza | Data owner (Payments team) | R | Access to card transaction data and its quality |
| Marcus Holloway | Integration owner (IT / Core banking) | R | Reliable, secure real-time transaction feed |
| Kevin Tran | End users (Fraud analysts) | C | Faster reviews and a clear reason for every flag |
| Jasmine Carter | Customer Service | I | Fewer false declines and complaints |
| Robert Lindqvist | Finance (budget owner) | C | Run-rate cost stays within the agreed ceiling |
| Sarah Kim | Delivery lead (our team) | R | Scope, schedule, and delivery |
| Dan Tauber | Solutions architect (our team) | R | Architecture meets the requirements |
| Omar Siddiqui | ML engineer (our team) | R | Model training, validation, and documentation |

## 3. Goals and Scope

| **KPI** | **Baseline** | **Target** | **Measured By** |
|----|----|----|----|
| % of transactions sent to manual review | About 4% | 1.5% or less | Monthly case system and rules engine reports |
| Fraud Ops headcount at peak volume | 12 people; holiday peak is 2-3x normal volume | 12 people through 3x volume, including the holiday peak | Headcount and queue backlog during the holiday peak |
| % of confirmed fraud blocked or flagged before loss | TBD (from chargeback history) | At or above baseline | Chargeback data, reviewed monthly (labels lag 30-60 days) |
| False decline rate | TBD | 30% below baseline | Customer Service decline complaints and approval rate reports |
| % of decisions with a reason code | 0% (flags give no reason today) | 100% | Monthly sample of the decision audit log |

| **In Scope** | **Out of Scope** |
|----|----|
| Real-time scoring of every credit and debit card transaction from the core banking feed | Shutting down the existing rules engine (future phase; it stops making fraud decisions once the model takes over) |
| Reason code with every flag and decline | Replacing core banking or the card processor, or changing the authorization network |
| Risk-based routing: auto-approve low risk, send medium risk to review, and automatically decline very high risk (analysts can also decline) | ACH and wire fraud, account takeover, application and identity fraud, AML monitoring |
| Single-screen analyst case view, replacing lookups across 3 screens | Cardholder notifications (SMS, app) |
| Run in shadow mode next to the existing rules engine before the model takes over the decisions | Changes to Customer Service tools or scripts |
| Model training on historical transactions and chargeback labels, allowing for the 30-60 day label lag | Chargeback and dispute handling |
| Load test at 3x normal volume to cover the holiday peak | Replacing the case management system |
| Model drift and performance monitoring; decision audit log | Market-specific rules or regulations for new markets |
| Documentation and test results for Model Risk Management approval | Long-term model ownership after the support period, or hiring data science staff |
| PCI DSS-aligned AWS environment with the smallest possible PCI scope | Changes to Fraud Ops staffing, policies, or SLAs |
| KPI dashboard for the goals above |  |
| Knowledge transfer and a support period after go-live |  |

## 4. Current State vs Future State (BPMN)

### 4.1 As-Is Process

![Figure 1. Current state](bpmn/as-is.svg)

*Figure 1. Current state*

| **ID** | **Pain Point** | **Impact** |
|----|----|----|
| P-01 | Analysts copy data between 3 screens to review each case | Slow, error-prone reviews |
| P-02 | Static rules flag about 4% of transactions, and most are legitimate | Most analyst time goes to legitimate transactions |
| P-03 | Flags give no reason, so every review starts from scratch | Slower reviews; declines are hard to explain to customers and regulators |
| P-04 | Review queue backs up 2-3x during the holiday peak | Team can't absorb peak or new-market growth without adding headcount |

### 4.2 To-Be Process

![Figure 2. Future state](bpmn/to-be.svg)

*Figure 2. Future state*

| **Change** | **As-Is** | **To-Be** | **Resolves** |
|----|----|----|----|
| Single-screen case view | Lookups across 3 screens | Score, reasons, and transaction details on one screen | P-01 |
| Risk-based routing | Rules engine flags about 4% for review | Model scores every transaction; low risk is auto-approved, very high risk is auto-declined, and the rest goes to review | P-02 |
| Reason codes | Flags give no reason | Reason code on every flag and decline, kept in a decision audit log | P-03 |
| Peak capacity | Queue backs up 2-3x at the holiday peak | Fewer manual reviews; solution load-tested at 3x normal volume | P-04 |

## 5. Requirements

### 5.1 Functional (MoSCoW)

| **ID** | **Requirement** | **Priority** | **Acceptance Criteria** |
|----|----|----|----|
| FR-01 | Score every credit and debit card transaction from the core banking real-time feed | Must | Every transaction scored; scoring latency p99 under 50 ms, inside the 100 ms authorization window (see 5.2) |
| FR-02 | Return a reason code with every flag and decline | Must | 100% of decisions carry a reason code (monthly audit-log sample); the reasons come from SHAP |
| FR-03 | Auto-approve low-risk transactions, route medium-risk ones to manual review, and automatically decline very high-risk ones (see FR-10) | Must | 1.5% or less of transactions sent to manual review, without the fraud catch rate dropping below the existing rules engine's baseline |
| FR-04 | Show score, reasons, and transaction details, including customer name and home city, on one analyst screen | Should | Analysts no longer look up data across 3 screens |
| FR-05 | Run in shadow mode next to the existing rules engine before the model takes over the decisions | Must | Exit shadow mode after 30 days with fraud catch rate at or above the existing rules engine and false declines not higher |
| FR-06 | Log every decision in an audit log | Must | Audit log retained 12 months, with the last 3 months immediately available (PCI DSS 10.5.1) |
| FR-07 | Monitor model drift and performance and report KPIs on a dashboard | Should | Dashboard covers all KPIs in section 3 |
| FR-08 | Analysts can ask the AI assistant about any alert | Should | Answers are grounded in the alert's transaction and score history (via Athena SQL queries through MCP tools); no full card numbers (PAN) appear in prompts or responses, enforced with Bedrock Guardrails; responds in under 10 seconds for typical questions; the assistant is given a customer ID instead of the customer's name; every answer shows which queries it used; if the data can't answer a question, the assistant says so and the question is logged |
| FR-09 | Analysts mark each reviewed alert as fraud or legitimate, and the label feeds model retraining | Could | Analyst labels are stored with the alert and available to the next training run |
| FR-10 | Automatic ML-driven declines when the model score is very high | Must | The model declines only above a score cutoff set from validation data; every automatic decline carries a reason code |

### 5.2 Non-Functional (Well-Architected Pillars)

| **Pillar** | **Requirement** | **Target** |
|----|----|----|
| Operational Excellence | Model drift and performance monitoring, decision audit log, and KPI dashboard; managed services with built-in model monitoring | Alert when p99 scoring latency is over 50 ms for 5 minutes, model errors exceed 1% of calls, the daily manual review rate exceeds 2%, or the weekly score distribution shifts more than 10% from the training baseline |
| Security | PCI DSS-aligned AWS environment with the smallest possible PCI scope; access control and encryption | Production: KMS keys for encryption at rest, TLS 1.2+. POV: S3 standard encryption and HTTPS. Both: zero long-lived credentials |
| Reliability | If the ML model is unavailable, the transaction is referred to an analyst with a "model unavailable" reason, and an alert is raised. Retries and timeouts on every model call. | 99.9% availability; fallback to analyst review tested before go-live |
| Performance Efficiency | Handle 3x normal volume to cover the holiday peak; latency SLO for the scoring API | Load-tested at 3x normal volume; scoring latency p99 under 50 ms, inside the 100 ms authorization window. Note: The POV uses SageMaker serverless inference, which can have cold starts; production would use a real-time endpoint. |
| Cost Optimization | Run-rate cost stays within the ceiling agreed with Finance | Production ceiling to be agreed with Finance |
| Sustainability | Right-size models; smallest model that meets KPIs | Managed services |
| Additional: Responsible AI (see AWS Well-Architected Machine Learning Lens) | Every flag and decline can be explained to customers and regulators; age and gender are never used to score a transaction or judge one person | Reason code on 100% of decisions; age range and gender available to analysts only as group totals |

### 5.3 POV Scope vs. Production

The proof of value (POV) builds a working slice of the solution and scores held-back historical transactions instead of the live feed. In the POV, the model can decline a transaction on its own: a very high score is declined, a middle score goes to an analyst, and a low score is approved. Production-only items are designed in section 6 but not built in the POV.

| **POV** | **Production only (design)** |
|----|----|
| Serverless web app on Amazon CloudFront, Amazon Cognito (login), Amazon API Gateway, and AWS Lambda runs scoring and analyst questions; Amazon EC2 (Ubuntu) with an IAM instance role is used only for batch data prep | Serverless REST scoring API connected to the core banking real-time feed |
| XGBoost model on Amazon SageMaker serverless inference, torn down after runs | SageMaker real-time endpoint to meet the p99 latency target |
| Amazon Athena SQL queries over the S3 data lake (AWS Glue Data Catalog) | Amazon EventBridge routing for decline and alert events |
| Amazon Bedrock (Claude Haiku 4.5) analyst assistant using MCP tools, with Bedrock Guardrails | Same assistant design on Claude Opus, scaled for all analysts |

## 6. Solution Architecture

![Figure 3. High-level architecture](architecture-customer.drawio.svg)

*Figure 3. High-level architecture*

| **Layer** | **AWS Service / Tech** | **Notes** |
|----|----|----|
| Compute | **Amazon EC2 (Ubuntu), IAM instance role** | POV: Batch data prep only. Scoring and model calls run on Lambda. No access keys. All services run in us-west-2. |
| Front end / API | **Amazon CloudFront, Amazon Cognito, Amazon API Gateway, AWS Lambda** | POV: Serverless web app where analysts score a transaction and ask questions. CloudFront serves the web page and Cognito handles login. Production: Serverless REST scoring API with JSON schema validation, connected to the core banking feed. |
| AI / ML | **Amazon Bedrock (Claude), Amazon SageMaker (XGBoost; serverless inference in POV, real-time endpoint in production)** | POV: XGBoost model on SageMaker serverless inference, torn down after runs. The model's score alone decides approve, decline, or refer; score cutoffs are set from validation data. SHAP turns each model score into its top reasons. Claude explains the result and answers analyst questions, but doesn't score transactions. The assistant runs on Claude Haiku 4.5. Production: SageMaker real-time endpoint, and Claude Opus for the assistant. |
| Data | **Amazon S3, AWS Glue Data Catalog, Amazon Athena** | POV: S3 data lake for transactions and fraud score history, queried with SQL on demand. Pay per query, no servers. Street address is dropped during data prep. |
| Integration | **MCP server, Amazon EventBridge** | POV: MCP tools run preset Athena SQL queries for the AI assistant. Production: EventBridge routes decline and alert events. |
| Security | **IAM (least privilege), AWS KMS, AWS CloudTrail** | POV and Production: PAN tokenized at ingestion (KMS HMAC); only BIN + last 4 stored. Encryption at rest and in transit. Shared responsibility model. Production only: KMS keys for encryption at rest, and a CloudTrail trail as the long-term audit trail. |
| AI governance | **Guardrails for Amazon Bedrock, model invocation logging (production only)** | POV and Production: Responsible AI: PII filtering, blocked questions about protected traits, grounded answers to limit hallucination, analyst review of referred transactions, explainable verdicts. |

### 6.1 Alternatives Considered

| **Option** | **Pros** | **Cons** | **Decision** |
|----|----|----|----|
| Rules engine only (current state) | Simple, fast, easy to audit | High false positives, misses new fraud patterns | Rejected (baseline) |
| LLM-only scoring | Flexible reasoning, handles new patterns | Too slow and costly for real-time authorization, non-deterministic, harder to audit | Rejected |
| ML model in real time, LLM async for analysts | Fast and cheap in the authorization path; LLM summarizes alerts and answers analyst questions | More components to run and monitor; no rules to fall back on if the model is down | **Selected** |
| Amazon Fraud Detector (managed) | Fully managed, built for fraud | No longer open to new customers; less control over features and models | Rejected |
| Graph-based fraud ring detection (Amazon Neptune) | Catches linked cards, devices, and merchants | Needs relationship data and more build time | Future (production) |

## 7. Risks, Assumptions, and Open Questions

| **Type** | **Item** | **Mitigation / Owner** |
|----|----|----|
| Risk | Fraud labels come from chargebacks and lag 30-60 days | Train with the label lag allowed for; review fraud catch rate monthly / Omar Siddiqui (ML engineer, our team) |
| Risk | Northwind has no data scientist to own the model after go-live (tuning, retraining, drift monitoring) | Managed services with built-in model monitoring; knowledge transfer and a post-go-live support period; Northwind to name a model owner / Daniel Reyes (Fraud Ops Director) |
| Risk | Model Risk Management must validate the model before go-live | Provide documentation and test results (in scope) / Omar Siddiqui (our team), reviewed by Elena Petrova (Model Risk) |
| Assumption | Core banking can provide a real-time transaction feed (confirmed in discovery) | Marcus Holloway (IT / Core banking) |
| Question | What are the baseline fraud catch rate and false decline rate? | Measure from chargeback history and approval reports / Laura Mendoza (Payments data owner), Open |
| Question | What false positive rate is acceptable? | Margaret Okafor (sponsor) / Open |
| Question | What is the production monthly run-rate cost ceiling? | Robert Lindqvist (Finance) / Open |

## 8. Next Steps

| **Action** | **Owner** | **Due** |
|----|----|----|
| Sign off on requirements | Margaret Okafor (sponsor) | 12/22 |
| Well-Architected review before pilot | Dan Tauber | 12/30 |
| Build POV and run evaluation harness | Dan Tauber (SA) / Omar Siddiqui (ML engineer) | After sign-off |

## 9. Glossary

| **Term** | **Definition** |
|----|----|
| Bedrock Guardrails | Guardrails for Amazon Bedrock: configurable filters that block sensitive data, such as full card numbers, and unsafe content in model prompts and responses |
| BIN | Bank Identification Number: the first 6-8 digits of a card number, identifying the issuer |
| BPMN | Business Process Model and Notation: a standard for drawing process diagrams |
| Chargeback | A card transaction disputed by the cardholder and reversed; confirmed fraud chargebacks are the model's fraud labels |
| False decline | A legitimate transaction that is declined as suspected fraud |
| HMAC | Hash-based Message Authentication Code: a keyed hash used here to tokenize card numbers |
| KPI | Key Performance Indicator |
| LLM | Large Language Model |
| MCP | Model Context Protocol: an open standard for giving AI agents access to tools and data |
| MoSCoW | Prioritization method: Must have, Should have, Could have, Won't have (this time) |
| p99 | 99th percentile: the value that 99% of measurements fall at or below, used here for scoring latency |
| PAN | Primary Account Number: the full card number |
| PCI DSS | Payment Card Industry Data Security Standard |
| POV | Proof of Value: a limited build that tests the solution against the KPIs before production |
| RACI | Responsible, Accountable, Consulted, Informed |
| Shadow mode | Running the model on live transactions and logging its scores without changing any decision, so it can be compared with the rules engine |
| SHAP | SHapley Additive exPlanations: a method that shows how much each feature pushed a model's score up or down, used here for the model's reason codes |
| SLO | Service Level Objective: a target for a measured service level, such as latency |
| XGBoost | An open-source gradient-boosted decision tree algorithm, used here for the fraud scoring model |
