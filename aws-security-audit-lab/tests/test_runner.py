from unittest.mock import Mock

import pytest

import src.aws_audit.runner as runner
from src.aws_audit.runner import run_audit


class FakeSession:
    def __init__(self):
        self.clients = {}

    def client(self, service, region_name=None, config=None):
        self.config = config
        self.clients.setdefault(service, Mock())
        self.clients[service].meta.region_name = region_name
        return self.clients[service]


IAM_FINDING = {
    "service": "iam",
    "severity": "MEDIUM",
    "status": "REVIEW_REQUIRED",
}
ROOT_FINDING = {
    "service": "iam",
    "severity": "CRITICAL",
    "status": "NON_COMPLIANT",
}


def test_runner_reports_selected_services_and_summary(monkeypatch):
    seen = {}

    def fake_audit_iam(client, unused_after_days=90, max_key_age_days=None):
        seen["max_key_age_days"] = max_key_age_days
        return [IAM_FINDING]

    monkeypatch.setattr(
        runner, "audit_s3", lambda client, client_factory=None: []
    )
    monkeypatch.setattr(runner, "audit_iam", fake_audit_iam)
    monkeypatch.setattr(runner, "audit_iam_posture", lambda c: [ROOT_FINDING])

    report = run_audit(
        FakeSession(), region="us-east-1", services=["s3", "iam", "iam"]
    )
    assert report["services_audited"] == ["s3", "iam"]
    assert report["summary"]["total_findings"] == 2
    assert report["summary"]["critical"] == 1
    assert report["summary"]["findings_by_service"] == {"iam": 2}
    assert report["summary"]["findings_by_status"] == {
        "NON_COMPLIANT": 1,
        "REVIEW_REQUIRED": 1,
    }
    assert seen["max_key_age_days"] == 90


def test_runner_runs_ebs_checks_with_ec2(monkeypatch):
    calls = []
    monkeypatch.setattr(
        runner, "audit_ec2", lambda c: calls.append("ec2") or []
    )
    monkeypatch.setattr(
        runner, "audit_ebs", lambda c: calls.append("ebs") or []
    )
    run_audit(FakeSession(), region="us-east-1", services=["ec2"])
    assert calls == ["ec2", "ebs"]


def test_runner_rejects_empty_service_list():
    with pytest.raises(ValueError):
        run_audit(FakeSession(), region="us-east-1", services=[])


def test_runner_rejects_unknown_service():
    with pytest.raises(ValueError, match="unknown"):
        run_audit(FakeSession(), region="us-east-1", services=["unknown"])


def test_regional_services_run_per_region_and_global_once(monkeypatch):
    calls = []

    def fake_lambda(client):
        calls.append(("lambda", client.meta.region_name))
        return [{"service": "lambda", "resource": "fn", "check": "C",
                 "severity": "HIGH", "status": "NON_COMPLIANT"}]

    def fake_iam(client, **kwargs):
        calls.append(("iam", client.meta.region_name))
        return [dict(IAM_FINDING, resource="u", check="K")]

    monkeypatch.setattr(runner, "audit_lambda", fake_lambda)
    monkeypatch.setattr(runner, "audit_iam", fake_iam)
    monkeypatch.setattr(runner, "audit_iam_posture", lambda c: [])

    report = run_audit(
        FakeSession(),
        region="us-east-1",
        services=["iam", "lambda"],
        regions=["us-east-1", "US-WEST-2 ", "us-east-1"],
    )
    assert calls == [
        ("iam", "us-east-1"),
        ("lambda", "us-east-1"),
        ("lambda", "us-west-2"),
    ]
    assert report["regions_scanned"] == ["us-east-1", "us-west-2"]
    regions = [item["region"] for item in report["findings"]]
    assert regions == ["global", "us-east-1", "us-west-2"]
    assert report["summary"]["findings_by_region"] == {
        "global": 1,
        "us-east-1": 1,
        "us-west-2": 1,
    }
    # Same check+resource in two regions must get different IDs.
    ids = [item["finding_id"] for item in report["findings"]]
    assert len(set(ids)) == 3 and all(len(value) == 16 for value in ids)


def test_finding_id_is_stable_across_runs():
    item = {"service": "ec2", "region": "us-east-1", "check": "X",
            "resource": "sg-1", "message": "changes between runs"}
    other = dict(item, message="different text")
    assert runner.finding_id(item) == runner.finding_id(other)


def test_unexpected_auditor_bug_becomes_error_finding(monkeypatch):
    def broken(client):
        raise KeyError("unexpected shape")

    monkeypatch.setattr(runner, "audit_rds", broken)
    monkeypatch.setattr(runner, "audit_lambda", lambda c: [])
    report = run_audit(
        FakeSession(), region="us-east-1", services=["rds", "lambda"]
    )
    assert report["summary"]["errors"] == 1
    error = report["findings"][0]
    assert error["service"] == "rds" and error["status"] == "ERROR"
    assert error["evidence"]["error_code"] == "KeyError"


def test_clients_use_retrying_config(monkeypatch):
    session = FakeSession()
    monkeypatch.setattr(runner, "audit_rds", lambda c: [])
    run_audit(session, region="us-east-1", services=["rds"])
    assert session.config is runner.CLIENT_CONFIG
    assert runner.CLIENT_CONFIG.retries["mode"] == "standard"
