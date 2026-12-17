from botocore.stub import Stubber
import boto3

from src.aws_audit.rds import audit_rds


def make_rds():
    return boto3.client(
        "rds",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def test_rds_flags_unencrypted_and_public_database():
    client = make_rds()
    stubber = Stubber(client)
    stubber.add_response(
        "describe_db_instances",
        {
            "DBInstances": [
                {
                    "DBInstanceIdentifier": "demo-db",
                    "StorageEncrypted": False,
                    "PubliclyAccessible": True,
                    "VpcSecurityGroups": [
                        {
                            "VpcSecurityGroupId": "sg-12345678",
                            "Status": "active",
                        }
                    ],
                }
            ]
        },
    )
    with stubber:
        findings = audit_rds(client)
    assert {item["check"] for item in findings} == {
        "RDS_STORAGE_ENCRYPTION",
        "RDS_PUBLICLY_ACCESSIBLE",
    }


def test_rds_compliant_private_encrypted_database_returns_no_findings():
    client = make_rds()
    stubber = Stubber(client)
    stubber.add_response(
        "describe_db_instances",
        {
            "DBInstances": [
                {
                    "DBInstanceIdentifier": "safe-db",
                    "StorageEncrypted": True,
                    "PubliclyAccessible": False,
                    "VpcSecurityGroups": [],
                }
            ]
        },
    )
    with stubber:
        assert audit_rds(client) == []
