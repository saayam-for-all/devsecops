# Automated AWS Security Auditing (issue #32)

A read-only, serverless security audit for the Saayam AWS account. Once a
day a Lambda function checks S3, IAM, EC2/EBS, RDS, and Lambda for common
misconfigurations. It stores the results in S3 in a layout that Glue and
Athena can query directly, and sends a summary-only SNS alert.

```
EventBridge (daily cron) ──▶ Lambda (read-only Boto3 checks)
                                 │
                                 ├──▶ S3  <prefix>reports/…         full JSON report
                                 ├──▶ S3  <prefix>findings/dt=…/    one finding per line
                                 ├──▶ S3  <prefix>runs/dt=…/        one row per run
                                 └──▶ SNS summary counts only (no resource names)

Glue tables (partition projection, no crawler needed) ──▶ Athena ──▶ QuickSight
CloudWatch alarm on Lambda errors ──▶ same SNS topic
```

More detail: [architecture](docs/ARCHITECTURE.md) ·
[deployment guide](docs/DEPLOYMENT.md) ·
[cost and security](docs/COST_AND_SECURITY.md) ·
[Athena queries](analytics/athena/queries.sql) ·
[QuickSight](analytics/quicksight/README.md) ·
[sample output](samples/)

Nothing in the scanner changes AWS resources. The only writes are the
report objects and the SNS message, both scoped by IAM to this stack.

## Checks

| Service | Check ID | Severity | Status |
|---|---|---|---|
| S3 | `S3_PUBLIC_ACCESS_BLOCK` | HIGH | NON_COMPLIANT |
| S3 | `S3_DEFAULT_ENCRYPTION` | HIGH | NON_COMPLIANT |
| S3 | `S3_PUBLIC_BUCKET_POLICY` | CRITICAL | NON_COMPLIANT |
| IAM | `IAM_UNUSED_ACCESS_KEY` (unused ≥ 90 days) | MEDIUM | REVIEW_REQUIRED |
| IAM | `IAM_ACCESS_KEY_NOT_ROTATED` (older than 90 days) | MEDIUM | NON_COMPLIANT |
| IAM | `IAM_CONSOLE_USER_WITHOUT_MFA` | HIGH | NON_COMPLIANT |
| IAM | `IAM_ROOT_MFA_DISABLED` | CRITICAL | NON_COMPLIANT |
| IAM | `IAM_ROOT_ACCESS_KEYS_PRESENT` | CRITICAL | NON_COMPLIANT |
| EC2 | `EC2_IMDSV2_REQUIRED` | MEDIUM | NON_COMPLIANT |
| EC2 | `EC2_PUBLIC_SSH_PORT` / `EC2_PUBLIC_RDP_PORT` | HIGH | NON_COMPLIANT |
| EC2 | `EC2_PUBLIC_DATABASE_PORT` (MySQL, PostgreSQL, SQL Server, Oracle, Redis, MongoDB, OpenSearch) | HIGH | NON_COMPLIANT |
| EC2 | `EC2_SECURITY_GROUP_ALL_TRAFFIC_OPEN` | CRITICAL | NON_COMPLIANT |
| EBS | `EC2_EBS_DEFAULT_ENCRYPTION_DISABLED` | MEDIUM | NON_COMPLIANT |
| EBS | `EC2_EBS_VOLUME_UNENCRYPTED` | HIGH | NON_COMPLIANT |
| RDS | `RDS_STORAGE_ENCRYPTION` | HIGH | NON_COMPLIANT |
| RDS | `RDS_PUBLICLY_ACCESSIBLE` | HIGH | REVIEW_REQUIRED |
| Lambda | `LAMBDA_WILDCARD_PRINCIPAL` | HIGH, or MEDIUM with a condition | NON_COMPLIANT / REVIEW_REQUIRED |
| Lambda | `LAMBDA_DEPRECATED_RUNTIME` | MEDIUM | NON_COMPLIANT |

If an AWS API call fails (for example a missing permission), the run does
not stop: it records an `ERROR` finding with the error code and moves on.
An alert is sent if there are any findings or errors.

S3 and IAM are account-wide. EC2, EBS, RDS, and Lambda are scanned in
each region listed in `AuditRegions` (default: the deployment region).
Every finding carries its `region` and a stable `finding_id`, so the same
issue can be followed from day to day.

## Project layout

```
aws-security-audit-lab/
├── src/aws_audit/      scanner package (this folder is the Lambda code)
│   ├── s3.py  iam.py  ec2.py  rds.py  lambda_audit.py
│   ├── runner.py       runs the selected services, builds the report
│   ├── handler.py      Lambda entry point (S3 objects + SNS)
│   └── common.py       finding format, pagination, safe error handling
├── src/main.py         local command-line runner
├── tests/              unit, contract, and moto end-to-end tests
├── infra/template.yaml SAM template
├── analytics/athena/   DDL and example queries
├── analytics/quicksight/ data source/dataset setup (dry run by default)
├── scripts/aws_preflight.py      read-only account inventory
├── scripts/smoke_test_package.py runs the built Lambda against moto
├── samples/            example output (fake account, generated with moto)
├── docs/               architecture, deployment, cost and security
└── requirements-dev.txt
```

