"""The preflight inventory must be read-only and survive missing access."""

import json

import boto3
import pytest

from scripts import aws_preflight

moto = pytest.importorskip("moto")

REGION = "us-east-1"


@pytest.fixture
def fake_aws(monkeypatch):
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.setenv("AWS_DEFAULT_REGION", REGION)
    with moto.mock_aws():
        yield boto3.Session(region_name=REGION)


@pytest.mark.parametrize(
    "caller, expected",
    [
        (
            "arn:aws:sts::111122223333:assumed-role/Audit/session",
            "arn:aws:iam::111122223333:role/Audit",
        ),
        (
            "arn:aws:sts::111122223333:assumed-role/"
            "AWSReservedSSO_ReadOnly_abc/me@example.org",
            "arn:aws:iam::111122223333:role/aws-reserved/sso.amazonaws.com/"
            "AWSReservedSSO_ReadOnly_abc",
        ),
        (
            "arn:aws:iam::111122223333:user/alice",
            "arn:aws:iam::111122223333:user/alice",
        ),
    ],
)
def test_principal_for_simulation(caller, expected):
    assert aws_preflight.principal_for_simulation(caller) == expected


def test_inventory_reports_existing_and_missing(fake_aws):
    session = fake_aws
    session.client("s3").create_bucket(Bucket="saayam-virginia-private")
    session.client("s3").put_object(
        Bucket="saayam-virginia-private",
        Key="audit_findings/x.json",
        Body=b"{}",
    )
    session.client("sns").create_topic(Name="SecurityAuditAlerts")
    session.client("glue").create_database(
        DatabaseInput={"Name": "security_audit_scans_db"}
    )
    before = session.client("s3").list_buckets()["Buckets"]

    result = aws_preflight.inventory(session, REGION)
    json.dumps(result, default=str)  # must be serializable

    found = result["existing_issue32_resources"]
    assert found["bucket:saayam-virginia-private"]["status"] == "found"
    assert found["bucket:saayam-virginia-private"]["detail"][
        "top_level_prefixes"
    ] == ["audit_findings/"]
    assert found["bucket:saayam-security-audit-results"]["status"] in {
        "not_found",
        "error",
    }
    assert found["sns_topic"]["status"] == "found"
    assert found["glue_database"]["status"] == "found"
    assert found["lambda_function"]["status"] == "not_found"
    assert result["possible_conflicts"]["stack"]["status"] == "not_found"
    assert set(result["permissions"]) == {
        "simulated_principal",
        "scan",
        "deploy",
        "scan_with_mfa_context",
        "deploy_with_mfa_context",
        "observed_allowed_in_this_run",
    }
    observed = result["permissions"]["observed_allowed_in_this_run"]
    assert "s3:GetBucketLocation" in observed
    assert "lambda:GetFunctionConfiguration" in observed
    # Nothing was created by the inventory itself.
    assert session.client("s3").list_buckets()["Buckets"] == before


def test_inventory_uses_only_read_operations():
    import inspect

    source = inspect.getsource(aws_preflight)
    calls = set(
        name
        for name in __import__("re").findall(r"\.([a-z_]+)\(", source)
        if "_" in name
    )
    writes = {
        name for name in calls
        if name.split("_")[0] in {"put", "create", "delete", "update",
                                  "attach", "detach", "tag", "start"}
    }
    assert writes == set()


class FakeSimulationIam:
    def __init__(self, results):
        self.results = results
        self.calls = []

    def get_paginator(self, name):
        assert name == "simulate_principal_policy"
        return self

    def paginate(self, **kwargs):
        self.calls.append(kwargs)
        return [{"EvaluationResults": self.results}]


def test_simulate_explains_denials():
    iam = FakeSimulationIam(
        [
            {"EvalActionName": "s3:ListAllMyBuckets",
             "EvalDecision": "implicitDeny",
             "MissingContextValues": ["aws:MultiFactorAuthPresent"]},
            {"EvalActionName": "iam:ListUsers",
             "EvalDecision": "explicitDeny"},
            {"EvalActionName": "rds:DescribeDBInstances",
             "EvalDecision": "allowed"},
        ]
    )
    result = aws_preflight.simulate(
        iam, "arn:aws:iam::1:user/u", ["a"], aws_preflight.MFA_CONTEXT
    )
    assert result["allowed"] == 1
    assert result["denied"] == ["iam:ListUsers", "s3:ListAllMyBuckets"]
    assert result["explicit_deny"] == ["iam:ListUsers"]
    assert result["missing_context_keys"] == ["aws:MultiFactorAuthPresent"]
    assert iam.calls[0]["ContextEntries"] == aws_preflight.MFA_CONTEXT


def test_schedules_are_disabled_by_default():
    from cfnlint.decode import decode
    from pathlib import Path

    template, _ = decode(
        str(Path(__file__).resolve().parents[1] / "infra" / "template.yaml")
    )
    assert template["Parameters"]["ScheduleState"]["Default"] == "DISABLED"
    assert template["Parameters"]["EnableGlueCrawler"]["Default"] == "false"
    crawler = template["Resources"]["AuditPartitionCrawler"]["Properties"]
    assert "Fn::If" in crawler["Schedule"]
    assert crawler["Schedule"]["Fn::If"][0] == "ScheduleOn"
