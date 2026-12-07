"""Read-only AWS inventory and permission check before deploying #32.

Lists the resources issue #32 says already exist (built by hand in the
console), looks for anything this stack could clash with, and simulates
the permissions the deployment needs. It only calls Get/List/Describe
APIs plus iam:SimulatePrincipalPolicy, which evaluates policies without
performing any action. Nothing is created, changed, or deleted.

    python scripts/aws_preflight.py --profile saayam-audit --region us-east-1

The JSON result goes to reports/aws-preflight.json (git-ignored because
it contains account metadata).
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from botocore.exceptions import BotoCoreError, ClientError

# Names taken from the "Applied Solution" section of issue #32.
EXISTING = {
    "lambda_function": "DailySecurityAudit",
    "eventbridge_rule": "DailySecurityAuditTrigger",
    "sns_topic": "SecurityAuditAlerts",
    "buckets": ["saayam-security-audit-results", "saayam-virginia-private"],
    "glue_database": "security_audit_scans_db",
    "glue_crawler": "SecurityAuditScanResultsCrawler",
    "iam_roles": ["LambdaAuditRole", "AWSGlueServiceRole-S3BucketScan"],
    "iam_policy": "SecurityAuditLambdaPolicy",
}
DEFAULT_STACK = "saayam-security-audit"

# What `sam deploy` of infra/template.yaml needs from the deployer.
DEPLOY_ACTIONS = [
    "cloudformation:CreateChangeSet",
    "cloudformation:ExecuteChangeSet",
    "cloudformation:DescribeStacks",
    "s3:CreateBucket",
    "s3:PutBucketPolicy",
    "s3:PutEncryptionConfiguration",
    "s3:PutBucketPublicAccessBlock",
    "s3:PutLifecycleConfiguration",
    "s3:PutObject",
    "iam:CreateRole",
    "iam:PutRolePolicy",
    "iam:PassRole",
    "lambda:CreateFunction",
    "lambda:AddPermission",
    "events:PutRule",
    "events:PutTargets",
    "sns:CreateTopic",
    "sns:SetTopicAttributes",
    "sns:Subscribe",
    "kms:CreateKey",
    "logs:CreateLogGroup",
    "logs:PutRetentionPolicy",
    "cloudwatch:PutMetricAlarm",
    "glue:CreateDatabase",
    "glue:CreateTable",
    "athena:CreateWorkGroup",
    "athena:CreateNamedQuery",
]
# What the read-only scanner needs (same list as the Lambda role).
SCAN_ACTIONS = [
    "s3:ListAllMyBuckets",
    "s3:GetBucketLocation",
    "s3:GetBucketPublicAccessBlock",
    "s3:GetEncryptionConfiguration",
    "s3:GetBucketPolicyStatus",
    "iam:ListUsers",
    "iam:ListAccessKeys",
    "iam:GetAccessKeyLastUsed",
    "iam:GetAccountSummary",
    "iam:GetLoginProfile",
    "iam:ListMFADevices",
    "ec2:DescribeInstances",
    "ec2:DescribeSecurityGroups",
    "ec2:DescribeVolumes",
    "ec2:GetEbsEncryptionByDefault",
    "rds:DescribeDBInstances",
    "lambda:ListFunctions",
    "lambda:GetPolicy",
]


def _code(error: Exception) -> str:
    if isinstance(error, ClientError):
        return str(error.response.get("Error", {}).get("Code", "ClientError"))
    return type(error).__name__


def _check(fn: Callable[[], Any]) -> dict[str, Any]:
    """Run one read-only call; turn 'not found' and errors into data."""
    try:
        return {"status": "found", "detail": fn()}
    except (ClientError, BotoCoreError, NotImplementedError) as error:
        code = _code(error)
        missing = {
            "ResourceNotFoundException",
            "NoSuchEntity",
            "EntityNotFoundException",
            "NotFound",
            "404",
            "NoSuchBucket",
            "ValidationError",
        }
        if code in missing or "NotFound" in code:
            return {"status": "not_found"}
        return {"status": "error", "error_code": code}


def principal_for_simulation(caller_arn: str) -> str:
    """Map an STS assumed-role ARN to the IAM role ARN IAM can simulate."""
    parts = caller_arn.split(":")
    if len(parts) < 6 or not parts[5].startswith("assumed-role/"):
        return caller_arn
    role_name = parts[5].split("/")[1]
    if role_name.startswith("AWSReservedSSO_"):
        path = "aws-reserved/sso.amazonaws.com/"
    else:
        path = ""
    return f"arn:{parts[1]}:iam::{parts[4]}:role/{path}{role_name}"


MFA_CONTEXT = [
    {
        "ContextKeyName": "aws:MultiFactorAuthPresent",
        "ContextKeyValues": ["true"],
        "ContextKeyType": "boolean",
    },
    {
        "ContextKeyName": "aws:MultiFactorAuthAge",
        "ContextKeyValues": ["60"],
        "ContextKeyType": "numeric",
    },
]

# Actions that a "found" or "not_found" result proves were allowed for
# the caller during this run (an AccessDenied would have been "error").
OBSERVED_ACTIONS = {
    "lambda_function": ["lambda:GetFunctionConfiguration"],
    "audit_related_functions": ["lambda:ListFunctions"],
    "iam_policy": ["iam:ListPolicies"],
    "stack": ["cloudformation:DescribeStacks"],
    "audit_related_stacks": ["cloudformation:ListStacks"],
}


def simulate(
    iam: Any,
    principal: str,
    actions: list[str],
    context: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Simulate identity policies; report why each action is denied.

    The simulation does not see SCPs or resource policies, and conditions
    whose context keys are not supplied (MFA, source IP, tags) evaluate as
    not matched, so an implicitDeny with missing_context is not proof that
    the real call fails.
    """
    kwargs: dict[str, Any] = {
        "PolicySourceArn": principal,
        "ActionNames": actions,
    }
    if context:
        kwargs["ContextEntries"] = context
    try:
        results = []
        paginator = iam.get_paginator("simulate_principal_policy")
        for page in paginator.paginate(**kwargs):
            results.extend(page.get("EvaluationResults", []))
    except Exception as error:  # noqa: BLE001 - preflight must not crash
        return {"status": "error", "error_code": _code(error)}
    denied = sorted(
        (item for item in results if item.get("EvalDecision") != "allowed"),
        key=lambda item: item["EvalActionName"],
    )
    missing = sorted(
        {
            key
            for item in denied
            for key in item.get("MissingContextValues", [])
        }
    )
    return {
        "status": "ok",
        "allowed": len(results) - len(denied),
        "denied": [item["EvalActionName"] for item in denied],
        "explicit_deny": [
            item["EvalActionName"]
            for item in denied
            if item.get("EvalDecision") == "explicitDeny"
        ],
        "missing_context_keys": missing,
    }


