# Deployment plan for approval (issue #32)

Status: **not deployed**. Post this plan on #32 for the issue owner and
the account owner before any `sam deploy`. Fill in section 1 from
`reports/aws-preflight.json` (produced by `scripts/aws_preflight.py`,
read-only). Do not paste account IDs or resource ARNs into the public
issue; share the preflight file through the team's private channel.

## 1. Existing resources discovered (read-only preflight)

| Resource (from the issue) | Expected | Preflight result |
|---------------------------|----------|------------------|
| Lambda `DailySecurityAudit` | exists (console-built) | _fill in_ |
| EventBridge rule `DailySecurityAuditTrigger` | exists, daily | _schedule / state_ |
| SNS topic `SecurityAuditAlerts` | exists | _KMS? confirmed subscriptions_ |
| S3 `saayam-virginia-private` | exists, holds `audit_findings/` | _prefixes_ |
| S3 `saayam-security-audit-results` | mentioned in issue | _found / not found_ |
| Glue DB `security_audit_scans_db` | exists | _tables_ |
| Glue crawler `SecurityAuditScanResultsCrawler` | exists | _state / schedule_ |
| IAM role `LambdaAuditRole`, policy `SecurityAuditLambdaPolicy` | exist | _fill in_ |
| QuickSight subscription | none expected | _fill in_ |
| Stack `saayam-security-audit` | must not exist | _fill in_ |

## 2. Resources this stack would create

| Resource | Mode A (standalone) | Mode B (reuse) |
|----------|--------------------|----------------|
| Lambda `saayam-security-audit-DailySecurityAudit` + log group (30 days) | create | create |
| IAM role for the Lambda (read-only + scoped writes) | create | create |
| EventBridge rule (deployed DISABLED first) + invoke permission | create | create |
| CloudWatch alarm on Lambda errors | create | create |
| S3 report bucket (private, encrypted, lifecycle) + TLS-only policy | create | reuse `saayam-virginia-private`, prefix `security-audit/` |
| SNS topic + KMS key + topic policy | create | reuse `SecurityAuditAlerts` |
| Glue database | create `security_audit_findings_db` | reuse `security_audit_scans_db` |
| Glue tables `security_audit_findings`, `security_audit_runs` | create | create (new names, no clash with crawler tables) |
| Athena workgroup `saayam-security-audit-security-audit` + 5 saved queries | create | create |
| Glue crawler + role | only if `EnableGlueCrawler=true` | same |
| SAM artifact bucket (`--resolve-s3`) | create once per account/region, unless an approved bucket is given | same |

## 3. Resources modified

None. The stack never changes console-built resources. In Mode B, an
`AlertEmail` parameter would add one subscription to the existing topic;
leave it empty to avoid that. Disabling `DailySecurityAuditTrigger` after
cut-over is a separate change for its owner.

## 4. Expected cost

About USD 1.2/month in Mode A and USD 0.2/month in Mode B, without
QuickSight. QuickSight would add USD 24 per Author and USD 3 per Reader
per month. Breakdown: `docs/COST_AND_SECURITY.md`.

## 5. Permissions needed by the deployer

CloudFormation change sets; `iam:CreateRole`, `iam:PutRolePolicy`,
`iam:PassRole`; Lambda create and add-permission; EventBridge put rule and
targets; S3 bucket create and configure (Mode A) plus `s3:PutObject` to
the artifact bucket; SNS create/subscribe and KMS create key (Mode A);
CloudWatch alarm and Logs; Glue create database/table; Athena create
workgroup and named query. `scripts/aws_preflight.py` simulates this list
for your principal.

## 6. Possible conflicts with other contributors

- **Two daily scans.** The console-built `DailySecurityAudit` (owner:
  praveen3599) already runs daily. Deploy with `ScheduleState=DISABLED`
  and agree a cut-over.
- **Issue #31/#32 extension.** On 2026-12-04 srushtiiiiiiii posted that
  an extension of issues 31 and 32 is due 2026-12-17. Confirm the split
  of work on #32 before deploying, so two stacks are not built for the same
  purpose.
- **`s3securitycompliance.py`.** This PR includes only lint and crash fixes
  to it, in a separate commit that can be dropped if it conflicts with the
  #31 extension.
- **Shared Glue database (Mode B).** New tables use the
  `security_audit_` prefix, so they do not collide with crawler-created
  tables.

## 7. Approval

- [ ] Issue owner agrees on Mode A or Mode B
- [ ] Account owner approves cost and IAM resources
- [ ] Deployer permissions confirmed by preflight
- [ ] Cut-over plan for `DailySecurityAuditTrigger` agreed
