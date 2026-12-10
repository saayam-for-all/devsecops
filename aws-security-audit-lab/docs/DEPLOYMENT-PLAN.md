# Deployment plan for approval (issue #32)

Status: **not deployed. Blocked on permissions and contributor approvals.**
No AWS resource has been created or changed. Every schedule in the
template is off by default (`ScheduleState=DISABLED`, crawler disabled).

Source: `scripts/aws_preflight.py`, read-only, run on 2026-12-07 01:59 UTC
in us-east-1 with the contributor's `saayam-audit` profile (an IAM user),
plus a read-only re-check of the two audit Lambda functions on
2026-12-10. A request for temporary read-only access to EventBridge, SNS,
Glue, Athena and QuickSight is pending.
The raw output (`reports/aws-preflight.json`) contains the account ID and
bucket contents, so it is shared only through the team's private
channel, not in this repository.

## 1. Preflight results

### 1a. Confirmed to exist

| Resource | Details observed |
|----------|------------------|
| Lambda `DailySecurityAudit` | python3.11, handler `audit_scan.lambda_handler`, timeout 120 s, last modified 2025-08-20 |
| Lambda `S3_Daily_Audit` | python3.14, timeout 60 s (confirmed 2026-12-10). Not mentioned in #32. Its name suggests it is the deployed S3 compliance function from #31; unconfirmed. |
| IAM role `LambdaAuditRole` | attached policy: `SecurityAuditLambdaPolicy` |
| IAM policy `SecurityAuditLambdaPolicy` | customer managed, exists |
| IAM role `AWSGlueServiceRole-S3BucketScan` | attached: `AWSGlueServiceRole` and a crawler-generated S3 policy |
| S3 bucket `saayam-virginia-private` | us-east-1. Holds the existing `audit_findings/` and `athena-audit-query-results/` prefixes, plus many unrelated application prefixes, some of them sensitive. |

### 1b. Confirmed absent

