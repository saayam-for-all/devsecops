from datetime import datetime, timedelta, timezone

import boto3
from botocore.stub import Stubber

from src.aws_audit.iam import audit_iam, audit_iam_posture

NOW = datetime(2026, 12, 6, tzinfo=timezone.utc)


def make_iam():
    return boto3.client(
        "iam",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def user(name):
    return {
        "Path": "/",
        "UserName": name,
        "UserId": "AIDA" + "0" * 16,
        "Arn": f"arn:aws:iam::123456789012:user/{name}",
        "CreateDate": NOW - timedelta(days=400),
    }


def add_users(stubber, *names):
    stubber.add_response(
        "list_users",
        {"Users": [user(name) for name in names], "IsTruncated": False},
    )


def test_old_but_recently_used_key_is_flagged_for_rotation_only():
    client = make_iam()
    created = NOW - timedelta(days=200)
    stubber = Stubber(client)
    add_users(stubber, "builder")
    stubber.add_response(
        "list_access_keys",
        {
            "AccessKeyMetadata": [
                {
                    "UserName": "builder",
                    "AccessKeyId": "AKIAIOSFODNN7EXAMPLE",
                    "Status": "Active",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
        {"UserName": "builder"},
    )
    stubber.add_response(
        "get_access_key_last_used",
        {
            "UserName": "builder",
            "AccessKeyLastUsed": {
                "LastUsedDate": NOW - timedelta(days=1),
                "ServiceName": "s3",
                "Region": "us-east-1",
            },
        },
        {"AccessKeyId": "AKIAIOSFODNN7EXAMPLE"},
    )
    with stubber:
        findings = audit_iam(client, max_key_age_days=90, now=NOW)
    assert [item["check"] for item in findings] == [
        "IAM_ACCESS_KEY_NOT_ROTATED"
    ]
    evidence = findings[0]["evidence"]
    assert evidence["age_days"] == 200
    assert evidence["access_key_id_suffix"] == "MPLE"


def test_rotation_check_rejects_invalid_limit():
    try:
        audit_iam(make_iam(), max_key_age_days=0)
    except ValueError:
        return
    raise AssertionError("max_key_age_days=0 should be rejected")


def test_posture_flags_root_and_console_user_without_mfa():
    client = make_iam()
    stubber = Stubber(client)
    stubber.add_response(
        "get_account_summary",
        {
            "SummaryMap": {
                "AccountMFAEnabled": 0,
                "AccountAccessKeysPresent": 1,
            }
        },
    )
    add_users(stubber, "console-user", "api-only", "safe-user")
    stubber.add_response(
        "get_login_profile",
        {
            "LoginProfile": {
                "UserName": "console-user",
                "CreateDate": NOW,
            }
        },
        {"UserName": "console-user"},
    )
    stubber.add_response(
        "list_mfa_devices",
        {"MFADevices": [], "IsTruncated": False},
        {"UserName": "console-user"},
    )
    stubber.add_client_error(
        "get_login_profile",
        service_error_code="NoSuchEntity",
        http_status_code=404,
        expected_params={"UserName": "api-only"},
    )
    stubber.add_response(
        "get_login_profile",
        {"LoginProfile": {"UserName": "safe-user", "CreateDate": NOW}},
        {"UserName": "safe-user"},
    )
    stubber.add_response(
        "list_mfa_devices",
        {
            "MFADevices": [
                {
                    "UserName": "safe-user",
                    "SerialNumber": "arn:aws:iam::123456789012:mfa/safe",
                    "EnableDate": NOW,
                }
            ],
            "IsTruncated": False,
        },
        {"UserName": "safe-user"},
    )
    with stubber:
        findings = audit_iam_posture(client)
    checks = sorted((item["check"], item["resource"]) for item in findings)
    assert checks == [
        ("IAM_CONSOLE_USER_WITHOUT_MFA", "console-user"),
        ("IAM_ROOT_ACCESS_KEYS_PRESENT", "root-account"),
        ("IAM_ROOT_MFA_DISABLED", "root-account"),
    ]
    stubber.assert_no_pending_responses()


def test_posture_compliant_account_returns_no_findings():
    client = make_iam()
    stubber = Stubber(client)
    stubber.add_response(
        "get_account_summary",
        {
            "SummaryMap": {
                "AccountMFAEnabled": 1,
                "AccountAccessKeysPresent": 0,
            }
        },
    )
    add_users(stubber)
    with stubber:
        assert audit_iam_posture(client) == []


def test_posture_reports_access_denied_as_error_and_continues():
    client = make_iam()
    stubber = Stubber(client)
    stubber.add_client_error(
        "get_account_summary",
        service_error_code="AccessDenied",
        http_status_code=403,
    )
    add_users(stubber)
    with stubber:
        findings = audit_iam_posture(client)
    assert len(findings) == 1
    assert findings[0]["status"] == "ERROR"
    assert findings[0]["evidence"]["error_code"] == "AccessDenied"
