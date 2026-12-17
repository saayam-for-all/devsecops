import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.aws_audit import handler

FUNCTION_ARN = (
    "arn:aws:lambda:us-east-1:123456789012:function:DailySecurityAudit"
)


def make_context(request_id):
    return SimpleNamespace(
        aws_request_id=request_id, invoked_function_arn=FUNCTION_ARN
    )


def sample_report(findings, errors=0):
    return {
        "generated_at": "2026-12-06T12:00:00+00:00",
        "region": "us-east-1",
        "services_audited": ["s3", "iam"],
        "summary": {
            "total_findings": len(findings),
            "high": 1,
            "medium": 1,
            "errors": errors,
        },
        "findings": findings,
    }


SENSITIVE_FINDING = {
    "service": "s3",
    "resource": "sensitive-resource",
    "check": "S3_DEFAULT_ENCRYPTION",
    "severity": "HIGH",
    "status": "NON_COMPLIANT",
    "message": "m",
    "recommendation": "r",
    "evidence": {"algorithms_found": ["None"]},
}


@pytest.fixture
def clients(monkeypatch):
    monkeypatch.setenv("REPORT_BUCKET", "private-audit-reports")
    monkeypatch.setenv(
        "SNS_TOPIC_ARN", "arn:aws:sns:us-east-1:123456789012:audit-alerts"
    )
    monkeypatch.setenv("AUDIT_REGION", "us-east-1")
    monkeypatch.setenv("AUDIT_SERVICES", "s3,iam")
    monkeypatch.delenv("REPORT_PREFIX", raising=False)
    session = Mock()
    s3, sns = Mock(), Mock()
    session.client.side_effect = lambda name, **kwargs: {
        "s3": s3,
        "sns": sns,
    }[name]
    monkeypatch.setattr(handler.boto3, "Session", lambda: session)
    return s3, sns


def written_objects(s3):
    return {
        call.kwargs["Key"]: call.kwargs
        for call in s3.put_object.call_args_list
    }