| Resource | Result |
|----------|--------|
| S3 bucket `saayam-security-audit-results` (named in the issue's applied solution; this plan does not use it) | S3 reported that the bucket does not exist. |
| CloudFormation stack `saayam-security-audit` | not found |
| Other CloudFormation stacks with "audit" in the name | none |

### 1c. Could not be verified (access denied)

These lookups were refused. **This is not evidence that the resources
are missing.**

| Resource | Error |
|----------|-------|
| EventBridge rule `DailySecurityAuditTrigger` (schedule, state) | AccessDeniedException |
| SNS topic `SecurityAuditAlerts` (encryption, subscriptions) | AuthorizationError |
| Glue database `security_audit_scans_db` and its tables | AccessDeniedException |
| Glue crawler `SecurityAuditScanResultsCrawler` | AccessDeniedException |
| Glue database `security_audit_findings_db` (this stack's default name) | AccessDeniedException |
| Athena workgroups | AccessDeniedException |
| QuickSight subscription | AccessDeniedException |

So it is still unknown whether the existing audit runs every day, whether
the alert topic is encrypted, and which Glue tables already exist.

## 2. Permission findings

### 2a. Policy simulation

`iam:SimulatePrincipalPolicy` for the contributor's IAM user returned
**0 of 18 scan actions allowed** and **0 of 27 deployment actions
allowed**.

### 2b. The simulation contradicts real calls

In the same run, real calls succeeded for actions the simulation marked
as denied or did not test:

- `lambda:GetFunctionConfiguration` and `lambda:ListFunctions`
- `s3:GetBucketLocation` and `s3:ListBucket`
- `iam:ListAttachedRolePolicies` and `iam:ListPolicies`
- `cloudformation:DescribeStacks` and `cloudformation:ListStacks`

The earlier read-only scan with the same profile also finished with zero
API errors. The scanner calls `iam:ListUsers`, `ec2:DescribeInstances`
and the other scan actions, so those were allowed in practice.

The most likely explanation is that the user's policies carry conditions
the simulation was not given, for example
`aws:MultiFactorAuthPresent`. A condition with no context value
evaluates as not matched, which shows up as an implicit deny. Other
possible causes are permissions granted outside the user's own policies.
The preflight script now records the deny type and missing context keys,
and repeats the simulation with MFA context. Re-run it to confirm the
cause.

### 2c. Conclusions

- **Reading and scanning:** works in practice for the services the
  scanner uses. It does not work for EventBridge, SNS, Glue, Athena and
  QuickSight metadata.
- **Deploying:** no evidence that this user can deploy, and there should
  not need to be. Deployment should be done by an administrator or
  through a scoped deployment role (section 4).

## 3. Conflicts and risks

| # | Conflict | Why it matters | Mitigation |
|---|----------|----------------|------------|
| C1 | `DailySecurityAudit` exists. Whether it is scheduled could not be verified. | A second daily audit would duplicate alerts and S3 data. | Deploy with `ScheduleState=DISABLED`. Only the owner decides whether the old trigger is retired. |
| C2 | `S3_Daily_Audit` exists, probably from #31. | This stack also reports S3 Block Public Access and encryption, so S3 alerts could be duplicated. If `S3_Daily_Audit` remediates (`DRY_RUN=false`), findings here will clear after its fixes, which is expected. | Its owner confirms what it does. If needed, deploy with `AuditServices=iam,ec2,rds,lambda` to leave S3 to #31. |
| C3 | `saayam-virginia-private` is a shared bucket holding unrelated, sensitive data. | Mode B writes reports there. Athena, the optional crawler and a future QuickSight connection would then need read access to that bucket. Granting QuickSight access to the whole bucket would expose unrelated data. | **Recommend Mode A** (dedicated private bucket). If Mode B is chosen, the bucket owner approves, and access is limited to the `security-audit/` prefix. |
| C4 | `SecurityAuditAlerts` settings unknown. | If it is KMS-encrypted, a new Lambda role cannot publish to it without a key-policy change, which is a change to a shared resource. | Mode A creates its own encrypted topic; current subscribers re-subscribe. |
| C5 | Glue database contents unknown. | Table names could not be checked against what is already there. | Mode A creates its own `security_audit_findings_db`. In Mode B, the table prefix `security_audit_` avoids crawler-style names, but someone with Glue read access should check. |
| C6 | Another contributor is working on #31/#32. srushtiiiiiiii posted on 2026-12-04 that an extension of issues 31 and 32 is due 2026-12-17. | Two parallel implementations. | Agree on scope on #32 before any deployment. |
| C7 | `s3securitycompliance.py` (#31) on `main` has 56 flake8 errors, so the repo-wide "Lint --flake8" check fails for every PR, this one included. | A red lint check on this PR that is not caused by this PR. This PR does **not** modify `s3securitycompliance.py`. | Fix it in a separate #31 PR, coordinated with the #31/#32 extension. |

## 4. Proposed deployment (after approvals)

**Recommended: Mode A, standalone, with schedules off.**

```powershell
sam deploy --stack-name saayam-security-audit `
  --capabilities CAPABILITY_IAM --s3-bucket <approved-artifact-bucket> `
  --role-arn <cloudformation-service-role-arn> `
  --profile <deployer-profile> --region us-east-1 `
  --parameter-overrides ScheduleState=DISABLED EnableGlueCrawler=false
```

- `ScheduleState=DISABLED` is also the template default. The Lambda
  runs only when invoked by hand. Turning on the schedule is a separate,
  later change that needs approval (section 6).
- `--role-arn` lets CloudFormation create the IAM role, KMS key and other
  resources with a service role the administrator controls. The deployer
  then needs only CloudFormation access and `iam:PassRole` on that one
  role, not broad IAM rights.
- Resources created: a Lambda function with its role and log group; a
  disabled EventBridge rule; a CloudWatch alarm; a private encrypted S3
  bucket; an SNS topic with its KMS key; a Glue database with 2 tables;
  an Athena workgroup with 5 saved queries.
- Resources modified: **none.** No existing shared resource is touched.
- Expected cost: about USD 1.2/month (USD 1 of it is the KMS key),
  without QuickSight. See `COST_AND_SECURITY.md`.

## 5. Administrator permissions needed

### 5a. For the contributor (read-only)

These let the contributor finish this preflight and operate the audit.
None of them can change anything.

- `events:DescribeRule`, `events:ListTargetsByRule`
- `sns:GetTopicAttributes`, `sns:ListSubscriptionsByTopic`
- `glue:GetDatabase`, `glue:GetDatabases`, `glue:GetTables`,
  `glue:GetCrawler`
- `athena:ListWorkGroups`, `athena:GetWorkGroup`
- `quicksight:DescribeAccountSubscription`
- Confirm the 18 scan actions in `SCAN_ACTIONS`
  (`scripts/aws_preflight.py`). Real calls suggest they are already
  granted.

### 5b. For deployment

Grant these to the administrator who deploys, or to a CloudFormation
service role (preferred), not to the contributor's IAM user.

- **CloudFormation:** `CreateChangeSet` (including on the
  `AWS::Serverless-2016-10-31` transform), `DescribeChangeSet`,
  `ExecuteChangeSet`, `DescribeStacks`, `DescribeStackEvents`,
  `GetTemplateSummary`
- **Deployment artifacts:** `s3:PutObject` and `s3:GetObject` on an
  approved artifact bucket, or `s3:CreateBucket` if `--resolve-s3` is
  allowed
- **IAM:** `CreateRole`, `PutRolePolicy`, `GetRole`, `TagRole`, and
  `PassRole` on the new audit role only (plus `PassRole` on the
  CloudFormation service role for the deployer)
- **Lambda:** `CreateFunction`, `GetFunction`, `AddPermission`,
  `PutFunctionEventInvokeConfig`, `TagResource`
- **EventBridge:** `PutRule`, `PutTargets`, `DescribeRule`
- **S3, for the new bucket:** `CreateBucket`, `PutBucketPolicy`,
  `PutEncryptionConfiguration`, `PutBucketPublicAccessBlock`,
  `PutBucketVersioning`, `PutBucketOwnershipControls`,
  `PutLifecycleConfiguration`
- **SNS and KMS:** `sns:CreateTopic`, `sns:SetTopicAttributes`,
  `sns:GetTopicAttributes`; `kms:CreateKey`, `kms:PutKeyPolicy`,
  `kms:EnableKeyRotation`, `kms:DescribeKey`, `kms:TagResource`
- **Logs and alarms:** `logs:CreateLogGroup`, `logs:PutRetentionPolicy`,
  `cloudwatch:PutMetricAlarm`
- **Glue and Athena:** `glue:CreateDatabase`, `glue:GetDatabase`,
  `glue:CreateTable`, `glue:GetTable`; `athena:CreateWorkGroup`,
  `athena:GetWorkGroup`, `athena:CreateNamedQuery`

### 5c. After deployment

- `lambda:InvokeFunction` on the new function only, for manual test runs
- `athena:StartQueryExecution` and `athena:GetQueryResults` in the new
  workgroup, `glue:GetTable` on the 2 tables, and `s3:GetObject` and
  `s3:PutObject` on the new bucket's `security-audit/` prefix

## 6. Approvals needed

| Who | Decision |
|-----|----------|
| @praveen3599 (built the console pipeline and `DailySecurityAudit`) | Mode A or Mode B. Whether `DailySecurityAudit` and `DailySecurityAuditTrigger` stay. The cut-over date before any schedule is enabled. |
| Owner of `S3_Daily_Audit` (to be identified, likely the #31 implementer) | What the function does, and whether this stack should skip S3 checks (C2). |
| @srushtiiiiiiii | Scope split with the #31/#32 extension due 12/17 (C6, C7). |
| Issue coordinators (@anisha2207) | Confirm ownership and that this PR's scope is wanted. |
| AWS account administrator (access requests go through the team's access hub) | Grant 5a. Deploy, or create the CloudFormation service role and grant 5b. |
| Owner of `saayam-virginia-private` | Only if Mode B is chosen (C3). |
| Leadership | Monthly cost (about USD 1.2) and, separately, the QuickSight subscription. |

## 7. Checklist

- [ ] 5a read permissions granted. Preflight re-run with no AccessDenied
      in section 1c, and the deny cause in 2b confirmed.
- [ ] @praveen3599 agrees on the mode and the cut-over plan
- [ ] `S3_Daily_Audit` owner confirms the S3 overlap decision
- [ ] Scope agreed with the #31/#32 extension
- [ ] Administrator deploys with `ScheduleState=DISABLED`, or grants 5b
      through a CloudFormation service role
- [ ] Manual invocation verified (`DEPLOYMENT.md`, step 4)
- [ ] Separate approval to set `ScheduleState=ENABLED`
