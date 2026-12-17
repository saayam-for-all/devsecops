# Cost and security considerations

## Expected monthly cost (us-east-1, one run per day)

Prices checked against AWS pricing pages in December 2026; verify before
approval.

| Item | Mode A (standalone) | Mode B (reuse) | Notes |
|------|--------------------|----------------|-------|
| Lambda | ~USD 0 | ~USD 0 | ~30 runs x up to a few minutes at 256 MB; normally inside the free tier |
| S3 storage and requests | < USD 0.05 | < USD 0.05 | a few KB per run, 3 PUTs per run |
| SNS | ~USD 0 | ~USD 0 | at most one email per day |
| KMS key for the topic | USD 1.00 | USD 0 | created only in Mode A with `EncryptAlertTopic=true` |
| CloudWatch alarm | USD 0.10 | USD 0.10 | one standard alarm |
| CloudWatch Logs | < USD 0.05 | < USD 0.05 | one summary line per run, 30-day retention |
| Glue Data Catalog | USD 0 | USD 0 | 2 tables, well within the free tier |
| Athena | cents | cents | USD 5 per TB scanned, 10 MB minimum per query; workgroup caps each query at 1 GB |
| Glue crawler (optional) | cents per run | cents per run | off by default; not needed with partition projection |
| QuickSight (not deployed) | USD 24 per Author + USD 3 per Reader | same | needs approval |
| **Total without QuickSight** | **about USD 1.2** | **about USD 0.2** | |

Scanning more regions adds Lambda run time only. All scanner API calls
(List/Describe/Get) are free.

## Security design

- **Read-only scanner.** The role's read policy contains only List,
  Describe and Get actions (a test fails if a write action is added). The
  scanner never remediates; S3 remediation stays in
  `s3securitycompliance.py` (issue #31) with its own role and `DRY_RUN`.
- **Scoped writes.** `s3:PutObject` on `<bucket>/<prefix>*` only,
  `sns:Publish` on one topic, logs on one log group. Uploads send
  `ExpectedBucketOwner`, so they fail if the bucket ever belongs to
  another account.
- **Encryption.** Report objects use SSE-S3 by default or SSE-KMS with
  `ReportKmsKeyArn`. Athena results are encrypted. A created SNS topic is
  encrypted with a rotating customer managed key (CloudWatch alarms cannot
  publish to topics that use the AWS managed `alias/aws/sns` key).
- **No public access.** Created bucket: all four Block Public Access
  settings, bucket-owner-enforced ownership (no ACLs), TLS-only bucket
  policy. Created topic: policy allows only the scanner role and
  same-account CloudWatch, and denies non-TLS publishing.
- **No credentials in code.** The Lambda uses its execution role; local
  runs use a named AWS CLI profile. Nothing reads keys from files or
  arguments.
- **Minimal data in alerts.** SNS messages and log lines carry counts
  only. Resource names and evidence stay in the encrypted bucket. IAM
  evidence keeps only the last four characters of an access key ID.
- **Failure visibility.** API errors become `ERROR` findings (and still
  trigger an alert); an unexpected bug in one auditor does not lose the
  other services' results; a crashed run triggers the CloudWatch alarm.
- **Data retention.** Created bucket: objects expire after
  `ReportRetentionDays` (365), old versions after 30 days, Athena results
  after 30 days.

## Known limits and residual risks

- List/Describe actions require `Resource: "*"`; they reveal
  configuration metadata, which is why reports are kept private.
- `RDS_PUBLICLY_ACCESSIBLE` and wildcard Lambda policies with conditions
  are `REVIEW_REQUIRED`: the flag alone does not prove exposure.
- The deprecated Lambda runtime list is static; update it when AWS
  retires a runtime.
- Checks cover IAM users, not identity-center users or federated roles.
- Report objects contain account metadata; anyone with read access to the
  prefix or the Athena workgroup can see it. Grant access accordingly.
