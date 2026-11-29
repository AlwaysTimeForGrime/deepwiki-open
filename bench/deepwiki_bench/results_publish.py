"""Transactional publication of workflow runs into the results hierarchy."""

from __future__ import annotations

import os
import shutil
import tempfile
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from . import runio
from .results_catalog import index_results
from .results_models import (
    ArtifactRecord,
    CodeRef,
    Headline,
    InputStats,
    NodeRecord,
    RepoRef,
    ResultsError,
    RunRecord,
    validate_run_id,
    validate_slug,
)
from .results_store import ensure_meta, read_json as _read_json, sha256_file
from .results_transactions import (
    reserve_sibling as _reserve_sibling,
    restore_generated_indexes as _restore_generated_indexes,
    rollback_directory as _rollback_directory,
    snapshot_generated_indexes as _snapshot_generated_indexes,
)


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
