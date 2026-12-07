"""Read-only S3 bucket security checks."""

from __future__ import annotations

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from .common import api_error, collect_items, finding

REQUIRED_PUBLIC_ACCESS_BLOCK = (
    "BlockPublicAcls",
    "IgnorePublicAcls",
    "BlockPublicPolicy",
    "RestrictPublicBuckets",
)
ENCRYPTION_ALGORITHMS = {"AES256", "aws:kms", "aws:kms:dsse"}
MISSING_PUBLIC_ACCESS_CODES = {"NoSuchPublicAccessBlockConfiguration"}
MISSING_ENCRYPTION_CODES = {
    "ServerSideEncryptionConfigurationNotFoundError",
    "ServerSideEncryptionConfigurationNotFound",
}
ENCRYPTION_ADVICE = (
    "Configure default encryption using an organization-approved SSE-S3 "
    "or SSE-KMS setting."
)


def _bucket_region(s3_client: Any, bucket_name: str) -> str:
    location = s3_client.get_bucket_location(Bucket=bucket_name).get(
        "LocationConstraint"
    )
    if location in (None, ""):
        return "us-east-1"
    if location == "EU":  # Legacy response value for eu-west-1.
        return "eu-west-1"
    return str(location)


def _check_public_access_block(client: Any, name: str) -> list[dict]:
    try:
        response = client.get_public_access_block(Bucket=name)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code in MISSING_PUBLIC_ACCESS_CODES:
            return [
                finding(
                    service="s3",
                    resource=name,
                    check="S3_PUBLIC_ACCESS_BLOCK",
                    severity="HIGH",
                    status="NON_COMPLIANT",
                    message=(
                        "The bucket has no bucket-level Block Public "
                        "Access configuration."
                    ),
                    recommendation=(
                        "Review the bucket's purpose and configure all four "
                        "Block Public Access settings."
                    ),
                )
            ]
        return [api_error("s3", f"GetPublicAccessBlock for {name}", error)]
    except BotoCoreError as error:
        return [api_error("s3", f"GetPublicAccessBlock for {name}", error)]

    config = response.get("PublicAccessBlockConfiguration", {})
    disabled = [
        setting
        for setting in REQUIRED_PUBLIC_ACCESS_BLOCK
        if config.get(setting) is not True
    ]
    if not disabled:
        return []
    return [
        finding(
            service="s3",
            resource=name,
            check="S3_PUBLIC_ACCESS_BLOCK",
            severity="HIGH",
            status="NON_COMPLIANT",
            message=(
                "One or more S3 Block Public Access settings are not "
                "enabled."
            ),
            recommendation=(
                "Review the bucket's purpose and enable all four Block "
                "Public Access settings where appropriate."
            ),
            evidence={"disabled_settings": disabled},
        )
    ]


def _check_default_encryption(client: Any, name: str) -> list[dict]:
    try:
        response = client.get_bucket_encryption(Bucket=name)
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code in MISSING_ENCRYPTION_CODES:
            return [
                finding(
                    service="s3",
                    resource=name,
                    check="S3_DEFAULT_ENCRYPTION",
                    severity="HIGH",
                    status="NON_COMPLIANT",
                    message=(
                        "The bucket has no default server-side encryption "
                        "configuration."
                    ),
                    recommendation=ENCRYPTION_ADVICE,
                )
            ]
        return [api_error("s3", f"GetBucketEncryption for {name}", error)]
    except BotoCoreError as error:
        return [api_error("s3", f"GetBucketEncryption for {name}", error)]

    rules = response.get("ServerSideEncryptionConfiguration", {}).get(
        "Rules", []
    )
    algorithms = {
        rule.get("ApplyServerSideEncryptionByDefault", {}).get("SSEAlgorithm")
        for rule in rules
    }
    if algorithms and algorithms.issubset(ENCRYPTION_ALGORITHMS):
        return []
    return [
        finding(
            service="s3",
            resource=name,
            check="S3_DEFAULT_ENCRYPTION",
            severity="HIGH",
            status="NON_COMPLIANT",
            message=(
                "No supported default server-side encryption algorithm "
                "was found."
            ),
            recommendation=ENCRYPTION_ADVICE,
            evidence={
                "algorithms_found": sorted(str(value) for value in algorithms)
            },
        )
    ]


def _check_policy_status(client: Any, name: str) -> list[dict]:
    try:
        status = client.get_bucket_policy_status(Bucket=name).get(
            "PolicyStatus", {}
        )
    except ClientError as error:
        code = error.response.get("Error", {}).get("Code", "")
        if code == "NoSuchBucketPolicy":
            return []
        return [api_error("s3", f"GetBucketPolicyStatus for {name}", error)]
    except BotoCoreError as error:
        return [api_error("s3", f"GetBucketPolicyStatus for {name}", error)]

    if status.get("IsPublic") is not True:
        return []
    return [
        finding(
            service="s3",
            resource=name,
            check="S3_PUBLIC_BUCKET_POLICY",
            severity="CRITICAL",
            status="NON_COMPLIANT",
            message="The bucket policy is classified by S3 as public.",
            recommendation=(
                "Review the bucket policy and remove unintended public "
                "principals or public access paths."
            ),
            evidence={"policy_is_public": True},
        )
    ]


def audit_s3(s3_client: Any, *, client_factory=None) -> list[dict[str, Any]]:
    """Inspect every bucket's BPA, default encryption and policy status.

    All calls are read-only. The caller may supply ``client_factory(region)``
    so bucket-level APIs are sent to each bucket's home region.
    """
    findings: list[dict[str, Any]] = []
    try:
        buckets = collect_items(s3_client, "list_buckets", "Buckets")
    except (ClientError, BotoCoreError) as error:
        return [api_error("s3", "ListBuckets", error)]

    current_region = getattr(
        getattr(s3_client, "meta", None), "region_name", None
    )
    for bucket in buckets:
        name = bucket.get("Name", "unknown-bucket")
        try:
            home_region = _bucket_region(s3_client, name)
        except (ClientError, BotoCoreError) as error:
            findings.append(
                api_error("s3", f"GetBucketLocation for {name}", error)
            )
            continue

        if home_region != current_region:
            if client_factory is None:
                findings.append(
                    finding(
                        service="s3",
                        resource=name,
                        check="S3_BUCKET_REGION_ROUTING",
                        severity="ERROR",
                        status="ERROR",
                        message=(
                            f"Bucket is in {home_region}, but no regional "
                            "client factory was provided."
                        ),
                        recommendation=(
                            "Provide an approved Boto3 S3 client factory "
                            "for each bucket home region."
                        ),
                        evidence={
                            "bucket_region": home_region,
                            "client_region": current_region,
                        },
                    )
                )
                continue
            bucket_client = client_factory(home_region)
        else:
            bucket_client = s3_client

        bucket_findings = (
            _check_public_access_block(bucket_client, name)
            + _check_default_encryption(bucket_client, name)
            + _check_policy_status(bucket_client, name)
        )
        for item in bucket_findings:
            item["region"] = home_region
        findings.extend(bucket_findings)

    return findings
