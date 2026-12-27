# Claude's lookup tools

The analyst asks a question, Claude picks a tool, and the tool runs a preset, read-only query in Athena. Claude never writes SQL. The code is in [src/fraudlens/lookup](../src/fraudlens/lookup), and the tables are in [infra/athena.yaml](../infra/athena.yaml).

## The tools

| Tool | What it answers | Inputs |
|---|---|---|
| `get_transaction` | What is this transaction? | Transaction ID |
| `get_score` | Why was it flagged? Returns the newest saved decision, score, and reasons. | Transaction ID |
| `find_similar_transactions` | What earlier transactions look like this one, and how many were fraud? Same category and channel, close amount. | Transaction ID, how close the amount has to be |
| `search_transactions` | Which transactions match these filters? | Customer, home city or state, merchant, category, online or not, amount, dates, known outcome |
| `get_customer_history` | How does this customer usually spend? | Customer ID, last day to include |
| `find_customers_sharing` | Who else has used this IP address or device? | IP address or device ID |
| `fraud_totals` | Where is fraud highest? Groups by home city or state, merchant, category, month, hour, or online and in store. | Group, filters, smallest group to show, and whether to sort by fraud count or rate |
| `demographic_totals` | How much fraud was there by age range or gender? | Group, category |
| `find_customer_id` | Which customer ID goes with this name? | Full name, home city |

Every result includes the name of the query that ran.

## What the tools won't return

- **The answer key.** `prepared/answers/` has no Athena table. December labels come back as "not known yet".
- **Names.** The name lookup returns an ID. If two customers share a name, Claude asks for the home city.
- **Age or gender for one person.** Only `demographic_totals` reads that table. It has no customer, city, or date filter, and groups with fewer than 20 customers are dropped in the SQL.
- **Card tokens or card digits.** No question needs them.

`demographic_totals` shows how much fraud each group had. It can't say whether the model is fair to each group, because that needs the model's scores for a large set of transactions, and only the ones an analyst scores are saved.

## Set it up in AWS

This makes a Glue database with four tables and an Athena workgroup. The tables only describe the files in S3, so nothing gets copied. The workgroup stops any query that scans more than 500 MB and saves results under `athena-results/` in the same bucket.

You need AWS credentials that can use CloudFormation, Glue, Athena, and the bucket. Set the bucket name first:

```bash
export S3_BUCKET=<your-bucket>
```

Create everything:

```bash
aws cloudformation deploy --region us-west-2 --stack-name fraudlens-athena --template-file infra/athena.yaml --parameter-overrides BucketName="$S3_BUCKET"
```

Then run every tool once. This makes no changes apart from saving query results, and costs about a cent at most:

```bash
uv run python -m fraudlens.lookup --check
```

It prints the transactions per month, which should run from 52,525 in 2019-01 to 72,635 in 2020-11, and ends with "Every tool worked." December isn't listed there because its outcomes are hidden. Until the scoring Lambda has saved something, `get_score` says there's no saved score.

To delete the tables and the workgroup:

```bash
aws cloudformation delete-stack --region us-west-2 --stack-name fraudlens-athena
```

To delete the saved query results too. The prepared data stays:

```bash
aws s3 rm "s3://$S3_BUCKET/athena-results/" --recursive
```

## Try it without AWS

This runs the same queries on the local Parquet files with DuckDB:

```bash
uv run python -m fraudlens.lookup --check --local data/prepared
```

Without `--check`, the same command starts the MCP server over standard input and output, so any MCP client can connect to it.

The SQL sticks to what Athena and DuckDB both understand, but they aren't the same engine. The `--check` run against Athena is the real test.
