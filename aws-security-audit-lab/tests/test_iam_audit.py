from datetime import datetime, timedelta, timezone

from botocore.stub import Stubber
import boto3

from src.aws_audit.iam import audit_iam


def make_iam():
    return boto3.client(
        "iam",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def test_iam_flags_old_active_unused_key():
    client = make_iam()
    now = datetime(2026, 11, 18, tzinfo=timezone.utc)
    created = now - timedelta(days=180)
    stubber = Stubber(client)
    stubber.add_response(
        "list_users",
        {
            "Users": [
                {
                    "Path": "/",
                    "UserName": "test-user",
                    "UserId": "AIDATESTUSER000000",
                    "Arn": "arn:aws:iam::123456789012:user/test-user",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
    )
    stubber.add_response(
        "list_access_keys",
        {
            "AccessKeyMetadata": [
                {
                    "UserName": "test-user",
                    "AccessKeyId": "AKIAIOSFODNN7EXAMPLE",
                    "Status": "Active",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
        {"UserName": "test-user"},
    )
    stubber.add_response(
        "get_access_key_last_used",
        {
            "UserName": "test-user",
            "AccessKeyLastUsed": {"ServiceName": "N/A", "Region": "N/A"},
        },
        {"AccessKeyId": "AKIAIOSFODNN7EXAMPLE"},
    )
    with stubber:
        findings = audit_iam(client, unused_after_days=90, now=now)
    assert len(findings) == 1
    assert findings[0]["check"] == "IAM_UNUSED_ACCESS_KEY"
    assert findings[0]["status"] == "REVIEW_REQUIRED"
    assert findings[0]["evidence"]["access_key_id_suffix"] == "MPLE"
    assert "access_key_id" not in findings[0]["evidence"]


def test_iam_ignores_recently_created_key_that_has_not_been_used():
    client = make_iam()
    now = datetime(2026, 11, 18, tzinfo=timezone.utc)
    created = now - timedelta(days=5)
    stubber = Stubber(client)
    stubber.add_response(
        "list_users",
        {
            "Users": [
                {
                    "Path": "/",
                    "UserName": "new-user",
                    "UserId": "AIDANEWUSER0000000",
                    "Arn": "arn:aws:iam::123456789012:user/new-user",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
    )
    stubber.add_response(
        "list_access_keys",
        {
            "AccessKeyMetadata": [
                {
                    "UserName": "new-user",
                    "AccessKeyId": "AKIAIOSFODNN7EXAMPLE",
                    "Status": "Active",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
        {"UserName": "new-user"},
    )
    stubber.add_response(
        "get_access_key_last_used",
        {
            "UserName": "new-user",
            "AccessKeyLastUsed": {"ServiceName": "N/A", "Region": "N/A"},
        },
        {"AccessKeyId": "AKIAIOSFODNN7EXAMPLE"},
    )
    with stubber:
        assert audit_iam(client, unused_after_days=90, now=now) == []


def test_iam_ignores_inactive_keys():
    client = make_iam()
    now = datetime(2026, 11, 18, tzinfo=timezone.utc)
    created = now - timedelta(days=180)
    stubber = Stubber(client)
    stubber.add_response(
        "list_users",
        {
            "Users": [
                {
                    "Path": "/",
                    "UserName": "inactive-user",
                    "UserId": "AIDAINACTIVEUSER01",
                    "Arn": "arn:aws:iam::123456789012:user/inactive-user",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
    )
    stubber.add_response(
        "list_access_keys",
        {
            "AccessKeyMetadata": [
                {
                    "UserName": "inactive-user",
                    "AccessKeyId": "AKIAIOSFODNN7EXAMPLE",
                    "Status": "Inactive",
                    "CreateDate": created,
                }
            ],
            "IsTruncated": False,
        },
        {"UserName": "inactive-user"},
    )
    with stubber:
        assert audit_iam(client, now=now) == []
