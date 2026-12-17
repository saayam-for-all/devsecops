from typing import Any, Optional
import json

# Security settings required by our S3 audit baseline.
REQUIRED_SETTINGS = [
    "BlockPublicAcls",
    "IgnorePublicAcls",
    "BlockPublicPolicy",
    "RestrictPublicBuckets",
]


def audit_s3_bucket(
    bucket_name: str, public_access_block: Optional[dict[str, Any]]
) -> list[dict[str, Any]]:

    findings = []

    # Step 1: Check whether the configuration exists.
    if public_access_block is None:

        findings.append(
            {
                "resource_id": bucket_name,
                "service": "S3",
                "check_id": "S3-001",
                "severity": "MEDIUM",
                "status": "REVIEW_REQUIRED",
                "description": (
                    "Bucket-level public access block "
                    "configuration is missing."
                ),
                "recommendation": (
                    "Review account-level public access settings, "
                    "bucket policies and ACLs."
                ),
            }
        )

        return findings

    # Step 2: Find disabled or missing security settings.
    disabled_settings = [
        setting
        for setting in REQUIRED_SETTINGS
        if public_access_block.get(setting) is not True
    ]

    # Step 3: Generate a finding if settings are disabled.
    if disabled_settings:

        findings.append(
            {
                "resource_id": bucket_name,
                "service": "S3",
                "check_id": "S3-001",
                "severity": "MEDIUM",
                "status": "NON_COMPLIANT",
                "description": (
                    "One or more bucket-level public access "
                    "protections are missing or disabled."
                ),
                "details": disabled_settings,
            }
        )

    return findings


def audit_multiple_buckets(
    buckets: list[dict[str, Any]],
) -> list[dict[str, Any]]:

    all_findings = []

    # Step 1: Loop through every bucket.
    for bucket in buckets:

        bucket_name = bucket["name"]

        public_access_block = bucket.get("public_access_block")

        # Step 2: Audit the individual bucket.
        findings = audit_s3_bucket(bucket_name, public_access_block)

        # Step 3: Collect all findings.
        all_findings.extend(findings)

    return all_findings


if __name__ == "__main__":

    # Sample AWS bucket configurations.
    sample_buckets = [
        {
            "name": "customer-documents",
            "public_access_block": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            },
        },
        {
            "name": "public-files",
            "public_access_block": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": False,
                "RestrictPublicBuckets": True,
            },
        },
        {"name": "company-backups", "public_access_block": None},
    ]

    # Run the security audit.
    results = audit_multiple_buckets(sample_buckets)

    # Print the audit summary.
    print("\n===================================")
    print("       AWS SECURITY AUDIT")
    print("===================================")

    print(f"Total buckets scanned: {len(sample_buckets)}")
    print(f"Total security findings: {len(results)}")

    # Print findings.
    print("\nSECURITY FINDINGS")
    print("-----------------------------------")

    if not results:
        print("No findings detected.")

    else:
        print(json.dumps(results, indent=4))

    print("\n===================================")
    print("       AUDIT COMPLETED")
    print("===================================")
