"""CLI entry point for the read-only AWS security audit."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError, NoCredentialsError

from src.aws_audit.runner import AUDITORS, run_audit


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run read-only AWS security checks."
    )
    parser.add_argument(
        "--region", default=os.getenv("AWS_DEFAULT_REGION", "us-east-1")
    )
    parser.add_argument(
        "--profile",
        help=(
            "Optional AWS CLI profile name; never pass credentials as "
            "arguments."
        ),
    )
    parser.add_argument(
        "--regions",
        default="",
        help=(
            "Comma-separated regions for EC2/RDS/Lambda checks "
            "(default: --region only)."
        ),
    )
    parser.add_argument(
        "--services",
        default="s3,iam,ec2,rds,lambda",
        help="Comma-separated service names.",
    )
    parser.add_argument("--unused-after-days", type=int, default=90)
    parser.add_argument(
        "--max-key-age-days",
        type=int,
        default=90,
        help="Flag active access keys older than this (0 disables).",
    )
    parser.add_argument("--output", default="reports/aws-security-audit.json")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    services = [
        value.strip().lower()
        for value in args.services.split(",")
        if value.strip()
    ]
    unknown = sorted(set(services) - set(AUDITORS))
    if unknown:
        raise SystemExit(f"Unsupported service(s): {', '.join(unknown)}")
    if args.unused_after_days < 1:
        raise SystemExit("--unused-after-days must be at least 1")

    try:
        session = boto3.Session(
            profile_name=args.profile, region_name=args.region
        )
        report = run_audit(
            session,
            region=args.region,
            services=services,
            regions=[
                value.strip() for value in args.regions.split(",")
                if value.strip()
            ],
            unused_after_days=args.unused_after_days,
            max_key_age_days=args.max_key_age_days or None,
        )
    except NoCredentialsError:
        raise SystemExit(
            "No AWS credentials found. Authenticate with the approved AWS "
            "CLI profile first."
        )
    except (ClientError, BotoCoreError) as error:
        raise SystemExit(f"AWS audit could not start: {type(error).__name__}")

    output_path = Path(args.output)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(report, indent=2, default=str), encoding="utf-8"
    )
    print(json.dumps(report["summary"], indent=2))
    print(f"Report saved to: {output_path}")
    return 2 if report["summary"]["errors"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
