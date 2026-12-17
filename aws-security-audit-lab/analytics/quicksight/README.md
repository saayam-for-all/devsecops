# QuickSight integration (pending approval)

QuickSight is the one part of issue #32 that cannot be finished in code
alone: it needs an account-level subscription that costs money. Everything
up to that point is ready.

## What is ready

- `setup_quicksight.py` builds the `CreateDataSource` (Athena, using the
  stack's workgroup) and two `CreateDataSet` requests (findings and runs,
  last 90 days, direct query). It prints the requests by default and only
  calls AWS with `--apply`. The request shapes are checked against the
  botocore QuickSight API model in `tests/test_analytics.py`.
- `dashboard-spec.md` lists the seven visuals to build.

## Blockers that need an account owner

| Blocker | Who | What to do |
|---------|-----|------------|
| QuickSight subscription | Account owner / leadership | Sign up for QuickSight in us-east-1. As of December 2026, AWS lists Authors at USD 24/user/month and Readers at USD 3/user/month (check the pricing page before approving). A dashboard for a small team is typically one Author plus a few Readers. |
| QuickSight access to Athena and S3 | QuickSight admin | In QuickSight > Manage QuickSight > Security & permissions, enable Amazon Athena and select the report bucket (for example `saayam-virginia-private`, or the stack's bucket). This grants QuickSight's service role read access. |
| KMS (only if `ReportKmsKeyArn` is set) | Key admin | Allow the QuickSight service role `kms:Decrypt` on that key. |
| Lake Formation (only if enabled in the account) | Data lake admin | Grant `SELECT` on the two tables to the QuickSight principals. |
| IAM for whoever runs the script | IAM admin | `quicksight:CreateDataSource`, `quicksight:CreateDataSet`, `quicksight:PassDataSource`, `sts:GetCallerIdentity`. |

## Cost notes

- Direct query means no SPICE charges, but every dashboard load runs an
  Athena query. Each query scans only the dt partitions it needs, and
  Athena bills USD 5 per TB scanned with a 10 MB minimum per query, so
  a typical dashboard load costs a small fraction of a cent.
- The Athena workgroup caps every query at 1 GB scanned.

## Steps after approval

```powershell
python analytics/quicksight/setup_quicksight.py --profile saayam-audit `
  --region us-east-1 --workgroup <stack>-security-audit `
  --database security_audit_findings_db `
  --principal-arn arn:aws:quicksight:us-east-1:<account>:user/default/<user>
# review the printed requests, then add --apply
```

Then build the dashboard from `dashboard-spec.md` and share it.
