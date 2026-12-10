# Deployment guide

Nothing in this guide should be run against the Saayam account until the
issue owner and the account owner have approved the plan from step 2.
Steps 1 and 2 are read-only.

## 0. Tools

```powershell
cd C:\Users\mrcha\devsecops\aws-security-audit-lab
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
sam --version      # AWS SAM CLI 1.100 or later
aws sts get-caller-identity --profile saayam-audit
```

## 1. Local checks (no AWS access)

```powershell
python -m pytest -q
python -m flake8 .
cfn-lint --regions us-east-1 -- infra/template.yaml
sam validate --lint --template-file infra/template.yaml
sam build --template-file infra/template.yaml
python scripts/smoke_test_package.py .aws-sam/build/DailySecurityAuditFunction
```

The last command runs the built Lambda package against moto (fake AWS)
and checks every object it writes.

## 2. Read-only preflight against the account

```powershell
python scripts/aws_preflight.py --profile saayam-audit --region us-east-1
```

It writes `reports/aws-preflight.json` (git-ignored) with:

- which of the console-built #32 resources exist, and their settings
  (schedule, runtime, topic encryption, crawler state, Glue tables);
- anything this stack could clash with (an existing stack, functions or
  stacks with "audit" in the name, the default Glue database name, a
  QuickSight subscription);
- an IAM policy simulation of the scan permissions and the deployment
  permissions for your principal. `iam:SimulatePrincipalPolicy` needs to
  be allowed for this part; if it is not, the result says `error` and the
  rest of the report is still valid.

Optionally run the scanner itself (also read-only):

```powershell
python -m src.main --profile saayam-audit --region us-east-1 `
  --regions us-east-1 --output reports/aws-security-audit.json
```

Share the deployment plan (template in `DEPLOYMENT-PLAN.md`) with the
issue owner on #32 before going further.

## 3. Choose a mode

**Mode A, standalone** (sandbox, or replacing the console pipeline):
creates its own bucket, topic (KMS-encrypted), Glue database, tables and
workgroup.

```powershell
sam deploy --stack-name saayam-security-audit `
  --capabilities CAPABILITY_IAM --resolve-s3 `
  --profile saayam-audit --region us-east-1 `
  --parameter-overrides ScheduleState=DISABLED AlertEmail=you@example.org
```

**Mode B, reuse** the bucket, topic and Glue database from the console
build. Adds new objects under `security-audit/`, new tables, a new
function and rule; the existing resources are not modified, except that an
`AlertEmail` subscription would be added to the existing topic.

```powershell
sam deploy --stack-name saayam-security-audit `
  --capabilities CAPABILITY_IAM --resolve-s3 `
  --profile saayam-audit --region us-east-1 `
  --parameter-overrides `
    ScheduleState=DISABLED `
    ExistingReportBucketName=saayam-virginia-private `
    ReportPrefix=security-audit/ `
    ExistingAlertTopicArn=arn:aws:sns:us-east-1:<account-id>:SecurityAuditAlerts `
    GlueDatabaseName=security_audit_scans_db CreateGlueDatabase=false
```

Mode B checks:

- If the bucket policy requires SSE-KMS, add
  `ReportKmsKeyArn=<key-arn>`; the key policy must also allow the new
  Lambda role.
- If `SecurityAuditAlerts` is KMS-encrypted (the preflight shows
  `KmsMasterKeyId`), the new role needs `kms:GenerateDataKey*` and
  `kms:Decrypt` on that key. Add it to the key policy or use Mode A.
- Lifecycle expiry only applies to a bucket the stack creates.

`ScheduleState` defaults to `DISABLED`; keep it that way for the first
deployment. `--resolve-s3` creates
a SAM-managed artifact bucket (`aws-sam-cli-managed-default-*`); pass
`--s3-bucket <name>` to use an approved one instead.

## 4. Verify

```powershell
aws lambda invoke --function-name saayam-security-audit-DailySecurityAudit `
  --profile saayam-audit --region us-east-1 reports/invoke-output.json
Get-Content reports/invoke-output.json
aws logs tail /aws/lambda/saayam-security-audit-DailySecurityAudit `
  --since 15m --profile saayam-audit --region us-east-1
```

Then in Athena, select the `saayam-security-audit-security-audit`
workgroup and run the saved query `security-audit-latest-run-findings`.
Compare the counts with the local scan from step 2.

## 5. Turn on the schedule (separate approval) and retire duplicates

Only after the issue owner approves the cut-over (see
`DEPLOYMENT-PLAN.md`):

```powershell
sam deploy ... --parameter-overrides ScheduleState=ENABLED ...
```

Agree with the issue owner on disabling the console-built
`DailySecurityAuditTrigger`, otherwise two scans run each day. That is a
change to a shared resource and should be done by its owner.

## 6. QuickSight

See `analytics/quicksight/README.md`. Needs a subscription and cost
approval first.

## Rollback

```powershell
aws cloudformation delete-stack --stack-name saayam-security-audit `
  --profile saayam-audit --region us-east-1
```

The created report bucket and the SNS KMS key have `DeletionPolicy:
Retain`, so audit history is kept; delete them by hand if they are no
longer needed (the key has a 7 to 30 day waiting period). Resources reused
in Mode B are never deleted by the stack.
