-- Example Athena queries for the security audit tables (issue #32).
-- Run them in the stack's Athena workgroup (<stack>-security-audit) with
-- the Glue database selected. Every query filters on dt, so Athena reads
-- only the needed days (the 1 GB per-query scan cutoff is a safety net).
-- Five of these are also saved as named queries by infra/template.yaml.

-- 1. Findings from the most recent run, most severe first.
SELECT severity, status, service, region, "check", resource, message
FROM security_audit_findings
WHERE dt >= date_format(current_date - interval '7' day, '%Y-%m-%d')
  AND run_id = (
    SELECT max(run_id) FROM security_audit_runs
    WHERE dt >= date_format(current_date - interval '7' day, '%Y-%m-%d'))
ORDER BY CASE severity WHEN 'CRITICAL' THEN 1 WHEN 'HIGH' THEN 2
         WHEN 'MEDIUM' THEN 3 WHEN 'LOW' THEN 4 ELSE 5 END,
         service, resource;

-- 2. Daily trend for the last 30 days (includes zero-finding runs).
SELECT dt, run_id, total_findings, critical, high, medium, errors
FROM security_audit_runs
WHERE dt >= date_format(current_date - interval '30' day, '%Y-%m-%d')
ORDER BY run_id;

-- 3. Persistent findings: seen on 3+ days in the last 14.
SELECT service, "check", resource, severity,
       count(DISTINCT dt) AS days_seen, max(dt) AS last_seen
FROM security_audit_findings
WHERE dt >= date_format(current_date - interval '14' day, '%Y-%m-%d')
  AND status <> 'ERROR'
GROUP BY service, "check", resource, severity
HAVING count(DISTINCT dt) >= 3
ORDER BY days_seen DESC, severity;

-- 4. New today: findings not seen in the previous 7 days.
SELECT DISTINCT t.severity, t.service, t."check", t.region, t.resource
FROM security_audit_findings t
WHERE t.dt = date_format(current_date, '%Y-%m-%d')
  AND t.status <> 'ERROR'
  AND t.finding_id NOT IN (
    SELECT p.finding_id FROM security_audit_findings p
    WHERE p.dt BETWEEN date_format(current_date - interval '7' day, '%Y-%m-%d')
                   AND date_format(current_date - interval '1' day, '%Y-%m-%d')
      AND p.finding_id IS NOT NULL);

-- 5. Resolved: seen yesterday, gone today.
SELECT DISTINCT y.severity, y.service, y."check", y.region, y.resource
FROM security_audit_findings y
WHERE y.dt = date_format(current_date - interval '1' day, '%Y-%m-%d')
  AND y.status <> 'ERROR'
  AND y.finding_id NOT IN (
    SELECT t.finding_id FROM security_audit_findings t
    WHERE t.dt = date_format(current_date, '%Y-%m-%d')
      AND t.finding_id IS NOT NULL);

-- 6. Counts by service, region and severity for the latest day.
SELECT service, region, severity, count(*) AS findings
FROM security_audit_findings
WHERE dt = (SELECT max(dt) FROM security_audit_runs
            WHERE dt >= date_format(current_date - interval '7' day,
                                    '%Y-%m-%d'))
GROUP BY service, region, severity
ORDER BY findings DESC;

-- 7. Public SSH/RDP/database exposure with the open CIDRs from evidence.
SELECT region, resource, "check",
       json_extract_scalar(evidence_json, '$.from_port') AS from_port,
       json_extract_scalar(evidence_json, '$.to_port') AS to_port,
       json_format(json_extract(evidence_json, '$.open_sources'))
         AS open_sources
FROM security_audit_findings
WHERE dt = date_format(current_date, '%Y-%m-%d')
  AND "check" IN ('EC2_PUBLIC_SSH_PORT', 'EC2_PUBLIC_RDP_PORT',
                  'EC2_PUBLIC_DATABASE_PORT',
                  'EC2_SECURITY_GROUP_ALL_TRAFFIC_OPEN');

-- 8. Audit health: runs whose API calls failed (missing permissions etc.).
SELECT dt, run_id, errors, services_audited, regions_scanned
FROM security_audit_runs
WHERE dt >= date_format(current_date - interval '30' day, '%Y-%m-%d')
  AND errors > 0
ORDER BY run_id DESC;