## Run the tests (Windows PowerShell)

The tests use fake AWS responses. They need no credentials and touch no
real account.

```powershell
cd C:\Users\mrcha\devsecops\aws-security-audit-lab
python -m venv .venv                      # once
.\.venv\Scripts\Activate.ps1              # each new terminal
python -m pip install -r requirements-dev.txt
python -m pytest -q                       # all tests
python -m flake8 .                        # style check, same as CI
cfn-lint --regions us-east-1 -- infra/template.yaml
sam validate --lint --template-file infra/template.yaml
sam build --template-file infra/template.yaml
python scripts/smoke_test_package.py .aws-sam/build/DailySecurityAuditFunction
```

What the tests cover, and what they do not:

| Kind | Files | Talks to AWS? |
|------|-------|---------------|
| Unit tests with Botocore Stubber / mocks | `test_*_audit.py`, `test_runner.py`, `test_handler.py`, `test_common.py` | No |
| Contract tests (handler ↔ Glue ↔ DDL ↔ IAM ↔ QuickSight API model, SQL syntax) | `test_schema_contract.py`, `test_analytics.py` | No |
| End-to-end against moto (fake AWS) | `test_end_to_end_moto.py`, `test_preflight.py`, `scripts/smoke_test_package.py` | No |
| Real AWS, read-only | `scripts/aws_preflight.py`, `python -m src.main` | Yes, read-only |
| Real AWS deployment | `sam deploy` | Yes, needs approval |

The `security-audit-tests` GitHub Actions workflow runs the lint, test,
template and package checks on every pull request that touches this
folder.

## Run an audit from your laptop (read-only)

```powershell
python -m src.main --profile saayam-audit --region us-east-1 `
  --regions us-east-1,us-west-2 `
  --services s3,iam,ec2,rds,lambda --output reports/aws-security-audit.json
```

The exit code is `0` on success and `2` if any API call failed. Reports
contain account metadata: `reports/` is git-ignored, so keep them out of
Git and share them only through approved channels.

## Deploy (requires approval from the account owner)

**Status: not deployed.** Deployment is blocked until the administrator
grants permissions and the project owners approve the plan in
[docs/DEPLOYMENT-PLAN.md](docs/DEPLOYMENT-PLAN.md), which recommends
Mode A with schedules disabled. Do not run `sam deploy` against the
Saayam account before then.

Start with the read-only preflight, then follow
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md):

```powershell
python scripts/aws_preflight.py --profile saayam-audit --region us-east-1
```

Issue #32 already has a manually built pipeline: the `DailySecurityAudit`
Lambda, the `DailySecurityAuditTrigger` schedule, the `SecurityAuditAlerts`
topic, the `SecurityAuditScanResultsCrawler` crawler, and
`security_audit_scans_db`. Agree with the issue owner which mode to use
**before** deploying, so the account doesn't end up with two daily scans.

### Mode A: sandbox or standalone stack (creates its own bucket and topic)

```powershell
sam build --template-file infra/template.yaml
sam deploy --stack-name saayam-security-audit `
  --capabilities CAPABILITY_IAM --resolve-s3 `
  --profile saayam-audit --region us-east-1 `
  --parameter-overrides ScheduleState=DISABLED AlertEmail=you@example.org
```

`ScheduleState=DISABLED` (the default) deploys everything without running
it on a schedule. Switch it to `ENABLED` only after a manual run looks
right and the cut-over is approved.
`--resolve-s3` lets SAM create its own artifact bucket. To use an existing
one, pass `--s3-bucket <name>` instead.

### Mode B: reuse the team's existing bucket, topic and Glue database

```powershell
sam deploy --stack-name saayam-security-audit `
  --capabilities CAPABILITY_IAM --resolve-s3 `
  --profile saayam-audit --region us-east-1 `
  --parameter-overrides `
    ExistingReportBucketName=saayam-virginia-private `
    ReportPrefix=security-audit/ `
    ExistingAlertTopicArn=arn:aws:sns:us-east-1:<account-id>:SecurityAuditAlerts `
    GlueDatabaseName=security_audit_scans_db CreateGlueDatabase=false
```

Check these first:

* The Lambda writes with SSE-S3 (`AES256`) by default. If the existing
  bucket's policy requires SSE-KMS, pass `ReportKmsKeyArn=<key-arn>`; the
  key policy must also allow the new Lambda role.
* Lifecycle expiry applies only to a bucket this stack creates.
* Retire or disable the old `DailySecurityAuditTrigger` once this stack is
  confirmed, or set `ScheduleState=DISABLED` here. Otherwise both will run.
* Tables are named `security_audit_findings` and `security_audit_runs`,
  so they don't collide with tables the crawler created.

### Verify a deployment

