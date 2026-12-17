import boto3
from botocore.stub import Stubber

from src.aws_audit.common import collect_items, is_public_cidr


def test_collect_items_follows_multiple_paginator_pages():
    client = boto3.client(
        "iam",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    stubber = Stubber(client)
    stubber.add_response(
        "list_users",
        {
            "Users": [
                {
                    "Path": "/",
                    "UserName": "first",
                    "UserId": "AIDA1111111111111111",
                    "Arn": "arn:aws:iam::123456789012:user/first",
                    "CreateDate": "2024-01-01T00:00:00Z",
                }
            ],
            "IsTruncated": True,
            "Marker": "page-two",
        },
    )
    stubber.add_response(
        "list_users",
        {
            "Users": [
                {
                    "Path": "/",
                    "UserName": "second",
                    "UserId": "AIDA2222222222222222",
                    "Arn": "arn:aws:iam::123456789012:user/second",
                    "CreateDate": "2024-01-01T00:00:00Z",
                }
            ],
            "IsTruncated": False,
        },
        {"Marker": "page-two"},
    )
    with stubber:
        users = collect_items(client, "list_users", "Users")
    assert [user["UserName"] for user in users] == ["first", "second"]


def test_is_public_cidr_detects_world_open_ipv4_and_ipv6():
    assert is_public_cidr({"CidrIp": "0.0.0.0/0"})
    assert is_public_cidr({"CidrIpv6": "::/0"})
    assert not is_public_cidr({"CidrIp": "10.0.0.0/8"})
