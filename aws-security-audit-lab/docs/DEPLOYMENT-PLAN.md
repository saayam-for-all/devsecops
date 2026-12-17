# Deployment plan for approval (issue #32)

Status: **not deployed. Read-only preflight and audit completed on 2026-12-17. Deployment remains blocked on project-owner approval and administrator-controlled deployment permissions.**
No AWS resource has been created or changed by this implementation. The proposed stack's EventBridge schedule and Glue crawler remain disabled by default. The existing team Glue crawler is separately scheduled and must not be modified by this deployment.

Source: `scripts/aws_preflight.py`, read-only, run on 2026-12-17 01:36 UTC
in us-east-1 with the contributor's `saayam-audit` profile (an IAM user),
plus a read-only re-check of the two audit Lambda functions on
2026-12-10. A request for temporary read-only access to EventBridge, SNS,
Glue, Athena and QuickSight is pending.
The raw output (`reports/aws-preflight.json`) contains the account ID and
bucket contents, so it is shared only through the team's private
channel, not in this repository.

## 1. Preflight results

Source: `scripts/aws_preflight.py`, read-only, run on **2026-12-17 01:36 UTC**
in `us-east-1`. The raw output (`reports/aws-preflight.json`) contains the
AWS account ID, caller ARN, and shared-bucket prefix information; do not
commit that raw output to the repository.

### 1a. Confirmed to exist

| Resource | Details observed |
|----------|------------------|
| Lambda `DailySecurityAudit` | Python 3.11, handler `audit_scan.lambda_handler`, timeout 120 seconds; last modified 2025-08-20 |
| Lambda `S3_Daily_Audit` | Found; its owner and exact relationship to Issue #31 still need confirmation |
| IAM role `LambdaAuditRole` | Attached policy: `SecurityAuditLambdaPolicy` |
| IAM policy `SecurityAuditLambdaPolicy` | Customer-managed policy, exists |
| IAM role `AWSGlueServiceRole-S3BucketScan` | Attached policies: `AWSGlueServiceRole` and crawler-generated S3 policy |
| SNS topic `SecurityAuditAlerts` | Found; one confirmed subscription; `KmsMasterKeyId` was null in the preflight response |
| S3 bucket `saayam-virginia-private` | Found in `us-east-1`; it contains existing audit prefixes and unrelated application data, including sensitive data |
| Glue database `security_audit_scans_db` | Found; contains table `findings` |
| Glue crawler `SecurityAuditScanResultsCrawler` | Found; state `READY`; database `security_audit_scans_db`; schedule `cron(15 17 * * ? *)`, state `SCHEDULED` |
| Athena | Workgroup `primary` found |

### 1b. Named resources reported absent

| Resource | Result |
|----------|--------|
| EventBridge rule `DailySecurityAuditTrigger` | Not found by the targeted lookup in `us-east-1` |
| S3 bucket `saayam-security-audit-results` | Not found |
| CloudFormation stack `saayam-security-audit` | Not found |
| Other audit-related CloudFormation stacks | No matches returned |
| Glue database `security_audit_findings_db` | Not found |
| QuickSight account subscription | Not found |

A targeted `not_found` result applies to the named resource and lookup scope. It does not prove that no differently named schedule, stack, or resource exists.

### 1c. Inventory interpretation

- The existing `DailySecurityAudit` Lambda remains present. The specifically named `DailySecurityAuditTrigger` rule was not found; do not assume the existing Lambda is unscheduled without checking with its owner.
- The existing Glue crawler is **scheduled** independently of this proposed SAM stack. Its schedule must not be disabled, changed, or replaced by this PR.
- The existing SNS topic has one confirmed subscription. The preflight reported no configured KMS key for it. Do not alter or reuse this shared topic without its owner's approval.
- The shared S3 bucket contains unrelated application data. Do not grant the proposed analytics components broad access to it.
- The proposed stack's database name `security_audit_findings_db` was not found in the targeted lookup; the existing `security_audit_scans_db` is a separate database.
- The raw preflight JSON and detailed resource inventory must remain outside the public repository.
## 2. Permission findings

### 2a. Policy simulation

The December 17 preflight's `iam:SimulatePrincipalPolicy` results reported:

- Scan actions: 0 of 18 allowed.
- Deployment actions: 0 of 27 allowed.
- The same zero-allowed results were returned when the script repeated the simulation with MFA context.
- The simulation output classified the tested actions as explicit denies.

### 2b. Direct API results differ from the simulation

The read-only preflight successfully inspected the targeted Lambda, IAM, S3,
SNS, Glue, EventBridge, Athena, and CloudFormation metadata described in
Section 1. The live scanner also completed and produced 109 findings.

However, the live scanner had one API error:
`ec2:GetEbsEncryptionByDefault` returned `UnauthorizedOperation`.

The simulation and the successful direct API calls do not agree. Do not
assume that all scan permissions or deployment permissions are available.
An account administrator should review the effective identity policies,
permissions boundaries, organization controls, and the simulation method.
The EBS encryption lookup requires the specifically approved read-only
permission if that check is to complete without error.

### 2c. Conclusions

- **Read-only inventory:** the targeted December 17 resource lookups completed and returned the results recorded in Section 1.
- **Security scan:** completed with one EC2 permission error. The report is useful as a snapshot, but the EBS encryption check is incomplete.
- **Deployment:** the simulation reported no deployment actions allowed. Do not run `sam deploy` with the contributor profile. Deployment must be performed by an administrator or through an approved, scoped CloudFormation service role.

### 2d. Latest audit snapshot - 2026-12-17

The read-only scan covered S3, IAM, EC2, RDS, and Lambda in the selected
account and region.

