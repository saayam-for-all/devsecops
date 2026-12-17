import boto3
from botocore.stub import Stubber

from src.aws_audit.ec2 import audit_ebs

UNENCRYPTED_FILTER = {"Filters": [{"Name": "encrypted", "Values": ["false"]}]}


def make_ec2():
    return boto3.client(
        "ec2",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def test_ebs_flags_default_encryption_off_and_unencrypted_volume():
    client = make_ec2()
    stubber = Stubber(client)
    stubber.add_response(
        "get_ebs_encryption_by_default", {"EbsEncryptionByDefault": False}
    )
    stubber.add_response(
        "describe_volumes",
        {
            "Volumes": [
                {
                    "VolumeId": "vol-0123456789abcdef0",
                    "Encrypted": False,
                    "Size": 8,
                    "Attachments": [{"InstanceId": "i-0123456789abcdef0"}],
                }
            ]
        },
        UNENCRYPTED_FILTER,
    )
    with stubber:
        findings = audit_ebs(client)
    assert [item["check"] for item in findings] == [
        "EC2_EBS_DEFAULT_ENCRYPTION_DISABLED",
        "EC2_EBS_VOLUME_UNENCRYPTED",
    ]
    assert findings[0]["resource"] == "ebs-default-encryption:us-east-1"
    assert findings[1]["evidence"]["attached_instances"] == [
        "i-0123456789abcdef0"
    ]


def test_ebs_compliant_region_returns_no_findings():
    client = make_ec2()
    stubber = Stubber(client)
    stubber.add_response(
        "get_ebs_encryption_by_default", {"EbsEncryptionByDefault": True}
    )
    stubber.add_response(
        "describe_volumes", {"Volumes": []}, UNENCRYPTED_FILTER
    )
    with stubber:
        assert audit_ebs(client) == []


def test_ebs_api_error_is_reported_not_raised():
    client = make_ec2()
    stubber = Stubber(client)
    stubber.add_client_error(
        "get_ebs_encryption_by_default",
        service_error_code="UnauthorizedOperation",
        http_status_code=403,
    )
    stubber.add_response(
        "describe_volumes", {"Volumes": []}, UNENCRYPTED_FILTER
    )
    with stubber:
        findings = audit_ebs(client)
    assert len(findings) == 1
    assert findings[0]["status"] == "ERROR"
