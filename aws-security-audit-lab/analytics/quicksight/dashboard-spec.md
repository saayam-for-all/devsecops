# Security audit dashboard (QuickSight)

Build this in the QuickSight console from the two datasets that
`setup_quicksight.py` creates. Both datasets use direct query, so the
dashboard always shows the latest Athena data and uses no SPICE capacity.

| # | Visual | Dataset | Field wells | Filter |
|---|--------|---------|-------------|--------|
| 1 | KPI: findings in latest run | runs | Value: max(`total_findings`) sorted by `run_id` | last 7 days |
| 2 | KPI: critical + high in latest run | runs | Value: `critical` + `high` (calculated field) | last 7 days |
| 3 | Line chart: daily trend | runs | X: `dt`; Values: sum `critical`, `high`, `medium` | last 30 days |
| 4 | Stacked bar: findings by service | findings | X: `service`; Color: `severity`; Value: count | latest `dt` |
| 5 | Heat map: service x region | findings | Rows: `service`; Columns: `region`; Value: count | latest `dt` |
| 6 | Table: open critical/high findings | findings | `severity`, `service`, `region`, `check`, `resource`, `message` | latest `dt`, severity in CRITICAL, HIGH |
| 7 | Bar: audit API errors per day | runs | X: `dt`; Value: sum `errors` | last 30 days |

Suggested parameters and controls: a `dt` date range control, and
multi-select controls for `service`, `region` and `severity`.

Sharing: share the dashboard with Reader users only. Readers do not need
access to the report bucket or Athena; QuickSight's service role queries
on their behalf.
