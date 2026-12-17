"""Run selected read-only AWS audits and build a consistent JSON report."""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from botocore.config import Config

from .common import api_error
from .ec2 import audit_ebs, audit_ec2
from .iam import audit_iam, audit_iam_posture
from .lambda_audit import audit_lambda
from .rds import audit_rds
from .s3 import audit_s3

LOGGER = logging.getLogger(__name__)

# Service names accepted by the CLI, handler, and AUDIT_SERVICES setting.
AUDITORS = {
    "s3": audit_s3,
    "iam": audit_iam,
    "ec2": audit_ec2,
    "rds": audit_rds,
    "lambda": audit_lambda,
}
# Account-wide services are scanned once; the rest once per region.
GLOBAL_SERVICES = frozenset({"s3", "iam"})

SCHEMA_VERSION = "1.3"

# IAM in particular throttles bursts of per-user calls; standard-mode
# retries back off and retry throttling errors instead of failing a check.
CLIENT_CONFIG = Config(
    retries={"max_attempts": 10, "mode": "standard"},
    connect_timeout=10,
    read_timeout=60,
)


def finding_id(item: dict[str, Any]) -> str:
    """Return a stable ID so the same issue can be tracked across runs."""
    key = "|".join(
        str(item.get(part, ""))
        for part in ("service", "region", "check", "resource")
    )
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _normalize_list(values: list[str] | None) -> list[str]:
    return list(
        dict.fromkeys(
            value.strip().lower() for value in values or [] if value.strip()
        )
    )


def _run_service(
    session: Any,
    service: str,
    region: str,
    unused_after_days: int,
    max_key_age_days: int | None,
) -> list[dict[str, Any]]:
    # Module-level names are looked up at call time so tests can patch them.
    client = session.client(
        service, region_name=region, config=CLIENT_CONFIG
    )
    if service == "s3":
        return audit_s3(
            client,
            client_factory=lambda bucket_region: session.client(
                "s3", region_name=bucket_region, config=CLIENT_CONFIG
            ),
        )
    if service == "iam":
        return audit_iam(
            client,
            unused_after_days=unused_after_days,
            max_key_age_days=max_key_age_days,
        ) + audit_iam_posture(client)
    if service == "ec2":
        return audit_ec2(client) + audit_ebs(client)
    if service == "rds":
        return audit_rds(client)
    return audit_lambda(client)


def _safe_run_service(
    session: Any,
    service: str,
    region: str,
    unused_after_days: int,
    max_key_age_days: int | None,
) -> list[dict[str, Any]]:
    """Run one auditor; an unexpected bug becomes an ERROR finding.

    AWS API failures are already turned into findings by each auditor.
    This guard keeps one broken check from losing the whole report.
    """
    try:
        return _run_service(
            session, service, region, unused_after_days, max_key_age_days
        )
    except Exception as error:  # noqa: BLE001 - reported, not swallowed
        LOGGER.exception("Auditor %s failed in %s", service, region)
        return [api_error(service, f"{service} audit in {region}", error)]


def run_audit(
    session: Any,
    *,
    region: str,
    services: list[str] | None = None,
    regions: list[str] | None = None,
    unused_after_days: int = 90,
    max_key_age_days: int | None = 90,
) -> dict[str, Any]:
    """Run the selected auditors using a Boto3 Session.

    ``region`` is the home region (used for S3 listing and IAM).
    Regional services (EC2/EBS, RDS, Lambda) run once for each entry in
    ``regions``; when it is empty they run in ``region`` only.
    """
    selected = _normalize_list(
        list(AUDITORS) if services is None else services
    )
    if not selected:
        raise ValueError("Select at least one AWS service to audit")
    unknown = sorted(set(selected) - set(AUDITORS))
    if unknown:
        raise ValueError(f"Unsupported service(s): {', '.join(unknown)}")
    scan_regions = _normalize_list(regions) or [region]

    findings: list[dict[str, Any]] = []
    for service in selected:
        if service in GLOBAL_SERVICES:
            results = _safe_run_service(
                session, service, region, unused_after_days, max_key_age_days
            )
            for item in results:
                # S3 findings carry the bucket's own region already.
                item.setdefault(
                    "region", "global" if service == "iam" else region
                )
            findings.extend(results)
            continue
        for scan_region in scan_regions:
            results = _safe_run_service(
                session,
                service,
                scan_region,
                unused_after_days,
                max_key_age_days,
            )
            for item in results:
                item.setdefault("region", scan_region)
            findings.extend(results)

    for item in findings:
        item["finding_id"] = finding_id(item)

    by_service = Counter(item["service"] for item in findings)
    by_status = Counter(item["status"] for item in findings)
    by_severity = Counter(item["severity"] for item in findings)
    by_region = Counter(item["region"] for item in findings)
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "region": region,
        "regions_scanned": scan_regions,
        "services_audited": selected,
        "summary": {
            "total_findings": len(findings),
            "critical": by_severity.get("CRITICAL", 0),
            "high": by_severity.get("HIGH", 0),
            "medium": by_severity.get("MEDIUM", 0),
            "low": by_severity.get("LOW", 0),
            "errors": by_severity.get("ERROR", 0),
            "findings_by_service": dict(sorted(by_service.items())),
            "findings_by_status": dict(sorted(by_status.items())),
            "findings_by_region": dict(sorted(by_region.items())),
        },
        "findings": findings,
        "limitations": [
            "EC2, EBS, RDS, and Lambda checks cover only the regions listed "
            "in regions_scanned; S3 and IAM are account-wide.",
            "A public-access flag indicates a configuration risk; verify "
            "effective network and policy reachability.",
            "Findings are recommendations for review, not automatic "
            "remediation. S3 remediation stays in s3securitycompliance.py "
            "(issue #31).",
        ],
    }
