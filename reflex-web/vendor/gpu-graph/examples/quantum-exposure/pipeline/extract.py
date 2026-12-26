# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "google-cloud-bigquery>=3.25",
#   "google-cloud-bigquery-storage>=2.25",
#   "pyarrow>=17",
# ]
# ///
"""Pull the npm and PyPI package graph out of the deps.dev BigQuery dataset.

Runs the four SQL files in ./sql inside a scratch dataset in your own Google
Cloud project (tables expire after seven days), then downloads two Parquet
files through the BigQuery Storage API:

    nodes.parquet   id, system, name, version, deprecated, description
    edges.parquet   src, dst    (src depends on dst, both node ids)

Usage:

    uv run extract.py --project my-gcp-project --out ../data/raw

The queries scan one weekly snapshot of three deps.dev tables, about 60 GB,
which is inside BigQuery's monthly free query allowance for most projects.
deps.dev data is CC-BY 4.0, (c) Google LLC. See ../DATA_LICENSE.md.
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

import pyarrow.parquet as pq
from google.api_core.exceptions import NotFound
from google.cloud import bigquery

SQL_DIR = Path(__file__).parent / "sql"
TABLE_OF = {
    "01_latest.sql": "latest",
    "02_edges.sql": "edges",
    "03_nodes.sql": "nodes",
    "04_edge_ids.sql": "edge_ids",
}
SQL_FILES = tuple(TABLE_OF)
PUBLIC_PARTITIONS = (
    "SELECT MAX(partition_id) AS partition_id "
    "FROM `bigquery-public-data.deps_dev_v1.INFORMATION_SCHEMA.PARTITIONS` "
    "WHERE table_name IN ('PackageVersions', 'NPMRequirements', 'PyPIRequirements') "
    "AND partition_id != '__NULL__' "
    "GROUP BY table_name"
)
TABLE_EXPIRATION_MS = 7 * 24 * 3600 * 1000


def newest_common_snapshot(client: bigquery.Client) -> str:
    """The newest weekly snapshot that all three source tables have."""
    rows = list(client.query(PUBLIC_PARTITIONS).result())
    if len(rows) != 3:
        raise RuntimeError(f"expected 3 deps.dev tables, saw partitions for {len(rows)}")
    newest = min(row["partition_id"] for row in rows)
    return dt.datetime.strptime(newest, "%Y%m%d").strftime("%Y-%m-%d")


def ensure_dataset(client: bigquery.Client, dataset_id: str) -> None:
    try:
        client.get_dataset(dataset_id)
    except NotFound:
        dataset = bigquery.Dataset(dataset_id)
        dataset.location = "US"
        dataset.default_table_expiration_ms = TABLE_EXPIRATION_MS
        dataset.description = "Scratch tables for the gpu-graph quantum-exposure example."
        client.create_dataset(dataset)
        print(f"created dataset {dataset_id}", file=sys.stderr)


def run_sql(client: bigquery.Client, dataset_id: str, snapshot: str) -> None:
    for name in SQL_FILES:
        sql = (SQL_DIR / name).read_text().format(dataset=dataset_id, snapshot=snapshot)
        started = time.monotonic()
        job = client.query(sql)
        job.result()
        scanned = (job.total_bytes_processed or 0) / 1e9
        billed = (job.total_bytes_billed or 0) / 1e9
        table = client.get_table(f"{dataset_id}.{TABLE_OF[name]}")
        print(
            f"{name}: {time.monotonic() - started:6.1f}s, "
            f"{scanned:7.1f} GB processed, {billed:7.1f} GB billed, {table.num_rows:,} rows",
            file=sys.stderr,
        )
        if table.num_rows == 0:
            raise RuntimeError(f"{name} produced an empty table; check the snapshot date {snapshot}")


def download(client: bigquery.Client, table_id: str, path: Path) -> int:
    table = client.get_table(table_id)
    arrow = client.list_rows(table).to_arrow(create_bqstorage_client=True)
    pq.write_table(arrow, path, compression="zstd")
    print(f"{table_id}: {arrow.num_rows:,} rows -> {path}", file=sys.stderr)
    return arrow.num_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--project", required=True, help="Google Cloud project that runs and pays for the queries")
    parser.add_argument("--dataset", default="gpu_graph_quantum", help="scratch dataset name in --project")
    parser.add_argument("--snapshot", help="deps.dev snapshot date YYYY-MM-DD (default: newest)")
    parser.add_argument("--out", type=Path, required=True, help="directory for the Parquet files")
    parser.add_argument("--skip-sql", action="store_true", help="download the scratch tables as they are")
    args = parser.parse_args()

    client = bigquery.Client(project=args.project)
    dataset_id = f"{args.project}.{args.dataset}"
    snapshot = args.snapshot or newest_common_snapshot(client)
    print(f"deps.dev snapshot {snapshot}", file=sys.stderr)
    args.out.mkdir(parents=True, exist_ok=True)
    if not args.skip_sql:
        ensure_dataset(client, dataset_id)
        run_sql(client, dataset_id, snapshot)
    download(client, f"{dataset_id}.nodes", args.out / "nodes.parquet")
    download(client, f"{dataset_id}.edge_ids", args.out / "edges.parquet")
    (args.out / "SNAPSHOT").write_text(snapshot + "\n")


if __name__ == "__main__":
    main()
