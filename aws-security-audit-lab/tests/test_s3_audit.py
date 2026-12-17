from botocore.stub import Stubber
import boto3

from src.aws_audit.s3 import audit_s3


def make_s3(region="us-east-1"):
    return boto3.client(
        "s3",
        region_name=region,
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def no_policy(stubber, bucket):
    stubber.add_client_error(
        "get_bucket_policy_status",
        service_error_code="NoSuchBucketPolicy",
        expected_params={"Bucket": bucket},
    )


def test_s3_flags_disabled_public_access_and_missing_encryption():
    client = make_s3()
    stubber = Stubber(client)
    stubber.add_response(
        "list_buckets", {"Buckets": [{"Name": "demo-bucket"}]}
    )
    stubber.add_response("get_bucket_location", {}, {"Bucket": "demo-bucket"})
    stubber.add_response(
        "get_public_access_block",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": False,
                "RestrictPublicBuckets": True,
            }
        },
        {"Bucket": "demo-bucket"},
    )
    stubber.add_client_error(
        "get_bucket_encryption",
        service_error_code="ServerSideEncryptionConfigurationNotFoundError",
        expected_params={"Bucket": "demo-bucket"},
    )
    no_policy(stubber, "demo-bucket")
    with stubber:
        findings = audit_s3(client)
    assert {item["check"] for item in findings} == {
        "S3_PUBLIC_ACCESS_BLOCK",
        "S3_DEFAULT_ENCRYPTION",
    }
    assert all(item["status"] == "NON_COMPLIANT" for item in findings)


def test_s3_compliant_bucket_returns_no_findings():
    client = make_s3()
    stubber = Stubber(client)
    stubber.add_response(
        "list_buckets", {"Buckets": [{"Name": "safe-bucket"}]}
    )
    stubber.add_response("get_bucket_location", {}, {"Bucket": "safe-bucket"})
    stubber.add_response(
        "get_public_access_block",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            }
        },
        {"Bucket": "safe-bucket"},
    )
    stubber.add_response(
        "get_bucket_encryption",
        {
            "ServerSideEncryptionConfiguration": {
                "Rules": [
                    {
                        "ApplyServerSideEncryptionByDefault": {
                            "SSEAlgorithm": "AES256"
                        }
                    }
                ]
            }
        },
        {"Bucket": "safe-bucket"},
    )
    stubber.add_response(
        "get_bucket_policy_status",
        {"PolicyStatus": {"IsPublic": False}},
        {"Bucket": "safe-bucket"},
    )
    with stubber:
        assert audit_s3(client) == []


def test_s3_uses_bucket_home_region_client():
    base_client = make_s3()
    regional_client = make_s3("us-west-2")
    base_stubber = Stubber(base_client)
    region_stubber = Stubber(regional_client)
    base_stubber.add_response(
        "list_buckets", {"Buckets": [{"Name": "west-bucket"}]}
    )
    base_stubber.add_response(
        "get_bucket_location",
        {"LocationConstraint": "us-west-2"},
        {"Bucket": "west-bucket"},
    )
    region_stubber.add_response(
        "get_public_access_block",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            }
        },
        {"Bucket": "west-bucket"},
    )
    region_stubber.add_response(
        "get_bucket_encryption",
        {
            "ServerSideEncryptionConfiguration": {
                "Rules": [
                    {
                        "ApplyServerSideEncryptionByDefault": {
                            "SSEAlgorithm": "aws:kms"
                        }
                    }
                ]
            }
        },
        {"Bucket": "west-bucket"},
    )
    region_stubber.add_response(
        "get_bucket_policy_status",
        {"PolicyStatus": {"IsPublic": False}},
        {"Bucket": "west-bucket"},
    )
    with base_stubber, region_stubber:
        findings = audit_s3(
            base_client, client_factory=lambda region: regional_client
        )
    assert findings == []


def test_s3_flags_public_bucket_policy():
    client = make_s3()
    stubber = Stubber(client)
    stubber.add_response(
        "list_buckets", {"Buckets": [{"Name": "public-bucket"}]}
    )
    stubber.add_response(
        "get_bucket_location", {}, {"Bucket": "public-bucket"}
    )
    stubber.add_response(
        "get_public_access_block",
        {
            "PublicAccessBlockConfiguration": {
                "BlockPublicAcls": True,
                "IgnorePublicAcls": True,
                "BlockPublicPolicy": True,
                "RestrictPublicBuckets": True,
            }
        },
        {"Bucket": "public-bucket"},
    )
    stubber.add_response(
        "get_bucket_encryption",
        {
            "ServerSideEncryptionConfiguration": {
                "Rules": [
                    {
                        "ApplyServerSideEncryptionByDefault": {
                            "SSEAlgorithm": "AES256"
                        }
                    }
                ]
            }
        },
        {"Bucket": "public-bucket"},
    )
    stubber.add_response(
        "get_bucket_policy_status",
        {"PolicyStatus": {"IsPublic": True}},
        {"Bucket": "public-bucket"},
    )
    with stubber:
        findings = audit_s3(client)
    assert len(findings) == 1
    assert findings[0]["check"] == "S3_PUBLIC_BUCKET_POLICY"
    assert findings[0]["severity"] == "CRITICAL"
