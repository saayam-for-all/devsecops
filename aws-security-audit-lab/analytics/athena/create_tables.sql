-- Athena DDL for the security audit tables (issue #32).
--
-- The SAM stack (infra/template.yaml) already creates these tables in Glue.
-- Use this file only when the tables are managed outside CloudFormation,
-- for example in the team's existing security_audit_scans_db database.
--
-- Replace before running:
--   <database>  Glue database, e.g. security_audit_findings_db
--   <bucket>    report bucket, e.g. saayam-virginia-private
--   <prefix>    REPORT_PREFIX without a leading slash, e.g. security-audit/
--
-- Partition projection means no crawler or MSCK REPAIR is needed: Athena
-- computes the dt= partitions from the date range.

CREATE EXTERNAL TABLE IF NOT EXISTS <database>.security_audit_findings (
  run_id          string,
  generated_at    string,
  account_id      string,
  region          string,
  finding_id      string,
  service         string,
  resource        string,
  `check`         string,
  severity        string,
  status          string,
  message         string,
  recommendation  string,
  evidence_json   string
)
PARTITIONED BY (dt string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://<bucket>/<prefix>findings/'
TBLPROPERTIES (
  'classification' = 'json',
  'projection.enabled' = 'true',
  'projection.dt.type' = 'date',
  'projection.dt.format' = 'yyyy-MM-dd',
  'projection.dt.range' = '2026-01-01,NOW',
  'projection.dt.interval' = '1',
  'projection.dt.interval.unit' = 'DAYS',
  'storage.location.template' = 's3://<bucket>/<prefix>findings/dt=${dt}/'
);

CREATE EXTERNAL TABLE IF NOT EXISTS <database>.security_audit_runs (
  run_id            string,
  generated_at      string,
  account_id        string,
  region            string,
  regions_scanned   string,
  services_audited  string,
  total_findings    int,
  critical          int,
  high              int,
  medium            int,
  low               int,
  errors            int,
  report_key        string
)
PARTITIONED BY (dt string)
ROW FORMAT SERDE 'org.openx.data.jsonserde.JsonSerDe'
STORED AS INPUTFORMAT 'org.apache.hadoop.mapred.TextInputFormat'
OUTPUTFORMAT 'org.apache.hadoop.hive.ql.io.HiveIgnoreKeyTextOutputFormat'
LOCATION 's3://<bucket>/<prefix>runs/'
TBLPROPERTIES (
  'classification' = 'json',
  'projection.enabled' = 'true',
  'projection.dt.type' = 'date',
  'projection.dt.format' = 'yyyy-MM-dd',
  'projection.dt.range' = '2026-01-01,NOW',
  'projection.dt.interval' = '1',
  'projection.dt.interval.unit' = 'DAYS',
  'storage.location.template' = 's3://<bucket>/<prefix>runs/dt=${dt}/'
);
