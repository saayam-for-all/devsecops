"""Read-only Lambda resource-policy checks."""

from __future__ import annotations

import json
from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from .common import api_error, collect_items, finding

CONDITIONED_MESSAGE = (
    "The Lambda resource policy grants a wildcard principal with a "
    "condition; verify that the condition meaningfully restricts access."
)
UNCONDITIONED_MESSAGE = (
    "The Lambda resource policy allows a wildcard principal without a "
    "restricting condition."
)
# Runtimes AWS has already deprecated (no security patches). Review this
# list against the AWS Lambda runtimes page when a new runtime retires.
DEPRECATED_RUNTIMES = frozenset(
    {
        "python2.7", "python3.6", "python3.7", "python3.8", "python3.9",
        "nodejs", "nodejs4.3", "nodejs4.3-edge", "nodejs6.10",
        "nodejs8.10", "nodejs10.x", "nodejs12.x", "nodejs14.x",
        "nodejs16.x", "nodejs18.x",
        "java8", "dotnetcore1.0", "dotnetcore2.0", "dotnetcore2.1",
        "dotnetcore3.1", "dotnet5.0", "dotnet6", "dotnet7",
        "ruby2.5", "ruby2.7", "go1.x", "provided",
    }
)


def _runtime_findings(function: dict[str, Any]) -> list[dict[str, Any]]:
    runtime = function.get("Runtime")
    if runtime not in DEPRECATED_RUNTIMES:
        return []
    return [
        finding(
            service="lambda",
            resource=function.get("FunctionName", "unknown-function"),
            check="LAMBDA_DEPRECATED_RUNTIME",
            severity="MEDIUM",
            status="NON_COMPLIANT",
            message=(
                f"The function uses the deprecated runtime {runtime}, which "
                "no longer receives security patches."
            ),
            recommendation=(
                "Upgrade the function to a supported runtime and re-test it."
            ),
            evidence={"runtime": runtime},
        )
    ]


def _has_wildcard_principal(principal: Any) -> bool:
    if principal == "*":
        return True
    if isinstance(principal, dict):
        for value in principal.values():
            if value == "*" or (isinstance(value, list) and "*" in value):
                return True
    return False


def _policy_findings(
    function_name: str, policy_text: str
) -> list[dict[str, Any]]:
    try:
        policy = json.loads(policy_text)
    except (TypeError, json.JSONDecodeError):
        return [
            finding(
                service="lambda",
                resource=function_name,
                check="LAMBDA_RESOURCE_POLICY_PARSE",
                severity="ERROR",
                status="ERROR",
                message="The Lambda resource policy could not be parsed.",
                recommendation=(
                    "Review the policy returned by AWS before drawing a "
                    "security conclusion."
                ),
            )
        ]

    statements = policy.get("Statement", [])
    if isinstance(statements, dict):
        statements = [statements]
    findings: list[dict[str, Any]] = []
    for statement in statements:
        if statement.get("Effect") != "Allow":
            continue
        if not _has_wildcard_principal(statement.get("Principal")):
            continue
        has_condition = bool(statement.get("Condition"))
        findings.append(
            finding(
                service="lambda",
                resource=function_name,
                check="LAMBDA_WILDCARD_PRINCIPAL",
                severity="MEDIUM" if has_condition else "HIGH",
                status=(
                    "REVIEW_REQUIRED" if has_condition else "NON_COMPLIANT"
                ),
                message=(
                    CONDITIONED_MESSAGE
                    if has_condition
                    else UNCONDITIONED_MESSAGE
                ),
                recommendation=(
                    "Restrict the principal to approved AWS accounts or "
                    "services and verify SourceArn/SourceAccount or "
                    "equivalent conditions."
                ),
                evidence={
                    "statement_id": statement.get("Sid"),
                    "action": statement.get("Action"),
                    "has_condition": has_condition,
                },
            )
        )
    return findings


def audit_lambda(lambda_client: Any) -> list[dict[str, Any]]:
    """Flag deprecated runtimes and wildcard resource-policy principals."""
    findings: list[dict[str, Any]] = []
    try:
        functions = collect_items(lambda_client, "list_functions", "Functions")
    except (ClientError, BotoCoreError) as error:
        return [api_error("lambda", "ListFunctions", error)]

    for function in functions:
        function_name = function.get("FunctionName", "unknown-function")
        findings.extend(_runtime_findings(function))
        try:
            response = lambda_client.get_policy(FunctionName=function_name)
        except ClientError as error:
            code = error.response.get("Error", {}).get("Code", "")
            if code == "ResourceNotFoundException":
                continue
            findings.append(
                api_error("lambda", f"GetPolicy for {function_name}", error)
            )
            continue
        except BotoCoreError as error:
            findings.append(
                api_error("lambda", f"GetPolicy for {function_name}", error)
            )
            continue

        policy_text = response.get("Policy")
        if policy_text:
            findings.extend(_policy_findings(function_name, policy_text))
    return findings
