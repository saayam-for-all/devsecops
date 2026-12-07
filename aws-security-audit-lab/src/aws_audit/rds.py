"""Read-only RDS DB-instance encryption and exposure checks."""

from __future__ import annotations

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from .common import api_error, collect_items, finding


def audit_rds(rds_client: Any) -> list[dict[str, Any]]:
    """Flag unencrypted and publicly accessible RDS DB instances."""
    findings: list[dict[str, Any]] = []
    try:
        databases = collect_items(
            rds_client, "describe_db_instances", "DBInstances"
        )
    except (ClientError, BotoCoreError) as error:
        return [api_error("rds", "DescribeDBInstances", error)]

    for database in databases:
        identifier = database.get("DBInstanceIdentifier", "unknown-database")
        if database.get("StorageEncrypted") is not True:
            findings.append(
                finding(
                    service="rds",
                    resource=identifier,
                    check="RDS_STORAGE_ENCRYPTION",
                    severity="HIGH",
                    status="NON_COMPLIANT",
                    message="RDS storage encryption is not enabled.",
                    recommendation=(
                        "Plan an approved snapshot/restore or migration "
                        "process; encryption cannot simply be toggled on "
                        "for an existing unencrypted instance."
                    ),
                    evidence={
                        "storage_encrypted": database.get("StorageEncrypted")
                    },
                )
            )
        if database.get("PubliclyAccessible") is True:
            findings.append(
                finding(
                    service="rds",
                    resource=identifier,
                    check="RDS_PUBLICLY_ACCESSIBLE",
                    severity="HIGH",
                    status="REVIEW_REQUIRED",
                    message=(
                        "The RDS instance is marked as publicly accessible; "
                        "this alone does not prove it is internet-reachable."
                    ),
                    recommendation=(
                        "Review subnet routing, VPC security-group ingress, "
                        "network ACLs, and business requirements; prefer "
                        "private access."
                    ),
                    evidence={
                        "publicly_accessible": True,
                        "vpc_security_groups": database.get(
                            "VpcSecurityGroups", []
                        ),
                    },
                )
            )
    return findings