def observed_allowed(result: dict[str, Any]) -> list[str]:
    """List actions that real calls in this run proved were allowed."""
    sections = {
        **result["existing_issue32_resources"],
        **result["possible_conflicts"],
    }
    seen = set()
    for key, actions in OBSERVED_ACTIONS.items():
        if sections.get(key, {}).get("status") in {"found", "not_found"}:
            seen.update(actions)
    for key, value in sections.items():
        if key.startswith("bucket:") and value.get("status") == "found":
            seen.update({"s3:GetBucketLocation", "s3:ListBucket"})
        if key.startswith("iam_role:") and value.get("status") == "found":
            seen.add("iam:ListAttachedRolePolicies")
    return sorted(seen)


def inventory(
    session: Any, region: str, stack_name: str = DEFAULT_STACK
) -> dict[str, Any]:
    def client(name: str) -> Any:
        return session.client(name, region_name=region)

    sts, iam, s3 = client("sts"), client("iam"), client("s3")
    lam, events, sns = client("lambda"), client("events"), client("sns")
    glue, athena = client("glue"), client("athena")
    cfn = client("cloudformation")

    identity = sts.get_caller_identity()
    account = identity["Account"]
    result: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "account_id": account,
        "caller_arn": identity["Arn"],
        "region": region,
        "existing_issue32_resources": {},
        "possible_conflicts": {},
        "permissions": {},
    }
    found = result["existing_issue32_resources"]

    found["lambda_function"] = _check(
        lambda: {
            key: lam.get_function_configuration(
                FunctionName=EXISTING["lambda_function"]
            ).get(key)
            for key in ("Runtime", "Handler", "LastModified", "Timeout")
        }
    )
    found["eventbridge_rule"] = _check(
        lambda: {
            key: events.describe_rule(Name=EXISTING["eventbridge_rule"]).get(
                key
            )
            for key in ("ScheduleExpression", "State")
        }
    )
    topic_arn = f"arn:aws:sns:{region}:{account}:{EXISTING['sns_topic']}"
    found["sns_topic"] = _check(
        lambda: {
            "arn": topic_arn,
            **{
                key: sns.get_topic_attributes(TopicArn=topic_arn)[
                    "Attributes"
                ].get(key)
                for key in ("SubscriptionsConfirmed", "KmsMasterKeyId")
            },
        }
    )
    for bucket in EXISTING["buckets"]:
        found[f"bucket:{bucket}"] = _check(
            lambda bucket=bucket: {
                "region": s3.get_bucket_location(Bucket=bucket).get(
                    "LocationConstraint"
                )
                or "us-east-1",
                "top_level_prefixes": [
                    item["Prefix"]
                    for item in s3.list_objects_v2(
                        Bucket=bucket, Delimiter="/", MaxKeys=50
                    ).get("CommonPrefixes", [])
                ],
            }
        )
    found["glue_database"] = _check(
        lambda: {
            "tables": [
                table["Name"]
                for table in glue.get_tables(
                    DatabaseName=EXISTING["glue_database"]
                ).get("TableList", [])
            ]
        }
    )
    found["glue_crawler"] = _check(
        lambda: {
            key: glue.get_crawler(Name=EXISTING["glue_crawler"])[
                "Crawler"
            ].get(key)
            for key in ("State", "DatabaseName", "Schedule")
        }
    )
    for role in EXISTING["iam_roles"]:
        found[f"iam_role:{role}"] = _check(
            lambda role=role: {
                "attached_policies": [
                    item["PolicyName"]
                    for item in iam.list_attached_role_policies(
                        RoleName=role
                    ).get("AttachedPolicies", [])
                ]
            }
        )
    found["iam_policy"] = _check(
        lambda: {
            "matches": [
                item["Arn"]
                for page in iam.get_paginator("list_policies").paginate(
                    Scope="Local"
                )
                for item in page.get("Policies", [])
                if item["PolicyName"] == EXISTING["iam_policy"]
            ]
        }
    )
    found["athena_workgroups"] = _check(
        lambda: [
            item["Name"]
            for item in athena.list_work_groups().get("WorkGroups", [])
        ]
    )

    conflicts = result["possible_conflicts"]
    conflicts["stack"] = _check(
        lambda: cfn.describe_stacks(StackName=stack_name)["Stacks"][0][
            "StackStatus"
        ]
    )
    conflicts["audit_related_stacks"] = _check(
        lambda: [
            stack["StackName"]
            for page in cfn.get_paginator("list_stacks").paginate()
            for stack in page.get("StackSummaries", [])
            if stack.get("StackStatus") != "DELETE_COMPLETE"
            and "audit" in stack["StackName"].lower()
        ]
    )
    conflicts["audit_related_functions"] = _check(
        lambda: [
            fn["FunctionName"]
            for page in lam.get_paginator("list_functions").paginate()
            for fn in page.get("Functions", [])
            if "audit" in fn["FunctionName"].lower()
        ]
    )
    conflicts["glue_database_security_audit_findings_db"] = _check(
        lambda: glue.get_database(Name="security_audit_findings_db")[
            "Database"
        ]["Name"]
    )
    conflicts["quicksight_subscription"] = _check(
        lambda: client("quicksight").describe_account_subscription(
            AwsAccountId=account
        )["AccountInfo"].get("AccountSubscriptionStatus")
    )

    principal = principal_for_simulation(identity["Arn"])
    result["permissions"] = {
        "simulated_principal": principal,
        "scan": simulate(iam, principal, SCAN_ACTIONS),
        "deploy": simulate(iam, principal, DEPLOY_ACTIONS),
        # Same simulation as if the session had signed in with MFA, to
        # show whether MFA-conditioned policies explain the denials.
        "scan_with_mfa_context": simulate(
            iam, principal, SCAN_ACTIONS, MFA_CONTEXT
        ),
        "deploy_with_mfa_context": simulate(
            iam, principal, DEPLOY_ACTIONS, MFA_CONTEXT
        ),
        "observed_allowed_in_this_run": observed_allowed(result),
    }
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--stack-name", default=DEFAULT_STACK)
    parser.add_argument("--output", default="reports/aws-preflight.json")
    args = parser.parse_args()

    import boto3

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    result = inventory(session, args.region, args.stack_name)
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, default=str), "utf-8")
    print(json.dumps(result, indent=2, default=str))
    print(f"\nSaved to {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
