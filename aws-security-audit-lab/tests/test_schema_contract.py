"""Keep the handler output, Glue tables, DDL, and IAM lists in sync.

A column added in one place but not the others would silently show up as
NULL in Athena, so these tests compare every copy of the schema.
"""

import re
from pathlib import Path

import pytest

from src.aws_audit import handler

cfn_decode = pytest.importorskip("cfnlint.decode")

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "infra" / "template.yaml"
DDL = ROOT / "analytics" / "athena" / "create_tables.sql"


@pytest.fixture(scope="module")
def template():
    decoded, errors = cfn_decode.decode(str(TEMPLATE))
    assert not errors
    return decoded


def glue_columns(template, logical_id):
    table = template["Resources"][logical_id]["Properties"]["TableInput"]
    return tuple(col["Name"] for col in table["StorageDescriptor"]["Columns"])


def ddl_columns(table_suffix):
    text = DDL.read_text(encoding="utf-8")
    block = re.search(
        rf"security_audit_{table_suffix} \((.*?)\)\s*PARTITIONED",
        text,
        re.S,
    ).group(1)
    return tuple(
        line.split()[0].strip("`")
        for line in block.strip().splitlines()
        if line.strip()
    )


def test_findings_schema_matches_everywhere(template):
    assert glue_columns(template, "FindingsTable") == handler.FINDING_COLUMNS
    assert ddl_columns("findings") == handler.FINDING_COLUMNS


def test_runs_schema_matches_everywhere(template):
    assert glue_columns(template, "RunsTable") == handler.RUN_COLUMNS
    assert ddl_columns("runs") == handler.RUN_COLUMNS


def test_lambda_role_grants_exactly_the_scan_actions(template):
    from scripts.aws_preflight import SCAN_ACTIONS

    role = template["Resources"]["AuditLambdaRole"]["Properties"]
    read_policy = next(
        policy for policy in role["Policies"]
        if isinstance(policy, dict)
        and policy.get("PolicyName") == "ReadOnlySecurityAudit"
    )
    granted = sorted(
        action
        for statement in read_policy["PolicyDocument"]["Statement"]
        for action in statement["Action"]
    )
    assert granted == sorted(SCAN_ACTIONS)
    # Read policy must stay read-only.
    assert not [
        action for action in granted
        if action.split(":")[1].startswith(("Put", "Create", "Delete",
                                            "Update", "Attach"))
    ]


def test_scan_actions_cover_every_api_the_auditors_call():
    """Each boto3 call in the auditors must have a matching IAM action."""
    from scripts.aws_preflight import SCAN_ACTIONS

    special = {
        ("s3", "list_buckets"): "s3:ListAllMyBuckets",
        ("s3", "get_public_access_block"): "s3:GetBucketPublicAccessBlock",
        ("s3", "get_bucket_encryption"): "s3:GetEncryptionConfiguration",
    }
    sources = {
        "s3": "s3.py",
        "iam": "iam.py",
        "ec2": "ec2.py",
        "rds": "rds.py",
        "lambda": "lambda_audit.py",
    }
    pattern = re.compile(
        r'(?:client\.|collect_items\(\s*\w+,\s*"|get_paginator\(")'
        r'([a-z_]+)'
    )
    for service, filename in sources.items():
        text = (ROOT / "src" / "aws_audit" / filename).read_text("utf-8")
        for operation in set(pattern.findall(text)):
            if operation in {"get_paginator", "meta"}:
                continue
            action = special.get((service, operation)) or (
                f"{service}:"
                + "".join(part.title() for part in operation.split("_"))
            )
            action = action.replace("Mfa", "MFA").replace("Db", "DB")
            assert action in SCAN_ACTIONS, (filename, operation, action)


def test_created_bucket_is_private_and_encrypted(template):
    props = template["Resources"]["AuditReportBucket"]["Properties"]
    assert all(props["PublicAccessBlockConfiguration"].values())
    rule = props["BucketEncryption"]["ServerSideEncryptionConfiguration"][0]
    assert rule["ServerSideEncryptionByDefault"]["SSEAlgorithm"] == "AES256"
    statement = template["Resources"]["AuditReportBucketPolicy"][
        "Properties"]["PolicyDocument"]["Statement"][0]
    assert statement["Effect"] == "Deny"
    assert statement["Condition"]["Bool"]["aws:SecureTransport"] == "false"


def test_lambda_environment_matches_handler_settings(template):
    env = template["Resources"]["DailySecurityAuditFunction"]["Properties"][
        "Environment"]["Variables"]
    documented = set(re.findall(r"``([A-Z_]+)``", handler.__doc__))
    assert set(env) <= documented
    assert {"REPORT_BUCKET", "AUDIT_REGIONS", "SNS_TOPIC_ARN"} <= set(env)


def test_log_permissions_cover_streams_in_own_group_only(template):
    role = template["Resources"]["AuditLambdaRole"]["Properties"]
    write_policy = next(
        policy for policy in role["Policies"]
        if isinstance(policy, dict)
        and policy.get("PolicyName") == "WriteAuditOutputs"
    )
    statement = next(
        item for item in write_policy["PolicyDocument"]["Statement"]
        if item["Sid"] == "WriteLambdaLogs"
    )
    assert sorted(statement["Action"]) == [
        "logs:CreateLogStream",
        "logs:PutLogEvents",
    ]
    resource = statement["Resource"]["Fn::Sub"]
    assert resource == (
        "arn:${AWS::Partition}:logs:${AWS::Region}:${AWS::AccountId}"
        ":log-group:${AuditLogGroup}:*"
    )


def test_report_prefix_cannot_be_empty(template):
    """An empty prefix would widen s3:PutObject to the whole bucket."""
    pattern = template["Parameters"]["ReportPrefix"]["AllowedPattern"]
    assert not re.fullmatch(pattern, "")
    assert re.fullmatch(pattern, "security-audit/")
    assert re.fullmatch(pattern, "audit/daily/")
    assert not re.fullmatch(pattern, "security-audit")
