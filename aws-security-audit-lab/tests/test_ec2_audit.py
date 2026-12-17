from botocore.stub import Stubber
import boto3

from src.aws_audit.ec2 import audit_ec2


def make_ec2():
    return boto3.client(
        "ec2",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )


def test_ec2_flags_imdsv1_and_public_ssh():
    client = make_ec2()
    stubber = Stubber(client)
    stubber.add_response(
        "describe_instances",
        {
            "Reservations": [
                {
                    "Instances": [
                        {
                            "InstanceId": "i-0123456789abcdef0",
                            "MetadataOptions": {
                                "State": "applied",
                                "HttpTokens": "optional",
                                "HttpPutResponseHopLimit": 1,
                                "HttpEndpoint": "enabled",
                            },
                        }
                    ]
                }
            ]
        },
    )
    stubber.add_response(
        "describe_security_groups",
        {
            "SecurityGroups": [
                {
                    "GroupId": "sg-0123456789abcdef0",
                    "IpPermissions": [
                        {
                            "IpProtocol": "tcp",
                            "FromPort": 22,
                            "ToPort": 22,
                            "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
                            "Ipv6Ranges": [],
                            "UserIdGroupPairs": [],
                            "PrefixListIds": [],
                        }
                    ],
                }
            ]
        },
    )
    with stubber:
        findings = audit_ec2(client)
    assert {item["check"] for item in findings} == {
        "EC2_IMDSV2_REQUIRED",
        "EC2_PUBLIC_SSH_PORT",
    }


def test_ec2_flags_public_ipv6_rdp_and_all_traffic():
    client = make_ec2()
    stubber = Stubber(client)
    stubber.add_response("describe_instances", {"Reservations": []})
    stubber.add_response(
        "describe_security_groups",
        {
            "SecurityGroups": [
                {
                    "GroupId": "sg-rdp",
                    "IpPermissions": [
                        {
                            "IpProtocol": "tcp",
                            "FromPort": 3389,
                            "ToPort": 3389,
                            "IpRanges": [],
                            "Ipv6Ranges": [{"CidrIpv6": "::/0"}],
                            "UserIdGroupPairs": [],
                            "PrefixListIds": [],
                        }
                    ],
                },
                {
                    "GroupId": "sg-all",
                    "IpPermissions": [
                        {
                            "IpProtocol": "-1",
                            "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
                            "Ipv6Ranges": [],
                            "UserIdGroupPairs": [],
                            "PrefixListIds": [],
                        }
                    ],
                },
            ]
        },
    )
    with stubber:
        findings = audit_ec2(client)
    assert {item["check"] for item in findings} == {
        "EC2_PUBLIC_RDP_PORT",
        "EC2_SECURITY_GROUP_ALL_TRAFFIC_OPEN",
    }


def test_public_database_ports_reported_once_per_rule():
    from src.aws_audit.ec2 import _security_group_findings

    group = {
        "GroupId": "sg-db",
        "IpPermissions": [
            {
                "IpProtocol": "tcp",
                "FromPort": 5000,
                "ToPort": 6400,
                "IpRanges": [{"CidrIp": "0.0.0.0/0"}],
            },
            {
                "IpProtocol": "tcp",
                "FromPort": 5432,
                "ToPort": 5432,
                "IpRanges": [{"CidrIp": "10.0.0.0/8"}],
            },
        ],
    }
    findings = _security_group_findings(group)
    assert [item["check"] for item in findings] == [
        "EC2_PUBLIC_DATABASE_PORT"
    ]
    assert findings[0]["evidence"]["database_ports"] == [
        "PostgreSQL (5432)",
        "Redis (6379)",
    ]


def test_describe_instances_skips_terminated_instances():
    client = make_ec2()
    stubber = Stubber(client)
    stubber.add_response(
        "describe_instances",
        {"Reservations": []},
        {
            "Filters": [
                {
                    "Name": "instance-state-name",
                    "Values": ["pending", "running", "stopping", "stopped"],
                }
            ]
        },
    )
    stubber.add_response("describe_security_groups", {"SecurityGroups": []})
    with stubber:
        assert audit_ec2(client) == []
    stubber.assert_no_pending_responses()
