"""Read-only IAM checks: access keys, console MFA, and root account."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from .common import api_error, collect_items, error_code, finding

KEY_OWNER_ADVICE = (
    "Ask the key owner whether the key is still needed; deactivate or "
    "rotate it only through the approved change process."
)


def _utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _key_suffix(access_key_id: str) -> str | None:
    """Keep only the final four characters of an access-key ID."""
    return access_key_id[-4:] if access_key_id else None


def audit_iam(
    iam_client: Any,
    *,
    unused_after_days: int = 90,
    max_key_age_days: int | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    """Flag active IAM-user access keys that are unused or not rotated.

    A never-used key is flagged only if it is at least ``unused_after_days``
    old. When ``max_key_age_days`` is set, active keys older than that are
    also flagged for rotation. The root user's keys are covered by
    :func:`audit_iam_posture`.
    """
    if unused_after_days < 1:
        raise ValueError("unused_after_days must be at least 1")
    if max_key_age_days is not None and max_key_age_days < 1:
        raise ValueError("max_key_age_days must be at least 1")
    now_utc = _utc(now) or datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(days=unused_after_days)
    findings: list[dict[str, Any]] = []

    try:
        users = collect_items(iam_client, "list_users", "Users")
    except (ClientError, BotoCoreError) as error:
        return [api_error("iam", "ListUsers", error)]

    for user in users:
        username = user.get("UserName", "unknown-user")
        try:
            keys = collect_items(
                iam_client,
                "list_access_keys",
                "AccessKeyMetadata",
                UserName=username,
            )
        except (ClientError, BotoCoreError) as error:
            findings.append(
                api_error("iam", f"ListAccessKeys for {username}", error)
            )
            continue

        for key in keys:
            if key.get("Status") != "Active":
                continue
            findings.extend(
                _check_key(
                    iam_client,
                    username,
                    key,
                    now_utc=now_utc,
                    cutoff=cutoff,
                    unused_after_days=unused_after_days,
                    max_key_age_days=max_key_age_days,
                )
            )
    return findings


def _check_key(
    iam_client: Any,
    username: str,
    key: dict[str, Any],
    *,
    now_utc: datetime,
    cutoff: datetime,
    unused_after_days: int,
    max_key_age_days: int | None,
) -> list[dict[str, Any]]:
    access_key_id = key.get("AccessKeyId", "")
    created = _utc(key.get("CreateDate"))
    results: list[dict[str, Any]] = []

    try:
        response = iam_client.get_access_key_last_used(
            AccessKeyId=access_key_id
        )
        last_used = _utc(
            response.get("AccessKeyLastUsed", {}).get("LastUsedDate")
        )
    except (ClientError, BotoCoreError) as error:
        return [
            api_error("iam", f"GetAccessKeyLastUsed for {username}", error)
        ]

    reason = None
    if last_used is None:
        if created is None or created <= cutoff:
            reason = (
                "Active access key has not been used in at least "
                f"{unused_after_days} days (or has never been used)."
            )
    elif last_used < cutoff:
        reason = (
            "Active access key has not been used in the last "
            f"{unused_after_days} days."
        )

    if reason:
        results.append(
            finding(
                service="iam",
                resource=username,
                check="IAM_UNUSED_ACCESS_KEY",
                severity="MEDIUM",
                status="REVIEW_REQUIRED",
                message=reason,
                recommendation=KEY_OWNER_ADVICE,
                evidence={
                    "access_key_id_suffix": _key_suffix(access_key_id),
                    "last_used": last_used.isoformat() if last_used else None,
                    "created": created.isoformat() if created else None,
                    "unused_after_days": unused_after_days,
                },
            )
        )

    if max_key_age_days is not None and created is not None:
        age_days = (now_utc - created).days
        if age_days >= max_key_age_days:
            results.append(
                finding(
                    service="iam",
                    resource=username,
                    check="IAM_ACCESS_KEY_NOT_ROTATED",
                    severity="MEDIUM",
                    status="NON_COMPLIANT",
                    message=(
                        f"Active access key is {age_days} days old "
                        f"(rotation limit: {max_key_age_days} days)."
                    ),
                    recommendation=(
                        "Rotate the key with its owner, or replace it with "
                        "role-based or federated access."
                    ),
                    evidence={
                        "access_key_id_suffix": _key_suffix(access_key_id),
                        "created": created.isoformat(),
                        "age_days": age_days,
                        "max_key_age_days": max_key_age_days,
                    },
                )
            )
    return results


def audit_iam_posture(iam_client: Any) -> list[dict[str, Any]]:
    """Check root-user MFA/access keys and console users without MFA."""
    findings: list[dict[str, Any]] = []

    try:
        summary = iam_client.get_account_summary().get("SummaryMap", {})
    except (ClientError, BotoCoreError) as error:
        findings.append(api_error("iam", "GetAccountSummary", error))
    else:
        if summary.get("AccountMFAEnabled") != 1:
            findings.append(
                finding(
                    service="iam",
                    resource="root-account",
                    check="IAM_ROOT_MFA_DISABLED",
                    severity="CRITICAL",
                    status="NON_COMPLIANT",
                    message="MFA is not enabled for the AWS root user.",
                    recommendation=(
                        "Have the account owner enable MFA (preferably "
                        "hardware) on the root user."
                    ),
                    evidence={
                        "account_mfa_enabled": summary.get("AccountMFAEnabled")
                    },
                )
            )
        if summary.get("AccountAccessKeysPresent", 0) > 0:
            findings.append(
                finding(
                    service="iam",
                    resource="root-account",
                    check="IAM_ROOT_ACCESS_KEYS_PRESENT",
                    severity="CRITICAL",
                    status="NON_COMPLIANT",
                    message="The AWS root user has access keys.",
                    recommendation=(
                        "Have the account owner delete root access keys and "
                        "use IAM roles instead."
                    ),
                    evidence={
                        "root_access_keys_present": summary.get(
                            "AccountAccessKeysPresent"
                        )
                    },
                )
            )

    try:
        users = collect_items(iam_client, "list_users", "Users")
    except (ClientError, BotoCoreError) as error:
        findings.append(api_error("iam", "ListUsers", error))
        return findings

    for user in users:
        username = user.get("UserName", "unknown-user")
        try:
            iam_client.get_login_profile(UserName=username)
        except ClientError as error:
            if error_code(error) == "NoSuchEntity":
                continue  # No console password, so console MFA is moot.
            findings.append(
                api_error("iam", f"GetLoginProfile for {username}", error)
            )
            continue
        except BotoCoreError as error:
            findings.append(
                api_error("iam", f"GetLoginProfile for {username}", error)
            )
            continue

        try:
            devices = collect_items(
                iam_client, "list_mfa_devices", "MFADevices", UserName=username
            )
        except (ClientError, BotoCoreError) as error:
            findings.append(
                api_error("iam", f"ListMFADevices for {username}", error)
            )
            continue

        if not devices:
            findings.append(
                finding(
                    service="iam",
                    resource=username,
                    check="IAM_CONSOLE_USER_WITHOUT_MFA",
                    severity="HIGH",
                    status="NON_COMPLIANT",
                    message=(
                        "IAM user has a console password but no MFA device."
                    ),
                    recommendation=(
                        "Require the user to register an MFA device, or "
                        "remove console access if it is not needed."
                    ),
                    evidence={"console_access": True, "mfa_devices": 0},
                )
            )
    return findings
