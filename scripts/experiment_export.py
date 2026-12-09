"""Convert run artifacts into canonical experiment bundles.

Usage:
    experiment_export.py eval30  ARTIFACT.json --experiment NAME --arm NAME --out BUNDLE.json
    experiment_export.py chunk-ab ARTIFACT.json --experiment NAME --arm v13|flash --out BUNDLE.json
    experiment_export.py next-run ARTIFACT.json --experiment NAME --arm a|b --out BUNDLE.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def load(path: Path) -> dict | list:
    text = path.read_text(encoding="utf-8")
    starts = [index for index in (text.find("{"), text.find("[")) if index >= 0]
    if not starts:
        raise SystemExit(f"{path}: no JSON found")
    return json.loads(text[min(starts):])


def bundle(experiment: str, arm: str, config: dict, queries: list[dict], commit: str | None) -> dict:
    return {
        "experiment": {"name": experiment, "git_commit": commit},
        "arm": {"name": arm, "config": config},
        "queries": queries,
    }


def export_eval30(path: Path, experiment: str, arm: str, commit: str | None) -> dict:
    rows = load(path)
    queries = [
        {
            "text": row["question"],
            "results": {
                "vector_rank": row.get("vector"),
                "rerank_rank": row.get("rerank"),
            },
        }
        for row in rows
    ]
    return bundle(experiment, arm, {"reranker": arm, "source": path.name}, queries, commit)


def export_chunk_ab(path: Path, experiment: str, arm: str, commit: str | None) -> dict:
    rows = load(path)
    field = {"v13": "v13", "flash": "flash"}[arm]
    queries = [
        {
            "text": row["query"],
            "results": {
                "vector_rank": row.get("vector"),
                "rerank_rank": row.get(field),
                "metric": row.get("rho"),
            },
        }
        for row in rows
    ]
    return bundle(experiment, arm, {"reranker": field, "source": path.name}, queries, commit)


def export_next_run(path: Path, experiment: str, arm: str, commit: str | None) -> dict:
    payload = load(path)
    field = {"a": "rank_a", "b": "rank_b"}[arm]
    rows = payload.get("rerank") or []
    queries = [
        {
            "text": row["question"],
            "results": {
                "vector_rank": row.get("vector"),
                "rerank_rank": row.get(field),
                "metric": row.get("spearman"),
            },
        }
        for row in rows
    ]
    return bundle(experiment, arm, {"reranker": field, "source": path.name}, queries, commit)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="kind", required=True)

    for kind in ("eval30", "chunk-ab", "next-run"):
        child = sub.add_parser(kind)
        child.add_argument("artifact", type=Path)
        child.add_argument("--experiment", required=True)
        child.add_argument("--arm", required=True)
        child.add_argument("--out", required=True, type=Path)
        child.add_argument("--git-commit")

    args = parser.parse_args()
    exporter = {
        "eval30": export_eval30,
        "chunk-ab": export_chunk_ab,
        "next-run": export_next_run,
    }[args.kind]
    payload = exporter(args.artifact, args.experiment, args.arm, args.git_commit)
    args.out.write_text(json.dumps(payload, indent=1), encoding="utf-8")
    print(f"wrote {args.out} ({len(payload['queries'])} queries)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
