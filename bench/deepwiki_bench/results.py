"""Results publishing, indexing, and hierarchy management for deepwiki-bench (ADR 0001)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any, Literal

from pydantic import Field

from . import runio
from .models import BenchModel

SLUG_PATTERN = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
RUN_ID_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{4}Z(?:-r[0-9]+)?$")


class ResultsError(ValueError):
    """Invalid slug, record, duplicate ID, or inconsistent path."""


def validate_slug(value: str, *, field: str) -> str:
    """Validate slug matches lowercase alphanumeric with hyphens, rejecting path traversal."""
    val = value.strip()
    if not val or val in (".", "..") or "/" in val or "\\" in val:
        raise ResultsError(f"Invalid {field} slug: {value!r}. Must not contain path separators or traversals.")
    # Allow underscores for variant config descriptions (e.g. voyage-context-4__pplx-packed5-min0.5)
    normalized = val.replace("__", "-")
    if not SLUG_PATTERN.match(normalized):
        raise ResultsError(f"Invalid {field} slug: {value!r}. Must be lowercase alphanumeric with hyphens.")
    return val


def validate_run_id(value: str) -> str:
    val = value.strip()
    if not RUN_ID_PATTERN.match(val):
        raise ResultsError(f"Invalid run_id: {val!r}. Must match YYYY-MM-DDTHHMMZ(-rN)? format.")
    return val


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


class RepoRef(BenchModel):
    name: str
    relative_path: str
    revision: str | None = None
    dirty: bool | None = None
    tree_digest: str | None = None


class InputStats(BenchModel):
    files: int = 0
    bytes: int = 0
    queries: int = 0
    questions_digest: str | None = None


class CodeRef(BenchModel):
    bench_revision: str | None = None
    bench_dirty: bool | None = None
    code_digest: str = ""
    package_version: str = "0.1.0"
    python_version: str = "3.14.9"


class NodeRecord(BenchModel):
    node_id: str
    kind: str
    metrics: dict[str, float] = Field(default_factory=dict)
    usage: dict[str, Any] = Field(default_factory=dict)


class Headline(BenchModel):
    metric: str
    value: float


class ArtifactRecord(BenchModel):
    retention_mode: str = "local_gitignored"
    artifact_uri: str | None = None
    workflow_manifest_sha256: str = ""
    questions_sha256: str | None = None
    decisions_sha256: str | None = None
    chunks_sha256: str | None = None
    ranked_sha256: str | None = None
    inline_decisions: bool = False


class RunRecord(BenchModel):
    schema_version: int = 1
    run_id: str
    created_at: datetime
    repo: RepoRef
    campaign: str
    experiment: str
    variant: str
    recipe: dict[str, Any] = Field(default_factory=dict)
    input: InputStats = Field(default_factory=InputStats)
    code: CodeRef = Field(default_factory=CodeRef)
    nodes: tuple[NodeRecord, ...] = ()
    headline: Headline | None
    usage: dict[str, Any] = Field(default_factory=dict)
    artifacts: ArtifactRecord
    notes: str | None = None


MetaKind = Literal["root", "repo", "campaign", "experiment", "variant"]


class LevelMeta(BenchModel):
    kind: MetaKind
    title: str
    description: str = ""
    question: str | None = None
    success: str | None = None
    hypothesis: str | None = None
    notes: str | None = None
    policy: tuple[str, ...] = ()


def _read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def load_meta(path: Path, *, kind: MetaKind, fallback_title: str) -> LevelMeta:
    meta_file = path / "meta.json"
    if meta_file.is_file():
        data = _read_json(meta_file)
        return LevelMeta.model_validate(data)
    return LevelMeta(kind=kind, title=fallback_title)


def ensure_meta(path: Path, *, kind: MetaKind, title: str) -> LevelMeta:
    meta_file = path / "meta.json"
    if meta_file.is_file():
        return LevelMeta.model_validate(_read_json(meta_file))
    meta = LevelMeta(kind=kind, title=title)
    path.mkdir(parents=True, exist_ok=True)
    runio.write_json(meta_file, meta.model_dump(mode="json", exclude_none=True))
    return meta


def discover_runs(root: Path) -> tuple[RunRecord, ...]:
    """Discover, validate, and sort all runs under root."""
    if not root.is_dir():
        return ()

    records: list[RunRecord] = []
    seen_ids: set[str] = set()

    for p in root.rglob("run.json"):
        # run directory: repo/campaign/experiment/variant/runs/<run_id>/run.json
        run_dir = p.parent
        run_id = run_dir.name
        validate_run_id(run_id)

        record_data = _read_json(p)
        rec = RunRecord.model_validate(record_data)

        if rec.run_id != run_id:
            raise ResultsError(f"Directory {run_dir} does not match record run_id {rec.run_id}")

        expected_rel = PurePosixPath(rec.repo.name) / rec.campaign / rec.experiment / rec.variant / "runs" / rec.run_id
        actual_rel = PurePosixPath(run_dir.relative_to(root)).as_posix()
        if actual_rel != expected_rel.as_posix():
            raise ResultsError(f"Path mismatch for run {rec.run_id}: expected {expected_rel}, got {actual_rel}")

        composite_key = f"{rec.repo.name}/{rec.campaign}/{rec.experiment}/{rec.variant}/{rec.run_id}"
        if composite_key in seen_ids:
            raise ResultsError(f"Duplicate run ID detected: {composite_key}")
        seen_ids.add(composite_key)

        records.append(rec)

    records.sort(key=lambda r: (r.repo.name, r.campaign, r.experiment, r.variant, r.created_at))
    return tuple(records)


def render_agents(
    *,
    level: str,
    meta: LevelMeta,
    children: Sequence[tuple[str, str]],  # (slug, relative_target_link)
    run: RunRecord | None = None,
) -> str:
    """Prose router for AGENTS.md. STRICTLY NO TABLES, METRICS, OR ARTIFACT PATHS."""
    out: list[str] = [
        f"# {meta.title}",
        "",
    ]
    if meta.description:
        out.append(meta.description)
        out.append("")
    if meta.question:
        out.append(f"Research question: {meta.question}")
        out.append("")
    if meta.hypothesis:
        out.append(f"Hypothesis: {meta.hypothesis}")
        out.append("")
    if meta.notes:
        out.append(meta.notes)
        out.append("")

    if run and run.notes:
        out.append(f"Run notes: {run.notes}")
        out.append("")

    if children:
        out.append(f"{level.capitalize()} navigation:")
        for name, link in sorted(children):
            out.append(f"- [{name}]({link})")
        out.append("")

    out.append("Current structured catalog: [INDEX.md](INDEX.md).")
    return "\n".join(out).strip() + "\n"


def render_index(
    *,
    level: str,
    meta: LevelMeta,
    runs: Sequence[RunRecord],
    sub_levels: Sequence[tuple[str, str, int, str]],  # (name, title, run_count, latest_run)
) -> str:
    """Structured catalog for INDEX.md. Owns tables, metrics, and latest run summaries."""
    out: list[str] = [
        f"# {meta.title} — Catalog",
        "",
    ]
    if meta.description:
        out.append(meta.description)
        out.append("")

    if level != "run" and sub_levels:
        out.extend([
            f"| {level.capitalize()} | Title | Runs | Latest Run |",
            "| :--- | :--- | :--- | :--- |",
        ])
        for name, title, count, latest in sorted(sub_levels):
            out.append(f"| [{name}]({name}/INDEX.md) | {title} | {count} | {latest} |")
        out.append("")

    if runs:
        out.extend([
            "### Runs",
            "",
            "| Run ID | Created | Headline Metric | Value | Cost (USD) | Status |",
            "| :--- | :--- | :--- | :--- | :--- | :--- |",
        ])
        for r in sorted(runs, key=lambda x: x.created_at, reverse=True):
            cost_str = f"${r.usage.get('cost_usd', 0.0):.5f}"
            metric = r.headline.metric if r.headline else "—"
            value = f"{r.headline.value:.4f}" if r.headline else "—"
            out.append(
                f"| [{r.run_id}](runs/{r.run_id}/INDEX.md) | {r.created_at.strftime('%Y-%m-%d %H:%M')} | {metric} | {value} | {cost_str} | Completed |"
            )
        out.append("")

    out.append("Navigation router: [AGENTS.md](AGENTS.md).")
    return "\n".join(out).strip() + "\n"


def render_run_index(run: RunRecord) -> str:
    """Render run-level INDEX.md."""
    cost_str = f"${run.usage.get('cost_usd', 0.0):.5f}"
    out: list[str] = [
        f"# Run: {run.run_id}",
        "",
        f"- **Repository:** {run.repo.name} ({run.repo.revision or 'untracked'})",
        f"- **Campaign:** {run.campaign}",
        f"- **Experiment:** {run.experiment}",
        f"- **Variant:** {run.variant}",
        f"- **Created At:** {run.created_at.isoformat()}",
        (f"- **Headline:** `{run.headline.metric}` = `{run.headline.value:.4f}`"
         if run.headline else "- **Headline:** not available"),
        f"- **Cost:** {cost_str}",
        "",
        "### Node Results",
        "",
        "| Node ID | Kind | Metrics |",
        "| :--- | :--- | :--- |",
    ]
    for n in run.nodes:
        metrics_str = ", ".join(f"{k}: {v:.4f}" for k, v in n.metrics.items())
        out.append(f"| {n.node_id} | {n.kind} | {metrics_str} |")
    out.append("")
    out.append("### Artifacts")
    out.append(f"- Retention Mode: `{run.artifacts.retention_mode}`")
    if run.artifacts.artifact_uri:
        out.append(f"- URI: `{run.artifacts.artifact_uri}`")
    out.append("")
    out.append("Navigation router: [AGENTS.md](AGENTS.md).")
    return "\n".join(out).strip() + "\n"


def write_if_changed(path: Path, content: str, *, check: bool) -> bool:
    normalized = content.replace("\r\n", "\n")
    if path.is_file():
        existing = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing == normalized:
            return False
    if check:
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_suffix(".tmp")
    temp_path.write_text(normalized, encoding="utf-8")
    temp_path.replace(path)
    return True


def _snapshot_generated_indexes(root: Path) -> dict[Path, bytes]:
    """Capture generated catalog files so a failed publish can restore them exactly."""
    if not root.exists():
        return {}
    paths = {root / "index.json", *root.rglob("AGENTS.md"), *root.rglob("INDEX.md")}
    return {path: path.read_bytes() for path in paths if path.is_file()}


def _restore_generated_indexes(root: Path, snapshots: dict[Path, bytes]) -> None:
    """Remove new catalog files and restore previous bytes with per-file atomic replaces."""
    if root.exists():
        current = {root / "index.json", *root.rglob("AGENTS.md"), *root.rglob("INDEX.md")}
        for path in current - snapshots.keys():
            if path.is_file():
                path.unlink()
    for path, content in snapshots.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(prefix=f".{path.name}.rollback-", dir=path.parent)
        tmp = Path(name)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(content)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


def _reserve_sibling(path: Path, *, prefix: str, parent: Path | None = None) -> Path:
    reserved = Path(tempfile.mkdtemp(prefix=prefix, dir=parent or path.parent))
    reserved.rmdir()
    return reserved


def _rollback_directory(
    destination: Path,
    backup: Path | None,
    *,
    installed: bool,
    label: str,
    parking_parent: Path | None = None,
) -> list[str]:
    """Restore a backup; retain both paths if restoration itself fails."""
    errors: list[str] = []
    parked: Path | None = None
    backup_restored = backup is None or not backup.exists()
    if installed and destination.exists():
        try:
            if backup is not None and backup.exists():
                parked = _reserve_sibling(
                    destination,
                    prefix=f".{destination.name}.failed-",
                    parent=parking_parent,
                )
                os.replace(destination, parked)
            else:
                shutil.rmtree(destination)
        except Exception as exc:
            errors.append(f"Could not move/remove failed {label} {destination}: {exc}")
    if backup is not None and backup.exists() and not destination.exists():
        try:
            os.replace(backup, destination)
            backup_restored = True
        except Exception as exc:
            errors.append(f"Could not restore previous {label} from {backup} to {destination}: {exc}")
    if parked is not None and parked.exists():
        if backup_restored:
            try:
                shutil.rmtree(parked)
            except Exception as exc:
                errors.append(f"Could not remove failed {label} candidate at {parked}: {exc}")
        else:
            errors.append(f"Retained failed {label} candidate at {parked}; previous copy remains at {backup}")
    return errors


def _latest_run_id(runs: Sequence[RunRecord]) -> str:
    """Return the most recent run ID by created_at, or 'none' if empty."""
    if not runs:
        return "none"
    latest = max(runs, key=lambda r: r.created_at)
    return latest.run_id


def index_results(root: Path, *, check: bool = False) -> tuple[Path, ...]:
    """Regenerate all AGENTS.md, INDEX.md, and index.json across the hierarchy."""
    runs = discover_runs(root)
    stale_paths: list[Path] = []

    # Hierarchy tree: repo -> campaign -> experiment -> variant -> runs
    tree: dict[str, dict[str, dict[str, dict[str, list[RunRecord]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    for r in runs:
        tree[r.repo.name][r.campaign][r.experiment][r.variant].append(r)

    # 1. Root level
    root_meta = load_meta(root, kind="root", fallback_title="Evaluation Bench Results")
    root_repos = [(repo, f"{repo}/AGENTS.md") for repo in tree]
    root_agents = render_agents(level="repository", meta=root_meta, children=root_repos)
    if write_if_changed(root / "AGENTS.md", root_agents, check=check):
        stale_paths.append(root / "AGENTS.md")

    root_sub = []
    for repo in tree:
        repo_runs = [r for c in tree[repo].values() for e in c.values() for v in e.values() for r in v]
        root_sub.append((repo, repo, len(repo_runs), _latest_run_id(repo_runs)))
    root_index = render_index(level="repository", meta=root_meta, runs=(), sub_levels=root_sub)
    if write_if_changed(root / "INDEX.md", root_index, check=check):
        stale_paths.append(root / "INDEX.md")

    # index.json
    index_json_data = {
        "schema_version": 1,
        "runs": [
            {
                "run_id": r.run_id,
                "repo": r.repo.name,
                "campaign": r.campaign,
                "experiment": r.experiment,
                "variant": r.variant,
                "created_at": r.created_at.isoformat(),
                "headline": r.headline.model_dump(mode="json") if r.headline else None,
                "usage": {"cost_usd": r.usage.get("cost_usd", 0.0)},
                "path": f"{r.repo.name}/{r.campaign}/{r.experiment}/{r.variant}/runs/{r.run_id}",
            }
            for r in runs
        ],
    }
    index_json_str = json.dumps(index_json_data, indent=2) + "\n"
    if write_if_changed(root / "index.json", index_json_str, check=check):
        stale_paths.append(root / "index.json")

    # 2. Iterate each level
    for repo_name, campaigns in tree.items():
        repo_dir = root / repo_name
        repo_meta = load_meta(repo_dir, kind="repo", fallback_title=repo_name)
        repo_children = [(camp, f"{camp}/AGENTS.md") for camp in campaigns]
        if write_if_changed(repo_dir / "AGENTS.md", render_agents(level="campaign", meta=repo_meta, children=repo_children), check=check):
            stale_paths.append(repo_dir / "AGENTS.md")

        repo_sub = []
        for camp in campaigns:
            camp_runs = [r for e in campaigns[camp].values() for v in e.values() for r in v]
            repo_sub.append((camp, camp, len(camp_runs), _latest_run_id(camp_runs)))
        if write_if_changed(repo_dir / "INDEX.md", render_index(level="campaign", meta=repo_meta, runs=(), sub_levels=repo_sub), check=check):
            stale_paths.append(repo_dir / "INDEX.md")

        for camp_name, experiments in campaigns.items():
            camp_dir = repo_dir / camp_name
            camp_meta = load_meta(camp_dir, kind="campaign", fallback_title=camp_name)
            camp_children = [(exp, f"{exp}/AGENTS.md") for exp in experiments]
            if write_if_changed(camp_dir / "AGENTS.md", render_agents(level="experiment", meta=camp_meta, children=camp_children), check=check):
                stale_paths.append(camp_dir / "AGENTS.md")

            camp_sub = []
            for exp in experiments:
                exp_runs = [r for v in experiments[exp].values() for r in v]
                camp_sub.append((exp, exp, len(exp_runs), _latest_run_id(exp_runs)))
            if write_if_changed(camp_dir / "INDEX.md", render_index(level="experiment", meta=camp_meta, runs=(), sub_levels=camp_sub), check=check):
                stale_paths.append(camp_dir / "INDEX.md")

            for exp_name, variants in experiments.items():
                exp_dir = camp_dir / exp_name
                exp_meta = load_meta(exp_dir, kind="experiment", fallback_title=exp_name)
                exp_children = [(var, f"{var}/AGENTS.md") for var in variants]
                if write_if_changed(exp_dir / "AGENTS.md", render_agents(level="variant", meta=exp_meta, children=exp_children), check=check):
                    stale_paths.append(exp_dir / "AGENTS.md")

                exp_sub = []
                for var, var_runs in variants.items():
                    exp_sub.append((var, var, len(var_runs), _latest_run_id(var_runs)))
                if write_if_changed(exp_dir / "INDEX.md", render_index(level="variant", meta=exp_meta, runs=(), sub_levels=exp_sub), check=check):
                    stale_paths.append(exp_dir / "INDEX.md")

                for var_name, variant_runs in variants.items():
                    var_dir = exp_dir / var_name
                    var_meta = load_meta(var_dir, kind="variant", fallback_title=var_name)
                    var_children = [(r.run_id, f"runs/{r.run_id}/AGENTS.md") for r in variant_runs]
                    if write_if_changed(var_dir / "AGENTS.md", render_agents(level="runs", meta=var_meta, children=var_children), check=check):
                        stale_paths.append(var_dir / "AGENTS.md")

                    if write_if_changed(var_dir / "INDEX.md", render_index(level="runs", meta=var_meta, runs=variant_runs, sub_levels=()), check=check):
                        stale_paths.append(var_dir / "INDEX.md")

                    # Run levels
                    for r in variant_runs:
                        run_dir = var_dir / "runs" / r.run_id
                        run_meta = LevelMeta(kind="variant", title=f"Run {r.run_id}", notes=r.notes)
                        run_agents = render_agents(level="run", meta=run_meta, children=(), run=r)
                        if write_if_changed(run_dir / "AGENTS.md", run_agents, check=check):
                            stale_paths.append(run_dir / "AGENTS.md")

                        run_index = render_run_index(r)
                        if write_if_changed(run_dir / "INDEX.md", run_index, check=check):
                            stale_paths.append(run_dir / "INDEX.md")

    return tuple(stale_paths)


def publish_run(
    workflow_run_dir: Path,
    *,
    root: Path,
    repo: str,
    campaign: str,
    experiment: str,
    variant: str,
    run_id: str | None = None,
    notes: str | None = None,
    questions: Path | None = None,
    artifact_root: Path | None = None,
    archive_artifacts: bool = True,
    force: bool = False,
) -> Path:
    """Publish a completed workflow run into the bench-results hierarchy."""
    repo_slug = validate_slug(repo, field="repo")
    campaign_slug = validate_slug(campaign, field="campaign")
    experiment_slug = validate_slug(experiment, field="experiment")
    variant_slug = validate_slug(variant, field="variant")

    manifest_path = workflow_run_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ResultsError(f"Workflow manifest not found: {manifest_path}")

    manifest = _read_json(manifest_path)
    if manifest.get("status") != "succeeded":
        raise ResultsError(f"Cannot publish non-succeeded run: status={manifest.get('status')}")

    created_at_str = manifest.get("created_at") or manifest.get("started_at")
    created_at = datetime.fromisoformat(created_at_str) if created_at_str else datetime.now(UTC)

    assigned_id = run_id or created_at.strftime("%Y-%m-%dT%H%MZ")
    validate_run_id(assigned_id)

    target_dir = root / repo_slug / campaign_slug / experiment_slug / variant_slug / "runs" / assigned_id
    if target_dir.exists() and not force:
        if not run_id:
            # Append replicate suffix -r2, -r3...
            idx = 2
            while (root / repo_slug / campaign_slug / experiment_slug / variant_slug / "runs" / f"{assigned_id}-r{idx}").exists():
                idx += 1
            assigned_id = f"{assigned_id}-r{idx}"
            target_dir = root / repo_slug / campaign_slug / experiment_slug / variant_slug / "runs" / assigned_id
        else:
            raise ResultsError(f"Target run directory already exists: {target_dir}. Pass --force to overwrite.")

    # Stage outside the indexed tree so discovery cannot mistake staging for a run.
    root.parent.mkdir(parents=True, exist_ok=True)
    target_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_parent = tempfile.TemporaryDirectory(prefix=f".{assigned_id}.staging-", dir=root.parent)
    staging_dir = Path(staging_parent.name) / "run"
    staging_dir.mkdir()

    # 1. Copy small metric files
    metrics_dir = staging_dir / "metrics"
    metrics_dir.mkdir(exist_ok=True)
    for m in workflow_run_dir.glob("*.csv"):
        shutil.copy2(m, metrics_dir / m.name)

    # 2. Questions
    questions_sha256 = None
    if questions and questions.is_file():
        shutil.copy2(questions, staging_dir / "questions.json")
        questions_sha256 = sha256_file(staging_dir / "questions.json")
    elif (workflow_run_dir / "questions.json").is_file():
        shutil.copy2(workflow_run_dir / "questions.json", staging_dir / "questions.json")
        questions_sha256 = sha256_file(staging_dir / "questions.json")

    # 3. Decisions if <= 1 MiB
    decisions_sha256 = None
    inline_decisions = False
    source_decisions = workflow_run_dir / "decisions.jsonl"
    if source_decisions.is_file() and source_decisions.stat().st_size <= 1024 * 1024:
        shutil.copy2(source_decisions, staging_dir / "decisions.jsonl")
        decisions_sha256 = sha256_file(staging_dir / "decisions.jsonl")
        inline_decisions = True

    # 4. Hash heavy artifacts without copying to git
    chunks_sha256 = sha256_file(workflow_run_dir / "chunks.jsonl") if (workflow_run_dir / "chunks.jsonl").is_file() else None
    ranked_sha256 = sha256_file(workflow_run_dir / "ranked.jsonl") if (workflow_run_dir / "ranked.jsonl").is_file() else None

    # 5. Stage raw artifacts separately; install them only during the commit phase.
    retention_mode = "metadata_only"
    artifact_uri = None
    dest_archive: Path | None = None
    staged_archive: Path | None = None
    archive_stage_parent: tempfile.TemporaryDirectory[str] | None = None
    if archive_artifacts:
        dest_archive = (
            artifact_root.expanduser().resolve()
            if artifact_root is not None
            else root / ".artifacts" / repo_slug / campaign_slug / experiment_slug / variant_slug / assigned_id
        )
        dest_archive.parent.mkdir(parents=True, exist_ok=True)
        archive_stage_parent = tempfile.TemporaryDirectory(
            prefix=f".{assigned_id}.artifacts-staging-", dir=dest_archive.parent
        )
        staged_archive = Path(archive_stage_parent.name) / "artifacts"
        staged_archive.mkdir()
        for f in workflow_run_dir.iterdir():
            if f.is_file():
                shutil.copy2(f, staged_archive / f.name)
        raw_child_nodes = manifest.get("node_runs", [])
        if isinstance(raw_child_nodes, list):
            for index, child in enumerate(raw_child_nodes):
                child_dir = Path(child["run_dir"])
                if not child_dir.is_dir():
                    raise ResultsError(f"Workflow child run not found: {child_dir}")
                archive_child = staged_archive / "nodes" / str(index)
                archive_child.mkdir(parents=True)
                for child_file in child_dir.iterdir():
                    if child_file.is_file():
                        shutil.copy2(child_file, archive_child / child_file.name)
        retention_mode = "local_gitignored" if artifact_root is None else "external"
        try:
            rel_artifact = PurePosixPath(dest_archive.relative_to(root)).as_posix()
            artifact_uri = f"file://{rel_artifact}"
        except ValueError:
            # Handle external path / different drive
            artifact_uri = dest_archive.as_uri()

    # 6. Extract nodes and headline metric (prefer decider node over retrieval)
    nodes_list: list[NodeRecord] = []
    headline_metric: str | None = None
    headline_val = 0.0

    raw_nodes = manifest.get("node_runs", {})
    if isinstance(raw_nodes, list):
        raw_nodes = {node["node_id"]: node for node in raw_nodes}
    if isinstance(raw_nodes, dict):
        for node_id, node_data in raw_nodes.items():
            metrics = node_data.get("metrics", {})
            nodes_list.append(NodeRecord(node_id=node_id, kind=node_data.get("kind", "unknown"), metrics=metrics, usage=node_data.get("usage", {})))

        # Preference: decider/decide node first, then retrieval
        for n in nodes_list:
            if ("dec" in n.node_id or n.kind in ("decide", "decider")) and "first_line_recall@1" in n.metrics:
                headline_metric = f"{n.node_id}.first_line_recall@1"
                headline_val = float(n.metrics["first_line_recall@1"])
                break
        else:
            for n in nodes_list:
                if "first_line_recall@1" in n.metrics:
                    headline_metric = f"{n.node_id}.first_line_recall@1"
                    headline_val = float(n.metrics["first_line_recall@1"])
                    break
                elif "recall@1" in n.metrics and headline_val == 0.0:
                    headline_metric = f"{n.node_id}.recall@1"
                    headline_val = float(n.metrics["recall@1"])

    # 7. Build and write run.json
    run_record = RunRecord(
        schema_version=1,
        run_id=assigned_id,
        created_at=created_at,
        repo=RepoRef(
            name=repo_slug,
            relative_path=repo_slug,
            revision=manifest.get("provenance", {}).get("revision"),
            dirty=manifest.get("provenance", {}).get("dirty", False),
            tree_digest=manifest.get("provenance", {}).get("tree_digest"),
        ),
        campaign=campaign_slug,
        experiment=experiment_slug,
        variant=variant_slug,
        recipe=({"name": manifest["recipe"]} if isinstance(manifest.get("recipe"), str)
                else manifest.get("recipe", {})),
        input=InputStats(
            files=manifest.get("input", {}).get("files", 0),
            bytes=manifest.get("input", {}).get("bytes", 0),
            queries=manifest.get("input", {}).get("queries", 0),
            questions_digest=questions_sha256,
        ),
        code=CodeRef(
            bench_revision=manifest.get("provenance", {}).get("bench_revision"),
            code_digest=sha256_file(manifest_path),
        ),
        nodes=tuple(nodes_list),
        headline=Headline(metric=headline_metric, value=headline_val) if headline_metric else None,
        usage=manifest.get("total_usage", {}),
        artifacts=ArtifactRecord(
            retention_mode=retention_mode,
            artifact_uri=artifact_uri,
            workflow_manifest_sha256=sha256_file(manifest_path),
            questions_sha256=questions_sha256,
            decisions_sha256=decisions_sha256,
            chunks_sha256=chunks_sha256,
            ranked_sha256=ranked_sha256,
            inline_decisions=inline_decisions,
        ),
        notes=notes,
    )

    runio.write_json(staging_dir / "run.json", run_record.model_dump(mode="json"))
    RunRecord.model_validate(_read_json(staging_dir / "run.json"))

    metadata_paths = (
        root / repo_slug / "meta.json",
        root / repo_slug / campaign_slug / "meta.json",
        root / repo_slug / campaign_slug / experiment_slug / "meta.json",
        root / repo_slug / campaign_slug / experiment_slug / variant_slug / "meta.json",
    )
    existing_metadata = {path for path in metadata_paths if path.is_file()}
    index_snapshots = _snapshot_generated_indexes(root)
    backup_dir: Path | None = None
    archive_backup_dir: Path | None = None
    run_installed = False
    archive_installed = False

    try:
        if dest_archive is not None and staged_archive is not None:
            if dest_archive.exists():
                archive_backup_dir = _reserve_sibling(
                    dest_archive, prefix=f".{assigned_id}.artifacts-backup-"
                )
                os.replace(dest_archive, archive_backup_dir)
            os.replace(staged_archive, dest_archive)
            archive_installed = True

        if target_dir.exists():
            backup_dir = _reserve_sibling(
                target_dir, prefix=f".{assigned_id}.backup-", parent=root.parent
            )
            os.replace(target_dir, backup_dir)
        os.replace(staging_dir, target_dir)
        run_installed = True

        ensure_meta(root / repo_slug, kind="repo", title=repo_slug)
        ensure_meta(root / repo_slug / campaign_slug, kind="campaign", title=campaign_slug)
        ensure_meta(root / repo_slug / campaign_slug / experiment_slug, kind="experiment", title=experiment_slug)
        ensure_meta(root / repo_slug / campaign_slug / experiment_slug / variant_slug, kind="variant", title=variant_slug)
        index_results(root)
    except BaseException as publish_error:
        rollback_errors = _rollback_directory(
            target_dir,
            backup_dir,
            installed=run_installed,
            label="run",
            parking_parent=root.parent,
        )
        if dest_archive is not None:
            rollback_errors.extend(
                _rollback_directory(
                    dest_archive,
                    archive_backup_dir,
                    installed=archive_installed,
                    label="artifact archive",
                )
            )
        for metadata_path in metadata_paths:
            if metadata_path not in existing_metadata:
                try:
                    metadata_path.unlink(missing_ok=True)
                except Exception as rollback_error:
                    rollback_errors.append(f"Could not remove new metadata {metadata_path}: {rollback_error}")
        try:
            _restore_generated_indexes(root, index_snapshots)
        except Exception as rollback_error:
            rollback_errors.append(f"Index rollback failed: {rollback_error}")
        for rollback_error in rollback_errors:
            publish_error.add_note(rollback_error)
        raise
    else:
        if backup_dir is not None and backup_dir.exists():
            shutil.rmtree(backup_dir)
        if archive_backup_dir is not None and archive_backup_dir.exists():
            shutil.rmtree(archive_backup_dir)

    return target_dir
