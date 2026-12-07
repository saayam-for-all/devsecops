# Architecture (issue #32)

```mermaid
flowchart LR
  EB["EventBridge rule<br/>cron(0 12 * * ? *)"] --> L["Lambda DailySecurityAudit<br/>python3.12, read-only role"]
  L -->|"List/Describe/Get"| AWS["S3 · IAM · EC2/EBS · RDS · Lambda<br/>(AUDIT_REGIONS)"]
  L -->|"PutObject (prefix only)"| S3[("Report bucket<br/>reports/ findings/dt=/ runs/dt=")]
  L -->|"Publish summary counts"| SNS["SNS topic<br/>(KMS-encrypted when created)"]
  CW["CloudWatch alarm<br/>Lambda Errors >= 1"] --> SNS
  L --> LOGS["CloudWatch Logs<br/>30-day retention"]
  S3 --> GLUE["Glue tables<br/>partition projection"]
  CRAWL["Glue crawler<br/>(optional)"] -.-> GLUE
  GLUE --> ATH["Athena workgroup<br/>1 GB scan cap, 5 saved queries"]
  ATH --> QS["QuickSight<br/>(pending cost approval)"]
  SNS --> EMAIL["Email subscribers"]
```

## Components

| Component | Resource (template logical ID) | Notes |
|-----------|-------------------------------|-------|
| Schedule | `DailyAuditSchedule` | `ScheduleExpression`, `ScheduleState` parameters. Default matches the team's existing `DailySecurityAuditTrigger`. |
| Scanner | `DailySecurityAuditFunction` | Code is `src/aws_audit`. 15-minute timeout, no retries (a failed day is reported by the alarm, not re-run). |
| Scanner role | `AuditLambdaRole` | Read-only actions on `*` (the List/Describe APIs do not support resource scoping), plus three write grants scoped to this stack's prefix, topic, and log group. |
| Storage | `AuditReportBucket` or `ExistingReportBucketName` | Created bucket: SSE-S3, all Block Public Access settings, TLS-only policy, versioning, bucket-owner-enforced, lifecycle expiry. |
| Alerts | `AuditFindingsTopic` or `ExistingAlertTopicArn` | Created topic: customer managed KMS key, topic policy allowing only the scanner role and CloudWatch (same account), TLS-only. |
| Catalog | `FindingsTable`, `RunsTable` | JSON Lines, `dt` partitions via projection: no crawler or `MSCK REPAIR` needed. |
| Crawler | `AuditPartitionCrawler` | Off by default (`EnableGlueCrawler=false`). Catalog-target crawler that only registers partitions; schema changes are logged, never applied. |
| Query | `AuditAthenaWorkGroup` + 5 named queries | Enforced workgroup settings, encrypted results under `<prefix>athena-results/` (30-day expiry). |
| Monitoring | `AuditFunctionErrorAlarm`, `AuditLogGroup` | One JSON log line per run with summary counts only. |

## Data flow and formats

Each run writes three objects (see `samples/` for real examples generated
against moto with a fake account):

| Object | Format | Used by |
|--------|--------|---------|
| `<prefix>reports/<run_id>.json` | full report, `schema_version` 1.3 | people, audits |
| `<prefix>findings/dt=YYYY-MM-DD/<run_id>.json` | JSON Lines, one finding per row | `security_audit_findings` table |
| `<prefix>runs/dt=YYYY-MM-DD/<run_id>.json` | one JSON row | `security_audit_runs` table (zero-finding days still appear) |

`finding_id` is a 16-character hash of service, region, check and
resource. It stays the same across runs, so Athena can tell new, persistent
and resolved findings apart (queries 3 to 5 in
`analytics/athena/queries.sql`).

`run_id` starts with a UTC timestamp, so `max(run_id)` is the latest run.

## Scope

- S3 and IAM are account-wide. S3 bucket checks are sent to each bucket's
  home region.
- EC2/EBS, RDS and Lambda are scanned in every region in `AuditRegions`
  (default: the stack's region). No extra permission is needed for more
  regions.
- Terminated EC2 instances are skipped.

## Relationship to issue #31

`s3securitycompliance.py` (issue #31, closed) is the S3 *remediation*
path: it changes bucket settings when `DRY_RUN=false`. This stack only
*detects* and reports, across five services, and never changes resources.
The S3 checks here report the same Block Public Access and default
encryption settings that #31 enforces, so the Athena data shows whether
the #31 remediation is keeping buckets compliant. The two should not be
merged into one Lambda: a read-only role and a role that can change
bucket settings have very different risk.

## Relationship to the console-built pipeline

Issue #32 lists resources created by hand (`DailySecurityAudit`,
`DailySecurityAuditTrigger`, `SecurityAuditAlerts`,
`SecurityAuditScanResultsCrawler`, `security_audit_scans_db`,
`saayam-virginia-private`). This stack never modifies them. Mode B in
`DEPLOYMENT.md` reuses the bucket, topic and Glue database by name and
adds new, differently named tables, a new function and a new rule.
