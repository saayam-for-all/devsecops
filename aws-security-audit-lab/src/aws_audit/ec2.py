"""Read-only EC2 instance, security-group, and EBS checks."""

from __future__ import annotations

from typing import Any

from botocore.exceptions import BotoCoreError, ClientError

from .common import api_error, collect_items, finding, is_public_cidr

DANGEROUS_TCP_PORTS = {22: "SSH", 3389: "RDP"}
# Data-store ports that should never face the internet directly.
DATABASE_TCP_PORTS = {
    1433: "SQL Server",
    1521: "Oracle",
    3306: "MySQL",
    5432: "PostgreSQL",
    6379: "Redis",
    9200: "Elasticsearch/OpenSearch",
    27017: "MongoDB",
}
# Terminated instances cannot be fixed, so they are not reported.
LIVE_INSTANCE_STATES = ["pending", "running", "stopping", "stopped"]


def _range_includes_port(permission: dict[str, Any], port: int) -> bool:
    start, end = permission.get("FromPort"), permission.get("ToPort")
    return start is not None and end is not None and start <= port <= end


def _imds_findings(instance: dict[str, Any]) -> list[dict[str, Any]]:
    instance_id = instance.get("InstanceId", "unknown-instance")
    metadata = instance.get("MetadataOptions", {})
    if (
        metadata.get("HttpEndpoint") == "disabled"
        or metadata.get("HttpTokens") == "required"
    ):
        return []
    return [
        finding(
            service="ec2",
            resource=instance_id,
            check="EC2_IMDSV2_REQUIRED",
            severity="MEDIUM",
            status="NON_COMPLIANT",
            message=(
                "The instance metadata endpoint does not require IMDSv2 "
                "tokens."
            ),
            recommendation=(
                "After compatibility testing, require IMDSv2 tokens for the "
                "instance metadata service."
            ),
            evidence={
                "http_tokens": metadata.get("HttpTokens"),
                "http_endpoint": metadata.get("HttpEndpoint"),
            },
        )
    ]


