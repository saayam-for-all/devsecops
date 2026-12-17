"""Invoke the *built* Lambda package against moto (no real AWS).

Run after ``sam build``. It imports the handler from the build directory
exactly as Lambda would (``aws_audit.handler.lambda_handler``), so it
catches packaging mistakes that unit tests run from ``src/`` cannot, and
it checks every object the handler writes against the expected schema.

    sam build --template-file infra/template.yaml
    python scripts/smoke_test_package.py \
        .aws-sam/build/DailySecurityAuditFunction
"""

from __future__ import annotations

import importlib
import json
import os
import sys
from types import SimpleNamespace

SEVERITIES = {"CRITICAL", "HIGH", "MEDIUM", "LOW", "ERROR"}
STATUSES = {"NON_COMPLIANT", "REVIEW_REQUIRED", "ERROR"}
BUCKET = "smoke-test-reports"


def check(condition: bool, message: str) -> None:
    if not condition:
        raise SystemExit(f"SMOKE TEST FAILED: {message}")


def main(build_dir: str) -> int:
    check(os.path.isfile(os.path.join(build_dir, "aws_audit", "handler.py")),
          f"{build_dir} does not contain aws_audit/handler.py")
    sys.path.insert(0, os.path.abspath(build_dir))
    for name in ("AWS_PROFILE", "AWS_DEFAULT_PROFILE"):
        os.environ.pop(name, None)
    os.environ.update(
        AWS_ACCESS_KEY_ID="testing",
        AWS_SECRET_ACCESS_KEY="testing",
        AWS_DEFAULT_REGION="us-east-1",
        AWS_REGION="us-east-1",
        REPORT_BUCKET=BUCKET,
        REPORT_PREFIX="security-audit/",
        AUDIT_SERVICES="s3,iam,ec2,rds,lambda",
        AUDIT_REGIONS="us-east-1,us-west-2",
    )

    import boto3
    import moto

    with moto.mock_aws():
        s3 = boto3.client("s3", region_name="us-east-1")
        s3.create_bucket(Bucket=BUCKET)
        topic = boto3.client("sns", region_name="us-east-1").create_topic(
            Name="smoke"
        )["TopicArn"]
        os.environ["SNS_TOPIC_ARN"] = topic
        ec2 = boto3.client("ec2", region_name="us-west-2")
        group = ec2.create_security_group(
            GroupName="ssh", Description="smoke"
        )["GroupId"]
        ec2.authorize_security_group_ingress(
            GroupId=group,
            IpPermissions=[{
                "IpProtocol": "tcp", "FromPort": 22, "ToPort": 22,
                "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
            }],
        )

        module = importlib.import_module("aws_audit.handler")
        check(module.__file__.startswith(os.path.abspath(build_dir)),
              f"handler imported from {module.__file__}, not the build")
        context = SimpleNamespace(
            aws_request_id="smoke",
            invoked_function_arn=(
                "arn:aws:lambda:us-east-1:123456789012:function:smoke"
            ),
        )
        result = module.lambda_handler({}, context)
        check(result["statusCode"] == 200, "status code is not 200")
        body = json.loads(result["body"])

        def read(key):
            return s3.get_object(Bucket=BUCKET, Key=key)["Body"].read()

        report = json.loads(read(body["report_key"]))
        check(report["schema_version"] == "1.3", "unexpected schema version")
        check(report["regions_scanned"] == ["us-east-1", "us-west-2"],
              "regions_scanned mismatch")

        rows = [json.loads(line) for line in
                read(body["findings_key"]).decode().splitlines()]
        check(len(rows) == report["summary"]["total_findings"],
              "findings file row count differs from summary")
        for row in rows:
            check(tuple(row) == module.FINDING_COLUMNS,
                  f"row columns {tuple(row)}")
            check(row["severity"] in SEVERITIES, f"severity {row}")
            check(row["status"] in STATUSES, f"status {row}")
            check(len(row["finding_id"]) == 16, "finding_id length")
            json.loads(row["evidence_json"])
        check(any(row["check"] == "EC2_PUBLIC_SSH_PORT"
                  and row["region"] == "us-west-2" for row in rows),
              "expected the us-west-2 SSH finding")

        run = json.loads(read(body["runs_key"]))
        check(tuple(run) == module.RUN_COLUMNS, "run row columns")
        check(body["alert_sent"] is True, "SNS alert was not sent")

    print(json.dumps({"smoke_test": "passed", "findings": len(rows),
                      "summary": report["summary"]}, indent=2))
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    raise SystemExit(main(sys.argv[1]))