```powershell
aws lambda invoke --function-name saayam-security-audit-DailySecurityAudit `
  --profile saayam-audit --region us-east-1 reports/invoke-output.json
Get-Content reports/invoke-output.json
```

Then, in the Athena console, choose the `saayam-security-audit-security-audit`
workgroup and run the saved query `security-audit-latest-run-findings`.

### Template parameters

| Parameter | Default | Purpose |
|---|---|---|
| `ScheduleExpression` | `cron(0 12 * * ? *)` | 12:00 UTC daily, same as the existing trigger |
| `ScheduleState` | `DISABLED` | no schedule until approved; `ENABLED` turns on the daily run (and the crawler schedule, if enabled) |
| `AuditServices` | `s3,iam,ec2,rds,lambda` | services to scan |
| `AuditRegions` | empty, which means the stack region | regions for EC2/RDS/Lambda checks |
| `UnusedAfterDays` / `MaxKeyAgeDays` | `90` / `90` | IAM key thresholds (`MaxKeyAgeDays=0` turns the rotation check off) |
| `ExistingReportBucketName` | empty, which creates a bucket | reuse a bucket |
| `ReportPrefix` | `security-audit/` | all objects go under this prefix |
| `ReportRetentionDays` | `365` | expiry for a created bucket |
| `ReportKmsKeyArn` | empty, which means SSE-S3 | SSE-KMS key for report objects |
| `ExistingAlertTopicArn` | empty, which creates a topic | reuse a topic |
| `AlertEmail` | empty | optional email subscription |
| `EncryptAlertTopic` | `true` | KMS key for a created topic (about USD 1/month) |
| `GlueDatabaseName` / `CreateGlueDatabase` | `security_audit_findings_db` / `true` | Glue catalog |
| `GlueTablePrefix` | `security_audit_` | table-name prefix |
| `EnableGlueCrawler` | `false` | optional partition crawler |

## Querying with Athena

The tables use **partition projection**. Athena works out the daily
`dt=YYYY-MM-DD` folders by itself, so no crawler run is needed and new
data appears straight away. `evidence_json` holds the check-specific
details as a JSON string:

```sql
SELECT resource, json_extract_scalar(evidence_json, '$.age_days') AS age
FROM security_audit_findings
WHERE dt = date_format(current_date, '%Y-%m-%d')
  AND "check" = 'IAM_ACCESS_KEY_NOT_ROTATED';
```

`check` is an SQL keyword, so always quote it as `"check"`. The stack
also saves five queries in its workgroup: latest-run findings, a 30-day
trend, persistent findings, new findings, and counts by service and
region. [`analytics/athena/queries.sql`](analytics/athena/queries.sql)
has eight examples, and
[`create_tables.sql`](analytics/athena/create_tables.sql) creates the
tables without CloudFormation. Each query in the workgroup is capped at
1 GB scanned.

A Glue crawler is optional (`EnableGlueCrawler=true`). With partition
projection Athena does not need one; the crawler only registers
partitions for other tools that read them from the catalog.

## QuickSight dashboard (after cost approval)

QuickSight costs money and needs an account-level subscription, so the
template does not create it. `analytics/quicksight/setup_quicksight.py`
creates the Athena data source and two direct-query datasets (it prints
the requests unless you pass `--apply`), and
`analytics/quicksight/dashboard-spec.md` lists the visuals. The
[QuickSight README](analytics/quicksight/README.md) lists the account
permissions and approvals still needed.

## IAM permissions

Read-only permissions used by the scanner:

* S3: `ListAllMyBuckets`, `GetBucketLocation`, `GetBucketPublicAccessBlock`,
  `GetEncryptionConfiguration`, `GetBucketPolicyStatus`
* IAM: `ListUsers`, `ListAccessKeys`, `GetAccessKeyLastUsed`,
  `GetAccountSummary`, `GetLoginProfile`, `ListMFADevices`
* EC2: `DescribeInstances`, `DescribeSecurityGroups`, `DescribeVolumes`,
  `GetEbsEncryptionByDefault`
* RDS: `DescribeDBInstances`
* Lambda: `ListFunctions`, `GetPolicy`

Write permissions held by the Lambda role:

* `s3:PutObject` on `<bucket>/<prefix>*` only
* `sns:Publish` on the alert topic only (plus `kms:GenerateDataKey*` and
  `kms:Decrypt` on the topic key when the stack creates an encrypted topic)
* `kms:Encrypt`/`kms:GenerateDataKey*` on `ReportKmsKeyArn`, only if set
* `logs:CreateLogStream` and `logs:PutLogEvents` on its own log group only

## Interpreting findings

* A finding is a signal to investigate, not proof that something can be
  exploited.
* `RDS_PUBLICLY_ACCESSIBLE` alone doesn't prove internet reachability.
  Check routes, NACLs, and security groups.
* Review IAM key findings with the key owner before deactivating anything.
* `0 findings` means none of these checks fired in the scanned scope. It
  is not a full security certification.
