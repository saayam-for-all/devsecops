"""AWS Lambda entry point for scheduled read-only security audits.

Each run writes three objects to the report bucket under ``REPORT_PREFIX``:

* ``reports/<run_id>.json`` - the full human-readable report.
* ``findings/dt=YYYY-MM-DD/<run_id>.json`` - one finding per line
  (JSON Lines), the layout the Glue/Athena tables expect.
* ``runs/dt=YYYY-MM-DD/<run_id>.json`` - a one-line run summary, so
  dashboards also show days with zero findings.

SNS receives summary counts only, never resource names or evidence.

Environment variables (all optional except ``REPORT_BUCKET``):

``AUDIT_REGION``       home region for S3 listing and IAM (default: the
                       Lambda's own region)
``AUDIT_REGIONS``      comma-separated regions for EC2/RDS/Lambda checks
                       (default: ``AUDIT_REGION``)
``AUDIT_SERVICES``     comma-separated subset of s3,iam,ec2,rds,lambda
``UNUSED_AFTER_DAYS``  IAM unused-key threshold (default 90)
``MAX_KEY_AGE_DAYS``   IAM key-rotation threshold, 0 disables (default 90)
``REPORT_PREFIX``      key prefix inside the bucket
``REPORT_KMS_KEY_ARN`` use SSE-KMS with this key instead of SSE-S3
``SNS_TOPIC_ARN``      topic for summary alerts; empty disables alerts
``LOG_LEVEL``          Python log level (default INFO)
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any

import boto3

from .runner import AUDITORS, run_audit

LOGGER = logging.getLogger("aws_audit")
LOGGER.setLevel(os.getenv("LOG_LEVEL", "INFO").upper())

# Column order for the Glue ``findings`` table. Keep in sync with
# infra/template.yaml and analytics/athena/create_tables.sql.
FINDING_COLUMNS = (
    "run_id",
    "generated_at",
    "account_id",
    "region",
    "finding_id",
    "service",
    "resource",
    "check",
    "severity",
    "status",
    "message",
    "recommendation",
    "evidence_json",
)
COUNT_COLUMNS = ("total_findings", "critical", "high", "medium", "low",
                 "errors")
RUN_COLUMNS = (
    "run_id",
    "generated_at",
    "account_id",
    "region",
    "regions_scanned",
    "services_audited",
    *COUNT_COLUMNS,
    "report_key",
)


def _int_env(name: str, default: int) -> int:
    value = os.getenv(name, "").strip()
    if not value:
        return default
    try:
        return int(value)
    except ValueError as error:
        raise ValueError(
            f"{name} must be an integer, got {value!r}"
        ) from error


def _list_env(name: str, default: str) -> list[str]:
    raw = os.getenv(name, "").strip() or default
    return [item.strip().lower() for item in raw.split(",") if item.strip()]


def _normalized_prefix(value: str) -> str:
    value = value.strip().strip("/")
    return f"{value}/" if value else ""


def _account_id(context: Any) -> str | None:
    arn = getattr(context, "invoked_function_arn", "") or ""
    parts = arn.split(":")
    return parts[4] if len(parts) > 4 and parts[4] else None


def build_finding_rows(
    report: dict[str, Any], *, run_id: str, account_id: str | None
) -> list[dict[str, Any]]:
    """Flatten findings into Athena-friendly rows.

    ``evidence`` differs per check, so it is stored as a JSON string to keep
    one stable table schema.
    """
    rows = []
    for item in report.get("findings", []):
        row = {
            "run_id": run_id,
            "generated_at": report.get("generated_at"),
            "account_id": account_id,
            "region": item.get("region") or report.get("region"),
            "finding_id": item.get("finding_id"),
        }
        for column in (
            "service",
            "resource",
            "check",
            "severity",
            "status",
            "message",
            "recommendation",
        ):
            row[column] = item.get(column)
        row["evidence_json"] = json.dumps(
            item.get("evidence", {}), sort_keys=True, default=str
        )
        rows.append({column: row.get(column) for column in FINDING_COLUMNS})
    return rows


def build_run_row(
    report: dict[str, Any],
    *,
    run_id: str,
    account_id: str | None,
    report_key: str,
) -> dict[str, Any]:
    """Return a single flat row describing this audit run."""
    summary = report.get("summary", {})
    row = {
        "run_id": run_id,
        "generated_at": report.get("generated_at"),
        "account_id": account_id,
        "region": report.get("region"),
        "regions_scanned": ",".join(
            report.get("regions_scanned") or [report.get("region") or ""]
        ),
        "services_audited": ",".join(report.get("services_audited", [])),
        "report_key": report_key,
    }
    for column in COUNT_COLUMNS:
        row[column] = summary.get(column, 0)
    return {column: row[column] for column in RUN_COLUMNS}


def _json_lines(rows: list[dict[str, Any]]) -> bytes:
    text = "".join(json.dumps(row, default=str) + "\n" for row in rows)
    return text.encode("utf-8")


def _encryption_args(kms_key_arn: str) -> dict[str, str]:
    if kms_key_arn:
        return {
            "ServerSideEncryption": "aws:kms",
            "SSEKMSKeyId": kms_key_arn,
        }
    return {"ServerSideEncryption": "AES256"}


def lambda_handler(event: dict[str, Any], context: Any) -> dict[str, Any]:
    """Run an audit, store reports in S3, and send an SNS summary."""
    region = (
        os.getenv("AUDIT_REGION") or os.getenv("AWS_REGION") or "us-east-1"
    )
    report_bucket = os.getenv("REPORT_BUCKET", "").strip()
    if not report_bucket:
        raise ValueError("REPORT_BUCKET environment variable is required")
    topic_arn = os.getenv("SNS_TOPIC_ARN", "").strip()
    prefix = _normalized_prefix(os.getenv("REPORT_PREFIX", ""))
    services = _list_env("AUDIT_SERVICES", ",".join(AUDITORS))
    regions = _list_env("AUDIT_REGIONS", region)
    max_key_age_days = _int_env("MAX_KEY_AGE_DAYS", 90) or None
    encryption = _encryption_args(
        os.getenv("REPORT_KMS_KEY_ARN", "").strip()
    )

    session = boto3.Session()
    report = run_audit(
        session,
        region=region,
        services=services,
        regions=regions,
        unused_after_days=_int_env("UNUSED_AFTER_DAYS", 90),
        max_key_age_days=max_key_age_days,
    )

    now = datetime.now(timezone.utc)
    request_id = getattr(context, "aws_request_id", "manual") or "manual"
    run_id = f"{now.strftime('%Y%m%dT%H%M%SZ')}-{request_id}"
    partition = f"dt={now.strftime('%Y-%m-%d')}"
    account_id = _account_id(context)

    report_key = f"{prefix}reports/{run_id}.json"
    findings_key = f"{prefix}findings/{partition}/{run_id}.json"
    runs_key = f"{prefix}runs/{partition}/{run_id}.json"

    objects = [
        (
            report_key,
            json.dumps(report, indent=2, default=str).encode("utf-8"),
        ),
        (
            runs_key,
            _json_lines(
                [
                    build_run_row(
                        report,
                        run_id=run_id,
                        account_id=account_id,
                        report_key=report_key,
                    )
                ]
            ),
        ),
    ]
    rows = build_finding_rows(report, run_id=run_id, account_id=account_id)
    if rows:
        objects.append((findings_key, _json_lines(rows)))

    s3 = session.client("s3", region_name=region)
    owner = {"ExpectedBucketOwner": account_id} if account_id else {}
    for key, body in objects:
        s3.put_object(
            Bucket=report_bucket,
            Key=key,
            Body=body,
            ContentType="application/json",
            **encryption,
            **owner,
        )

    summary = report["summary"]
    alerted = False
    if topic_arn and (
        summary.get("total_findings", 0) > 0 or summary.get("errors")
    ):
        arn_parts = topic_arn.split(":")
        topic_region = arn_parts[3] if len(arn_parts) > 3 else region
        sns = session.client("sns", region_name=topic_region or region)
        sns.publish(
            TopicArn=topic_arn,
            Subject="AWS security audit findings detected",
            Message=json.dumps(
                {
                    "account_id": account_id,
                    "regions_scanned": report.get("regions_scanned"),
                    "report_bucket": report_bucket,
                    "report_key": report_key,
                    "summary": summary,
                },
                indent=2,
            ),
        )
        alerted = True

    # One structured log line per run; no resource names or evidence.
    LOGGER.info(
        json.dumps(
            {
                "event": "security_audit_complete",
                "run_id": run_id,
                "regions_scanned": report.get("regions_scanned"),
                "summary": summary,
                "alert_sent": alerted,
            },
            default=str,
        )
    )

    return {
        "statusCode": 200,
        "body": json.dumps(
            {
                "run_id": run_id,
                "summary": summary,
                "report_bucket": report_bucket,
                "report_key": report_key,
                "findings_key": findings_key if rows else None,
                "runs_key": runs_key,
                "alert_sent": alerted,
            }
        ),
    }
