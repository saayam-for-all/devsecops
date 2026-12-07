"""Validate Athena SQL syntax and QuickSight request shapes offline."""

import re
from pathlib import Path

import botocore.session
import pytest
from botocore.validate import ParamValidator

from analytics.quicksight.setup_quicksight import (
    FINDINGS_COLUMNS,
    RUNS_COLUMNS,
    build_requests,
)
from src.aws_audit import handler

sqlglot = pytest.importorskip("sqlglot")
cfn_decode = pytest.importorskip("cfnlint.decode")

ROOT = Path(__file__).resolve().parents[1]


def split_statements(text):
    text = "\n".join(
        line for line in text.splitlines()
        if not line.strip().startswith("--")
    )
    return [part.strip() for part in text.split(";") if part.strip()]


def test_example_queries_parse_as_trino_sql():
    path = ROOT / "analytics" / "athena" / "queries.sql"
    statements = split_statements(path.read_text("utf-8"))
    assert len(statements) == 8
    for statement in statements:
        sqlglot.parse_one(statement, read="trino")


def test_saved_named_queries_parse_as_trino_sql():
    template, _ = cfn_decode.decode(str(ROOT / "infra" / "template.yaml"))
    queries = [
        resource["Properties"]["QueryString"]["Fn::Sub"]
        for resource in template["Resources"].values()
        if resource["Type"] == "AWS::Athena::NamedQuery"
    ]
    assert len(queries) == 5
    for query in queries:
        sql = query.replace("${GlueTablePrefix}", "security_audit_")
        sqlglot.parse_one(sql.strip().rstrip(";"), read="trino")


def test_ddl_parses_after_placeholder_substitution():
    path = ROOT / "analytics" / "athena" / "create_tables.sql"
    text = (
        path.read_text("utf-8")
        .replace("<database>", "db")
        .replace("<bucket>", "bucket")
        .replace("<prefix>", "security-audit/")
    )
    statements = split_statements(text)
    assert len(statements) == 2
    for statement in statements:
        sqlglot.parse_one(statement, read="hive")


@pytest.fixture(scope="module")
def quicksight_model():
    return botocore.session.get_session().get_service_model("quicksight")


def test_quicksight_requests_match_api_model(quicksight_model):
    requests = build_requests(
        account_id="123456789012",
        region="us-east-1",
        workgroup="stack-security-audit",
        database="security_audit_findings_db",
        principal_arn=(
            "arn:aws:quicksight:us-east-1:123456789012:user/default/admin"
        ),
    )
    validator = ParamValidator()
    for name, operation in (
        ("data_source", "CreateDataSource"),
        ("findings_dataset", "CreateDataSet"),
        ("runs_dataset", "CreateDataSet"),
    ):
        shape = quicksight_model.operation_model(operation).input_shape
        report = validator.validate(requests[name], shape)
        assert not report.has_errors(), report.generate_report()
    for name in ("findings_dataset", "runs_dataset"):
        sql = requests[name]["PhysicalTableMap"]["audit"]["CustomSql"][
            "SqlQuery"
        ]
        sqlglot.parse_one(sql, read="trino")


def test_quicksight_columns_exist_in_tables():
    findings = set(handler.FINDING_COLUMNS) | {"dt"}
    runs = set(handler.RUN_COLUMNS) | {"dt"}
    assert {name for name, _ in FINDINGS_COLUMNS} <= findings
    assert {name for name, _ in RUNS_COLUMNS} <= runs
    assert not re.search(r"evidence", str(FINDINGS_COLUMNS))
