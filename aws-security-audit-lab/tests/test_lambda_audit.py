import json

from botocore.stub import Stubber
import boto3

from src.aws_audit.lambda_audit import audit_lambda

FUNCTION_ARN = "arn:aws:lambda:us-east-1:123456789012:function:demo"


def make_lambda():
    return boto3.client(
        "lambda",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def function_response():
    return {
        "Functions": [
            {
                "FunctionName": "demo",
                "FunctionArn": FUNCTION_ARN,
                "Runtime": "python3.12",
                "Role": "arn:aws:iam::123456789012:role/demo",
                "Handler": "app.handler",
                "CodeSize": 1,
                "Description": "",
                "Timeout": 3,
                "MemorySize": 128,
                "LastModified": "2026-01-01T00:00:00.000+0000",
                "CodeSha256": "abc",
                "Version": "$LATEST",
            }
        ]
    }


def test_lambda_flags_unconditioned_wildcard_principal():
    client = make_lambda()
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Sid": "PublicInvoke",
                "Effect": "Allow",
                "Principal": "*",
                "Action": "lambda:InvokeFunction",
                "Resource": FUNCTION_ARN,
            }
        ],
    }
    stubber = Stubber(client)
    stubber.add_response("list_functions", function_response())
    stubber.add_response(
        "get_policy", {"Policy": json.dumps(policy)}, {"FunctionName": "demo"}
    )
    with stubber:
        findings = audit_lambda(client)
    assert len(findings) == 1
    assert findings[0]["check"] == "LAMBDA_WILDCARD_PRINCIPAL"
    assert findings[0]["status"] == "NON_COMPLIANT"


def test_lambda_conditioned_wildcard_is_review_required_not_ignored():
    client = make_lambda()
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Principal": "*",
                "Action": "lambda:InvokeFunction",
                "Resource": FUNCTION_ARN,
                "Condition": {
                    "StringEquals": {"AWS:SourceAccount": "123456789012"}
                },
            }
        ],
    }
    stubber = Stubber(client)
    stubber.add_response("list_functions", function_response())
    stubber.add_response(
        "get_policy", {"Policy": json.dumps(policy)}, {"FunctionName": "demo"}
    )
    with stubber:
        findings = audit_lambda(client)
    assert len(findings) == 1
    assert findings[0]["severity"] == "MEDIUM"
    assert findings[0]["status"] == "REVIEW_REQUIRED"


def test_deprecated_runtime_is_flagged_without_policy():
    client = make_lambda()
    stubber = Stubber(client)
    response = function_response()
    response["Functions"][0]["Runtime"] = "python3.8"
    stubber.add_response("list_functions", response)
    stubber.add_client_error(
        "get_policy", service_error_code="ResourceNotFoundException"
    )
    with stubber:
        findings = audit_lambda(client)
    assert [item["check"] for item in findings] == [
        "LAMBDA_DEPRECATED_RUNTIME"
    ]
    assert findings[0]["evidence"] == {"runtime": "python3.8"}
