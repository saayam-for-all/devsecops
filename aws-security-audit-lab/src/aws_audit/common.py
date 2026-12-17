"""Shared, safe helpers for AWS security auditors."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from botocore.exceptions import ClientError, OperationNotPageableError

SEVERITY_ORDER = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "ERROR")


def finding(
    *,
    service: str,
    resource: str,
    check: str,
    severity: str,
    status: str,
    message: str,
    recommendation: str,
    evidence: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a consistent JSON-serializable finding."""
    return {
        "service": service,
        "resource": resource,
        "check": check,
        "severity": severity,
        "status": status,
        "message": message,
        "recommendation": recommendation,
        "evidence": evidence or {},
    }


def error_code(error: Exception) -> str:
    """Return the AWS error code (or exception class name) for an error."""
    if isinstance(error, ClientError):
        return str(
            error.response.get("Error", {}).get(
                "Code", "UnknownAWSClientError"
            )
        )
    return type(error).__name__


def api_error(
    service: str, operation: str, error: Exception
) -> dict[str, Any]:
    """Return a safe error finding without serializing request details."""
    code = error_code(error)
    return finding(
        service=service,
        resource="account-or-region",
        check=f"{service.upper()}_AUDIT_API_CALL",
        severity="ERROR",
        status="ERROR",
        message=f"Could not complete {operation}: AWS/client returned {code}.",
        recommendation=(
            "Check the approved AWS region, resource availability, network "
            "connectivity, and the audit role's read-only permissions."
        ),
        evidence={"operation": operation, "error_code": code},
    )


def iter_api_pages(
    client: Any, operation: str, result_key: str, **kwargs: Any
) -> Iterator[dict[str, Any]]:
    """Yield API pages using a boto3 paginator, with a single-call fallback.

    ``result_key`` is accepted for call-site readability; pages are yielded
    whole so callers decide which key to read.
    """
    try:
        paginator = client.get_paginator(operation)
    except (OperationNotPageableError, ValueError, AttributeError):
        yield getattr(client, operation)(**kwargs)
        return
    yield from paginator.paginate(**kwargs)


def collect_items(
    client: Any, operation: str, result_key: str, **kwargs: Any
) -> list[dict[str, Any]]:
    """Collect an AWS list/describe result across all available pages."""
    items: list[dict[str, Any]] = []
    for page in iter_api_pages(client, operation, result_key, **kwargs):
        items.extend(page.get(result_key, []))
    return items


def is_public_cidr(ip_range: dict[str, Any]) -> bool:
    """Return True only for world-open IPv4 or IPv6 CIDR ranges."""
    return (
        ip_range.get("CidrIp") == "0.0.0.0/0"
        or ip_range.get("CidrIpv6") == "::/0"
    )