def test_handler_writes_report_findings_and_run_rows(clients, monkeypatch):
    s3, sns = clients
    finding = dict(SENSITIVE_FINDING)
    monkeypatch.setattr(
        handler, "run_audit", lambda *a, **k: sample_report([finding])
    )

    result = handler.lambda_handler({}, make_context("req-1"))
    body = json.loads(result["body"])

    assert result["statusCode"] == 200
    objects = written_objects(s3)
    assert len(objects) == 3
    for kwargs in objects.values():
        assert kwargs["ServerSideEncryption"] == "AES256"
        assert kwargs["Bucket"] == "private-audit-reports"

    report_key = body["report_key"]
    assert report_key.startswith("reports/") and report_key.endswith(
        "-req-1.json"
    )
    findings_key = body["findings_key"]
    assert findings_key.startswith("findings/dt=")

    lines = objects[findings_key]["Body"].decode("utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["resource"] == "sensitive-resource"
    assert row["account_id"] == "123456789012"
    assert row["run_id"].endswith("-req-1")
    assert json.loads(row["evidence_json"]) == {"algorithms_found": ["None"]}

    run_row = json.loads(objects[body["runs_key"]]["Body"].decode("utf-8"))
    assert run_row["total_findings"] == 1
    assert run_row["report_key"] == report_key

    sns.publish.assert_called_once()
    # SNS gets summary only, not the raw finding/resource details.
    assert "sensitive-resource" not in sns.publish.call_args.kwargs["Message"]


def test_handler_does_not_send_empty_finding_alert(clients, monkeypatch):
    s3, sns = clients
    monkeypatch.setattr(
        handler, "run_audit", lambda *a, **k: sample_report([])
    )
    body = json.loads(
        handler.lambda_handler({}, make_context("empty-run"))["body"]
    )
    # Full report and run row are still written; no empty findings file.
    assert len(written_objects(s3)) == 2
    assert body["findings_key"] is None
    assert body["alert_sent"] is False
    sns.publish.assert_not_called()


def test_handler_alerts_when_only_api_errors_occur(clients, monkeypatch):
    _, sns = clients
    report = sample_report([], errors=1)
    monkeypatch.setattr(handler, "run_audit", lambda *a, **k: report)
    handler.lambda_handler({}, make_context("errors"))
    sns.publish.assert_called_once()


def test_handler_applies_report_prefix(clients, monkeypatch):
    s3, _ = clients
    monkeypatch.setenv("REPORT_PREFIX", "/security-audit/")
    monkeypatch.setattr(
        handler,
        "run_audit",
        lambda *a, **k: sample_report([dict(SENSITIVE_FINDING)]),
    )
    handler.lambda_handler({}, make_context("prefixed"))
    assert all(
        key.startswith("security-audit/") for key in written_objects(s3)
    )


def test_handler_skips_sns_when_no_topic_configured(clients, monkeypatch):
    _, sns = clients
    monkeypatch.setenv("SNS_TOPIC_ARN", "")
    monkeypatch.setattr(
        handler,
        "run_audit",
        lambda *a, **k: sample_report([dict(SENSITIVE_FINDING)]),
    )
    handler.lambda_handler({}, make_context("no-topic"))
    sns.publish.assert_not_called()


def test_handler_passes_age_settings_to_runner(clients, monkeypatch):
    seen = {}

    def fake_run_audit(*args, **kwargs):
        seen.update(kwargs)
        return sample_report([])

    monkeypatch.setenv("UNUSED_AFTER_DAYS", "45")
    monkeypatch.setenv("MAX_KEY_AGE_DAYS", "0")
    monkeypatch.setattr(handler, "run_audit", fake_run_audit)
    handler.lambda_handler({}, make_context("settings"))
    assert seen["unused_after_days"] == 45
    assert seen["max_key_age_days"] is None
    assert seen["services"] == ["s3", "iam"]


def test_handler_scans_configured_regions(clients, monkeypatch):
    seen = {}

    def fake_run_audit(*args, **kwargs):
        seen.update(kwargs)
        return sample_report([])

    monkeypatch.setenv("AUDIT_REGIONS", "us-east-1, us-west-2")
    monkeypatch.setattr(handler, "run_audit", fake_run_audit)
    handler.lambda_handler({}, make_context("regions"))
    assert seen["regions"] == ["us-east-1", "us-west-2"]
    assert seen["region"] == "us-east-1"


def test_handler_defaults_regions_to_home_region(clients, monkeypatch):
    seen = {}
    monkeypatch.delenv("AUDIT_REGIONS", raising=False)
    monkeypatch.setattr(
        handler,
        "run_audit",
        lambda *a, **k: seen.update(k) or sample_report([]),
    )
    handler.lambda_handler({}, make_context("default-region"))
    assert seen["regions"] == ["us-east-1"]


def test_handler_uses_kms_and_expected_owner(clients, monkeypatch):
    s3, _ = clients
    key = "arn:aws:kms:us-east-1:123456789012:key/abc"
    monkeypatch.setenv("REPORT_KMS_KEY_ARN", key)
    monkeypatch.setattr(
        handler, "run_audit", lambda *a, **k: sample_report([])
    )
    handler.lambda_handler({}, make_context("kms"))
    for kwargs in written_objects(s3).values():
        assert kwargs["ServerSideEncryption"] == "aws:kms"
        assert kwargs["SSEKMSKeyId"] == key
        # Refuse to write if the bucket now belongs to another account.
        assert kwargs["ExpectedBucketOwner"] == "123456789012"


def test_handler_requires_report_bucket(clients, monkeypatch):
    monkeypatch.setenv("REPORT_BUCKET", " ")
    with pytest.raises(ValueError, match="REPORT_BUCKET"):
        handler.lambda_handler({}, make_context("no-bucket"))


def test_handler_rejects_non_integer_thresholds(clients, monkeypatch):
    monkeypatch.setenv("UNUSED_AFTER_DAYS", "ninety")
    with pytest.raises(ValueError, match="UNUSED_AFTER_DAYS"):
        handler.lambda_handler({}, make_context("bad-int"))


def test_rows_follow_glue_column_order():
    finding = dict(SENSITIVE_FINDING, region="eu-west-1", finding_id="abc")
    rows = handler.build_finding_rows(
        sample_report([finding]), run_id="r", account_id="1"
    )
    assert tuple(rows[0]) == handler.FINDING_COLUMNS
    assert rows[0]["region"] == "eu-west-1"
    run = handler.build_run_row(
        sample_report([]), run_id="r", account_id="1", report_key="k"
    )
    assert tuple(run) == handler.RUN_COLUMNS
    assert run["low"] == 0 and run["regions_scanned"] == "us-east-1"