| Metric | Result |
|--------|-------:|
| Total findings | 109 |
| Critical | 0 |
| High | 85 |
| Medium | 23 |
| Low | 0 |
| Errors | 1 |
| Non-compliant | 98 |
| Review required | 10 |

Findings by service: IAM 94, EC2 5, Lambda 9, and RDS 1. S3 produced no
findings in this run. The 94 IAM findings are global; the other 15 findings
are from `us-east-1`.

Finding categories:

| Check | Count | Severity / status |
|-------|------:|-------------------|
| IAM console users without MFA | 80 | High / Non-compliant |
| IAM access keys not rotated | 10 | Medium / Non-compliant |
| IAM unused access keys | 4 | Medium / Review required |
| EC2 SSH exposed to the public internet | 3 | High / Non-compliant |
| EC2 database port exposed | 1 | High / Non-compliant |
| Lambda wildcard-principal policy statements | 5 | Medium / Review required |
| Lambda deprecated runtimes | 4 | Medium / Non-compliant |
| RDS publicly accessible flag | 1 | High / Review required |
| EC2 EBS encryption lookup error | 1 | Error |

These are scanner findings, not proof that each resource is exploitable.
In particular, MFA, public-access flags, wildcard principals, and RDS
public accessibility require validation against business requirements and
effective access paths. Findings are recommendations for review, not
automatic remediation. Do not include the raw December 17 report in Git:
it contains internal usernames and resource identifiers.
## 3. Conflicts and risks

| # | Conflict | Why it matters | Mitigation |
|---|----------|----------------|------------|
| C1 | Existing Lambda `DailySecurityAudit` is present, but the specifically named `DailySecurityAuditTrigger` rule was not found. Other schedules or trigger mechanisms have not been ruled out. | A duplicate function or schedule could create duplicate scans, alerts, or reports. | The existing Lambda owner confirms its trigger and cut-over plan. Keep this stack's schedule disabled. |
| C2 | `S3_Daily_Audit` exists; its owner and relationship to Issue #31 still need confirmation. | This scanner also contains S3 checks, so responsibilities and alerts could overlap. | Coordinate with the #31 owner. If S3 remains owned by #31, use `AuditServices=iam,ec2,rds,lambda` only after confirming that scope with the project owners. |
| C3 | `saayam-virginia-private` is a shared bucket holding unrelated, sensitive data. | Mode B writes reports there. Athena, the optional crawler and a future QuickSight connection would then need read access to that bucket. Granting QuickSight access to the whole bucket would expose unrelated data. | **Recommend Mode A** (dedicated private bucket). If Mode B is chosen, the bucket owner approves, and access is limited to the `security-audit/` prefix. |
| C4 | Existing `SecurityAuditAlerts` topic was found with one confirmed subscription; the preflight reported `KmsMasterKeyId` as null. | Reusing or changing a shared notification topic could affect existing subscribers and security settings. | Do not modify or reuse it without owner approval. Mode A uses a separate topic with the encryption configured by this stack. |
| C5 | Existing Glue database `security_audit_scans_db` contains table `findings`; its crawler is `READY` and has an active schedule. The proposed `security_audit_findings_db` name was not found. | Creating or scheduling another crawler against shared data could duplicate processing or alter shared analytics. | Keep this stack's Glue crawler disabled. Use a separate database only after owner approval; do not change the existing database or crawler. |
| C6 | Issue comments recorded a #31/#32 extension with ETA 2026-12-17. | Parallel implementations may overlap. | Confirm the agreed ownership and scope with the contributors and issue coordinators before treating this PR as the complete resolution. |

## 4. Proposed deployment (after approvals)

**Recommended: Mode A, standalone, with schedules off.**

```powershell
sam deploy --stack-name saayam-security-audit `
  --capabilities CAPABILITY_IAM --s3-bucket <approved-artifact-bucket> `
  --role-arn <cloudformation-service-role-arn> `
  --profile <deployer-profile> --region us-east-1 `
  --parameter-overrides ScheduleState=DISABLED EnableGlueCrawler=false
```

- `ScheduleState=DISABLED` is also the template default. The proposed
  Lambda runs only when invoked manually. Enabling its schedule is a
  separate later change requiring approval (section 6).
- `EnableGlueCrawler=false` keeps this stack's crawler disabled. The
  existing team's Glue crawler has its own active schedule and must not
  be modified by this deployment.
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
| @srushtiiiiiiii | Scope split with the #31/#32 extension (C6). |
| Issue coordinators (@anisha2207) | Confirm ownership and that this PR's scope is wanted. |
| AWS account administrator (access requests go through the team's access hub) | Grant 5a. Deploy, or create the CloudFormation service role and grant 5b. |
| Owner of `saayam-virginia-private` | Only if Mode B is chosen (C3). |
| Leadership | Monthly cost (about USD 1.2) and, separately, the QuickSight subscription. |

## 7. Checklist

- [x] Read-only preflight rerun on 2026-12-17; targeted inventory results recorded in section 1.
- [ ] Administrator reviews the policy-simulation discrepancy and the denied `ec2:GetEbsEncryptionByDefault` check.
- [ ] Review and validate the 109 scan findings with the relevant resource owners; no automatic remediation.
- [ ] @praveen3599 confirms the existing Lambda trigger status, deployment mode, and cut-over plan.
- [ ] Owner of `S3_Daily_Audit` confirms its scope and the S3 overlap decision.
- [ ] Confirm scope split with the #31/#32 contributors and issue coordinators.
- [ ] Administrator approves and performs any deployment through a scoped CloudFormation service role.
- [ ] Keep the proposed EventBridge schedule and Glue crawler disabled until separately approved.
- [ ] Verify a manual invocation after an approved deployment.
- [ ] Obtain separate approval before enabling any schedule or QuickSight subscription.
