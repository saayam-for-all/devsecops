"""Create the QuickSight data source and datasets for the audit tables.

QuickSight is a paid, account-level service, so this script does nothing
unless ``--apply`` is given. Without it, it prints the exact requests it
would send. Prerequisites (see analytics/quicksight/README.md):

1. A QuickSight subscription exists in the account (cost approved).
2. QuickSight's service role can use Athena and read the report bucket.
3. The SAM stack is deployed (tables and Athena workgroup exist).

Example (PowerShell or bash):

    python analytics/quicksight/setup_quicksight.py \
        --profile saayam-audit --region us-east-1 \
        --workgroup security-audit-stack-security-audit \
        --database security_audit_findings_db \
        --principal-arn arn:aws:quicksight:us-east-1:<acct>:user/default/<u>

Datasets use DIRECT_QUERY, so no SPICE capacity is consumed.
"""

from __future__ import annotations

import argparse
import json
from typing import Any

DATA_SOURCE_ID = "security-audit-athena"
FINDINGS_DATASET_ID = "security-audit-findings"
RUNS_DATASET_ID = "security-audit-runs"

DATA_SOURCE_ACTIONS = [
    "quicksight:DescribeDataSource",
    "quicksight:DescribeDataSourcePermissions",
    "quicksight:PassDataSource",
    "quicksight:UpdateDataSource",
    "quicksight:UpdateDataSourcePermissions",
    "quicksight:DeleteDataSource",
]
DATASET_ACTIONS = [
    "quicksight:DescribeDataSet",
    "quicksight:DescribeDataSetPermissions",
    "quicksight:PassDataSet",
    "quicksight:DescribeIngestion",
    "quicksight:ListIngestions",
    "quicksight:UpdateDataSet",
    "quicksight:UpdateDataSetPermissions",
    "quicksight:DeleteDataSet",
    "quicksight:CreateIngestion",
    "quicksight:CancelIngestion",
]

FINDINGS_COLUMNS = [
    ("dt", "STRING"),
    ("run_id", "STRING"),
    ("generated_at", "STRING"),
    ("account_id", "STRING"),
    ("region", "STRING"),
    ("finding_id", "STRING"),
    ("service", "STRING"),
    ("resource", "STRING"),
    ("check", "STRING"),
    ("severity", "STRING"),
    ("status", "STRING"),
    ("message", "STRING"),
]
RUNS_COLUMNS = [
    ("dt", "STRING"),
    ("run_id", "STRING"),
    ("regions_scanned", "STRING"),
    ("services_audited", "STRING"),
    ("total_findings", "INTEGER"),
    ("critical", "INTEGER"),
    ("high", "INTEGER"),
    ("medium", "INTEGER"),
    ("low", "INTEGER"),
    ("errors", "INTEGER"),
]


def findings_sql(database: str, table_prefix: str, days: int) -> str:
    """Last ``days`` days of findings; filtering on dt limits Athena scans."""
    columns = ", ".join(f'"{name}"' for name, _ in FINDINGS_COLUMNS)
    return (
        f'SELECT {columns} FROM "{database}"."{table_prefix}findings" '
        f"WHERE dt >= date_format(current_date - interval '{days}' day, "
        "'%Y-%m-%d')"
    )


def runs_sql(database: str, table_prefix: str, days: int) -> str:
    columns = ", ".join(f'"{name}"' for name, _ in RUNS_COLUMNS)
    return (
        f'SELECT {columns} FROM "{database}"."{table_prefix}runs" '
        f"WHERE dt >= date_format(current_date - interval '{days}' day, "
        "'%Y-%m-%d')"
    )


def build_requests(
    *,
    account_id: str,
    region: str,
    workgroup: str,
    database: str,
    principal_arn: str,
    table_prefix: str = "security_audit_",
    days: int = 90,
) -> dict[str, dict[str, Any]]:
    """Return the CreateDataSource and CreateDataSet request bodies."""
    data_source_arn = (
        f"arn:aws:quicksight:{region}:{account_id}:datasource/{DATA_SOURCE_ID}"
    )
    data_source = {
        "AwsAccountId": account_id,
        "DataSourceId": DATA_SOURCE_ID,
        "Name": "Security audit (Athena)",
        "Type": "ATHENA",
        "DataSourceParameters": {
            "AthenaParameters": {"WorkGroup": workgroup}
        },
        "SslProperties": {"DisableSsl": False},
        "Permissions": [
            {"Principal": principal_arn, "Actions": DATA_SOURCE_ACTIONS}
        ],
    }

    def dataset(dataset_id, name, sql, columns):
        return {
            "AwsAccountId": account_id,
            "DataSetId": dataset_id,
            "Name": name,
            "ImportMode": "DIRECT_QUERY",
            "PhysicalTableMap": {
                "audit": {
                    "CustomSql": {
                        "DataSourceArn": data_source_arn,
                        "Name": name,
                        "SqlQuery": sql,
                        "Columns": [
                            {"Name": column, "Type": kind}
                            for column, kind in columns
                        ],
                    }
                }
            },
            "Permissions": [
                {"Principal": principal_arn, "Actions": DATASET_ACTIONS}
            ],
        }

    return {
        "data_source": data_source,
        "findings_dataset": dataset(
            FINDINGS_DATASET_ID,
            "Security audit findings",
            findings_sql(database, table_prefix, days),
            FINDINGS_COLUMNS,
        ),
        "runs_dataset": dataset(
            RUNS_DATASET_ID,
            "Security audit runs",
            runs_sql(database, table_prefix, days),
            RUNS_COLUMNS,
        ),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile")
    parser.add_argument("--region", default="us-east-1")
    parser.add_argument("--workgroup", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--table-prefix", default="security_audit_")
    parser.add_argument("--principal-arn", required=True)
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually create the resources (QuickSight is billed).",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    import boto3  # Imported here so --help works without boto3.

    session = boto3.Session(profile_name=args.profile, region_name=args.region)
    account_id = session.client("sts").get_caller_identity()["Account"]
    requests = build_requests(
        account_id=account_id,
        region=args.region,
        workgroup=args.workgroup,
        database=args.database,
        principal_arn=args.principal_arn,
        table_prefix=args.table_prefix,
        days=args.days,
    )
    if not args.apply:
        print(json.dumps(requests, indent=2))
        print("\nDry run only. Re-run with --apply after cost approval.")
        return 0

    quicksight = session.client("quicksight", region_name=args.region)
    quicksight.create_data_source(**requests["data_source"])
    quicksight.create_data_set(**requests["findings_dataset"])
    quicksight.create_data_set(**requests["runs_dataset"])
    print("Created data source and datasets. Build the dashboard next.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