def _security_group_findings(group: dict[str, Any]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    group_id = group.get("GroupId", "unknown-security-group")
    for permission in group.get("IpPermissions", []):
        ipv4_open = any(
            is_public_cidr(item) for item in permission.get("IpRanges", [])
        )
        ipv6_open = any(
            is_public_cidr(item) for item in permission.get("Ipv6Ranges", [])
        )
        if not (ipv4_open or ipv6_open):
            continue
        open_sources = (["0.0.0.0/0"] if ipv4_open else []) + (
            ["::/0"] if ipv6_open else []
        )
        protocol = permission.get("IpProtocol")
        if protocol == "-1":
            findings.append(
                finding(
                    service="ec2",
                    resource=group_id,
                    check="EC2_SECURITY_GROUP_ALL_TRAFFIC_OPEN",
                    severity="CRITICAL",
                    status="NON_COMPLIANT",
                    message=(
                        "A security group permits all inbound traffic from "
                        "the public internet."
                    ),
                    recommendation=(
                        "Restrict inbound traffic to the specific required "
                        "ports and trusted source IP ranges."
                    ),
                    evidence={
                        "open_sources": open_sources,
                        "protocol": protocol,
                    },
                )
            )
            continue
        for port, service_name in DANGEROUS_TCP_PORTS.items():
            if protocol in {"tcp", "6"} and _range_includes_port(
                permission, port
            ):
                findings.append(
                    finding(
                        service="ec2",
                        resource=group_id,
                        check=f"EC2_PUBLIC_{service_name}_PORT",
                        severity="HIGH",
                        status="NON_COMPLIANT",
                        message=(
                            f"The security group exposes {service_name} "
                            f"(TCP {port}) to the public internet."
                        ),
                        recommendation=(
                            "Limit this management port to approved VPN, "
                            "bastion, or trusted administrator IP ranges."
                        ),
                        evidence={
                            "open_sources": open_sources,
                            "from_port": permission.get("FromPort"),
                            "to_port": permission.get("ToPort"),
                        },
                    )
                )
        exposed_databases = sorted(
            f"{name} ({port})"
            for port, name in DATABASE_TCP_PORTS.items()
            if protocol in {"tcp", "6"}
            and _range_includes_port(permission, port)
        )
        if exposed_databases:
            # One finding per rule, even if a wide range covers many ports.
            findings.append(
                finding(
                    service="ec2",
                    resource=group_id,
                    check="EC2_PUBLIC_DATABASE_PORT",
                    severity="HIGH",
                    status="NON_COMPLIANT",
                    message=(
                        "The security group exposes database ports to the "
                        "public internet: " + ", ".join(exposed_databases)
                    ),
                    recommendation=(
                        "Allow database ports only from application security "
                        "groups or private CIDR ranges."
                    ),
                    evidence={
                        "open_sources": open_sources,
                        "from_port": permission.get("FromPort"),
                        "to_port": permission.get("ToPort"),
                        "database_ports": exposed_databases,
                    },
                )
            )
    return findings


def audit_ec2(ec2_client: Any) -> list[dict[str, Any]]:
    """Flag instances not requiring IMDSv2 and public SSH/RDP/all rules."""
    findings: list[dict[str, Any]] = []
    try:
        pages = list(
            ec2_client.get_paginator("describe_instances").paginate(
                Filters=[
                    {
                        "Name": "instance-state-name",
                        "Values": LIVE_INSTANCE_STATES,
                    }
                ]
            )
        )
    except (ClientError, BotoCoreError) as error:
        return [api_error("ec2", "DescribeInstances", error)]

    for page in pages:
        for reservation in page.get("Reservations", []):
            for instance in reservation.get("Instances", []):
                findings.extend(_imds_findings(instance))

    try:
        groups = collect_items(
            ec2_client, "describe_security_groups", "SecurityGroups"
        )
    except (ClientError, BotoCoreError) as error:
        findings.append(api_error("ec2", "DescribeSecurityGroups", error))
        return findings

    for group in groups:
        findings.extend(_security_group_findings(group))
    return findings


def audit_ebs(ec2_client: Any) -> list[dict[str, Any]]:
    """Flag disabled EBS encryption-by-default and unencrypted volumes."""
    findings: list[dict[str, Any]] = []
    region = getattr(getattr(ec2_client, "meta", None), "region_name", None)

    try:
        enabled = ec2_client.get_ebs_encryption_by_default().get(
            "EbsEncryptionByDefault"
        )
    except (ClientError, BotoCoreError) as error:
        findings.append(api_error("ec2", "GetEbsEncryptionByDefault", error))
    else:
        if enabled is not True:
            findings.append(
                finding(
                    service="ec2",
                    resource=f"ebs-default-encryption:{region}",
                    check="EC2_EBS_DEFAULT_ENCRYPTION_DISABLED",
                    severity="MEDIUM",
                    status="NON_COMPLIANT",
                    message=(
                        "EBS encryption by default is not enabled in this "
                        "region."
                    ),
                    recommendation=(
                        "Enable EBS encryption by default so new volumes and "
                        "snapshot copies are encrypted."
                    ),
                    evidence={"ebs_encryption_by_default": enabled},
                )
            )

    try:
        volumes = collect_items(
            ec2_client,
            "describe_volumes",
            "Volumes",
            Filters=[{"Name": "encrypted", "Values": ["false"]}],
        )
    except (ClientError, BotoCoreError) as error:
        findings.append(api_error("ec2", "DescribeVolumes", error))
        return findings

    for volume in volumes:
        if volume.get("Encrypted") is True:
            continue
        attached = [
            item.get("InstanceId")
            for item in volume.get("Attachments", [])
            if item.get("InstanceId")
        ]
        findings.append(
            finding(
                service="ec2",
                resource=volume.get("VolumeId", "unknown-volume"),
                check="EC2_EBS_VOLUME_UNENCRYPTED",
                severity="HIGH",
                status="NON_COMPLIANT",
                message="The EBS volume is not encrypted.",
                recommendation=(
                    "Plan an approved snapshot, encrypted copy, and volume "
                    "replacement; encryption cannot be toggled in place."
                ),
                evidence={
                    "attached_instances": attached,
                    "size_gib": volume.get("Size"),
                },
            )
        )
    return findings
