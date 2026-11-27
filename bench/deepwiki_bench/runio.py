"""Run-directory artifacts and deterministic serialization."""

from __future__ import annotations

import csv
import hashlib
import html
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import RunSpec


def utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def slugify(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", value.strip()).strip("-._")
    return slug.lower() or "run"


def create_run_dir(
    root: str | Path,
    *,
    recipe: str,
    repository: str | Path,
    name: str | None = None,
) -> Path:
    root_path = Path(root)
    base = f"{utc_stamp()}-{slugify(recipe)}-{slugify(Path(repository).name)}"
    if name:
        base = f"{base}-{slugify(name)}"
    candidate = root_path / base
    counter = 2
    while candidate.exists():
        candidate = root_path / f"{base}-{counter}"
        counter += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate


def write_json(path: str | Path, value: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False) + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)
    return target


def write_jsonl(path: str | Path, records: Iterable[Any]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
        for record in records
    ]
    target.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return target


def write_csv(path: str | Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({column: row.get(column, "") for column in columns})
    return target


def artifact_ref(run_dir: Path, path: Path) -> dict[str, Any]:
    data = path.read_bytes()
    return {
        "name": path.name,
        "path": path.relative_to(run_dir).as_posix(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
    }


def write_config_snapshot(run_dir: Path, spec: RunSpec) -> Path:
    def value(item: Any) -> str:
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, (int, float)):
            return str(item)
        if item is None:
            return '""'
        return json.dumps(str(item), ensure_ascii=False)

    lines = [
        "# Resolved configuration snapshot. Secrets are never written.",
        "[bench]",
        f"repo = {value(spec.repository)}",
        f"recipe = {value(spec.evaluator)}",
        f"chunker = {value(spec.chunker)}",
        "",
        "[chunking]",
        f"budget = {spec.budget}",
        f"word_budget = {spec.word_budget}",
        f"word_overlap = {spec.word_overlap}",
        "",
        "[corpus]",
        f"extensions = {list(spec.parameters.get('extensions', ['.rs'])) if not isinstance(spec.parameters.get('extensions'), str) else [spec.parameters.get('extensions')]}",
        f"exclude = {list(spec.parameters.get('exclude', []))}",
        f"stride = {spec.stride}",
        *(
            [f"max_files = {int(spec.parameters['max_files'])}"]
            if spec.parameters.get("max_files") is not None
            else []
        ),
        "",
        "[queries]",
        f"path = {value(spec.questions)}",
        f"k = {list(spec.k_values)}",
        "",
        "[retrieval]",
        f"top_k = {spec.top_k}",
        "",
        "[embedding]",
        f"provider = {value(spec.provider)}",
        f"model = {value(spec.model)}",
        f"dimensions = {value(spec.parameters.get('dimensions'))}",
        "",
        "[output]",
        f"report = {'true' if spec.report else 'false'}",
        "",
    ]
    target = run_dir / "config.toml"
    target.write_text("\n".join(lines), encoding="utf-8")
    return target


def write_report(
    run_dir: Path,
    *,
    manifest: Mapping[str, Any],
    metrics: Mapping[str, float],
    intervals: Mapping[str, Sequence[float]],
    per_query: Mapping[str, Mapping[str, float]],
    query_text: Mapping[str, str],
    out_path: Path | None = None,
) -> Path:
    metric_rows = []
    for name in sorted(metrics):
        low, high = intervals.get(name, (0.0, 0.0))
        metric_rows.append(
            "<tr>"
            f"<td>{html.escape(name)}</td>"
            f"<td>{metrics[name]:.4f}</td>"
            f"<td>{low:.4f} – {high:.4f}</td>"
            "</tr>"
        )

    first_metric = next(iter(metrics), None)
    rows = []
    for query_id in sorted(per_query):
        values = per_query[query_id]
        score = values.get(first_metric, 0.0) if first_metric else 0.0
        state = "hit" if score >= 0.5 else "miss"
        rows.append(
            "<tr>"
            f"<td>{html.escape(query_id)}</td>"
            f"<td class=\"{state}\">{state}</td>"
            f"<td>{html.escape(query_text.get(query_id, ''))}</td>"
            "</tr>"
        )

    repo = manifest.get("repo", {})
    provider = manifest.get("provider", {})
    usage = manifest.get("usage", {})
    document = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DeepWiki Bench · {html.escape(str(manifest.get("run_id", "run")))}</title>
<style>
:root {{ color-scheme: dark; --bg:#0b1220; --panel:#111b2e; --text:#e6edf7; --muted:#8fa3bf; --accent:#53c7f0; --ok:#55d68a; --bad:#ff7b7b; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; background:var(--bg); color:var(--text); font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif; }}
main {{ max-width:1040px; margin:0 auto; padding:40px 24px 80px; }}
h1 {{ font-size:26px; margin:0 0 4px; }}
.sub {{ color:var(--muted); margin-bottom:28px; }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:12px; margin:24px 0; }}
.card {{ background:var(--panel); border:1px solid #22314a; border-radius:12px; padding:16px; }}
.card .label {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.08em; }}
.card .value {{ font-size:24px; font-weight:650; margin-top:6px; }}
table {{ width:100%; border-collapse:collapse; background:var(--panel); border-radius:12px; overflow:hidden; }}
th,td {{ text-align:left; padding:10px 12px; border-bottom:1px solid #22314a; }}
th {{ color:var(--muted); font-size:12px; text-transform:uppercase; letter-spacing:.06em; }}
tr:last-child td {{ border-bottom:0; }}
.hit {{ color:var(--ok); }} .miss {{ color:var(--bad); }}
.meta {{ color:var(--muted); font-size:13px; margin:6px 0 24px; }}
code {{ color:var(--accent); }}
</style>
</head>
<body>
<main>
<h1>DeepWiki Bench</h1>
<div class="sub">{html.escape(str(manifest.get("run_id", "")))}</div>
<div class="meta">
{html.escape(str(repo.get("path", "")))} · {repo.get("files", 0)} files ·
{manifest.get("chunking", {}).get("chunks", 0)} chunks ·
{provider.get("name", "")}/{provider.get("model", "")} ·
{manifest.get("queries", {}).get("count", 0)} queries
</div>
<div class="grid">
<div class="card"><div class="label">Metrics</div><div class="value">{len(metrics)}</div></div>
<div class="card"><div class="label">Tokens</div><div class="value">{int(usage.get("input_tokens", 0)):,}</div></div>
<div class="card"><div class="label">Cost</div><div class="value">${float(usage.get("cost_usd", 0.0)):.4f}</div></div>
<div class="card"><div class="label">Status</div><div class="value">{html.escape(str(manifest.get("status", "")))}</div></div>
</div>
<h2>Metrics</h2>
<table><thead><tr><th>Metric</th><th>Value</th><th>95% CI</th></tr></thead>
<tbody>{''.join(metric_rows)}</tbody></table>
<h2>Queries</h2>
<table><thead><tr><th>Query</th><th>Result</th><th>Text</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table>
</main>
</body>
</html>
"""
    target = Path(out_path) if out_path is not None else run_dir / "report.html"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(document, encoding="utf-8")
    return target


def load_manifest(run: str | Path) -> dict[str, Any]:
    path = Path(run)
    if path.is_dir():
        path = path / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_run_artifact(run_dir: str | Path, name: str) -> Path:
    """Locate ``name`` in ``run_dir`` or walk ``parent_run_id`` ancestors."""
    current = Path(run_dir)
    visited: set[Path] = set()
    while True:
        resolved = current.resolve()
        if resolved in visited:
            raise ValueError(f"cycle detected in parent_run_id chain at {current}")
        visited.add(resolved)

        candidate = current / name
        if candidate.is_file():
            return candidate

        manifest_path = current / "manifest.json"
        if not manifest_path.is_file():
            break
        try:
            manifest = load_manifest(manifest_path)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"malformed parent manifest at {manifest_path}: {exc}"
            ) from exc
        if not isinstance(manifest, dict):
            raise ValueError(
                f"malformed parent manifest at {manifest_path}: expected JSON object"
            )

        parent_id = manifest.get("parent_run_id")
        if not isinstance(parent_id, str) or not parent_id:
            break
        parent_path = Path(parent_id)
        current = (
            parent_path if parent_path.is_dir() else current.parent / parent_id
        )

    raise ValueError(
        f"missing required artifact {name!r} in {run_dir} or its parent runs"
    )


def list_run_dirs(root: str | Path) -> list[Path]:
    runs_root = Path(root)
    if not runs_root.exists():
        return []
    return sorted(
        [path for path in runs_root.iterdir() if path.is_dir() and (path / "manifest.json").exists()],
        key=lambda path: path.name,
        reverse=True,
    )
