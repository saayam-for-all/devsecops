"""End-to-end run of the Lambda handler against moto's fake AWS.

Exercises real boto3 request/response shapes (paginators, filters, S3
writes, SNS publish) without touching any real AWS account.
"""

import json
from types import SimpleNamespace

import boto3
import pytest

moto = pytest.importorskip("moto")

from src.aws_audit import handler  # noqa: E402

REGION = "us-east-1"
BUCKET = "audit-reports-test"


@pytest.fixture
def fake_aws(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with moto.mock_aws():
        yield


def seed_insecure_resources():
    s3 = boto3.client("s3", region_name=REGION)
    s3.create_bucket(Bucket=BUCKET)
    s3.create_bucket(Bucket="open-data-bucket")

    ec2 = boto3.client("ec2", region_name=REGION)
    group_id = ec2.create_security_group(
        GroupName="wide-open-ssh", Description="test"
    )["GroupId"]
    ec2.authorize_security_group_ingress(
        GroupId=group_id,
        IpPermissions=[
            {
                "IpProtocol": "tcp",
                "FromPort": 22,
                "ToPort": 22,
                "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
            }
        ],
    )
    ec2.create_volume(AvailabilityZone=f"{REGION}a", Size=1)

    iam = boto3.client("iam", region_name=REGION)
    iam.create_user(UserName="console-no-mfa")
    iam.create_login_profile(
        UserName="console-no-mfa", Password="Example-Passw0rd!"
    )

    sns = boto3.client("sns", region_name=REGION)
    return sns.create_topic(Name="audit-alerts")["TopicArn"]


def test_handler_end_to_end_writes_athena_ready_objects(
    fake_aws, monkeypatch
):
    topic_arn = seed_insecure_resources()
    monkeypatch.setenv("REPORT_BUCKET", BUCKET)
    monkeypatch.setenv("REPORT_PREFIX", "security-audit/")
    monkeypatch.setenv("SNS_TOPIC_ARN", topic_arn)
    monkeypatch.setenv("AUDIT_REGION", REGION)
    monkeypatch.setenv("AUDIT_SERVICES", "s3,iam,ec2,rds,lambda")

    context = SimpleNamespace(
        aws_request_id="e2e",
        invoked_function_arn=(
            "arn:aws:lambda:us-east-1:123456789012:function:audit"
        ),
    )
    body = json.loads(handler.lambda_handler({}, context)["body"])

    checks = set()
    s3 = boto3.client("s3", region_name=REGION)
    findings_obj = s3.get_object(Bucket=BUCKET, Key=body["findings_key"])
    for line in findings_obj["Body"].read().decode("utf-8").splitlines():
        row = json.loads(line)
        assert set(row) >= {"run_id", "check", "severity", "evidence_json"}
        checks.add(row["check"])

    assert "EC2_PUBLIC_SSH_PORT" in checks
    assert "EC2_EBS_VOLUME_UNENCRYPTED" in checks
    assert "IAM_CONSOLE_USER_WITHOUT_MFA" in checks
    assert "IAM_ROOT_MFA_DISABLED" in checks

    keys = {
        item["Key"]
        for item in s3.list_objects_v2(Bucket=BUCKET)["Contents"]
    }
    assert body["report_key"] in keys and body["runs_key"] in keys
    assert all(key.startswith("security-audit/") for key in keys)

    run_row = json.loads(
        s3.get_object(Bucket=BUCKET, Key=body["runs_key"])["Body"].read()
    )
    assert run_row["total_findings"] == body["summary"]["total_findings"]
    assert body["alert_sent"] is True


def test_handler_multi_region_scan(fake_aws, monkeypatch):
    s3 = boto3.client("s3", region_name=REGION)
    s3.create_bucket(Bucket=BUCKET)
    west = boto3.client("ec2", region_name="us-west-2")
    group_id = west.create_security_group(
        GroupName="open-postgres", Description="test"
    )["GroupId"]
    west.authorize_security_group_ingress(
        GroupId=group_id,
        IpPermissions=[
            {
                "IpProtocol": "tcp",
                "FromPort": 5432,
                "ToPort": 5432,
                "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
            }
        ],
    )
    monkeypatch.setenv("REPORT_BUCKET", BUCKET)
    monkeypatch.setenv("REPORT_PREFIX", "")
    monkeypatch.setenv("SNS_TOPIC_ARN", "")
    monkeypatch.setenv("AUDIT_REGION", REGION)
    monkeypatch.setenv("AUDIT_REGIONS", "us-east-1,us-west-2")
    monkeypatch.setenv("AUDIT_SERVICES", "ec2")

    context = SimpleNamespace(
        aws_request_id="multi",
        invoked_function_arn=(
            "arn:aws:lambda:us-east-1:123456789012:function:audit"
        ),
    )
    body = json.loads(handler.lambda_handler({}, context)["body"])
    rows = [
        json.loads(line)
        for line in s3.get_object(Bucket=BUCKET, Key=body["findings_key"])[
            "Body"
        ].read().decode("utf-8").splitlines()
    ]
    database_rows = [
        row for row in rows if row["check"] == "EC2_PUBLIC_DATABASE_PORT"
    ]
    assert [row["region"] for row in database_rows] == ["us-west-2"]
    assert {row["region"] for row in rows} == {"us-east-1", "us-west-2"}
    assert body["alert_sent"] is False
