"""Deterministic hierarchy indexing for published benchmark results."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from .results_models import LevelMeta, RunRecord
from .results_render import render_agents, render_index, render_run_index
from .results_store import discover_runs, load_meta, write_if_changed


def _latest_run_id(runs: Sequence[RunRecord]) -> str:
    """Return the most recent run ID by created_at, or 'none' if empty."""
    if not runs:
        return "none"
    latest = max(runs, key=lambda run: run.created_at)
    return latest.run_id


def index_results(root: Path, *, check: bool = False) -> tuple[Path, ...]:
    """Regenerate all AGENTS.md, INDEX.md, and index.json across the hierarchy."""
    runs = discover_runs(root)
    stale_paths: list[Path] = []

    def write_catalog_file(path: Path, content: str) -> None:
        if write_if_changed(path, content, check=check):
            stale_paths.append(path)

    # Hierarchy tree: repo -> campaign -> experiment -> variant -> runs
    tree: dict[str, dict[str, dict[str, dict[str, list[RunRecord]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    for run in runs:
        tree[run.repo.name][run.campaign][run.experiment][run.variant].append(run)

    root_meta = load_meta(root, kind="root", fallback_title="Evaluation Bench Results")
    root_repos = [(repo, f"{repo}/AGENTS.md") for repo in tree]
    root_agents = render_agents(level="repository", meta=root_meta, children=root_repos)
    write_catalog_file(root / "AGENTS.md", root_agents)

    root_sub = []
    for repo, campaigns in tree.items():
        repo_runs = [
            run
            for experiments in campaigns.values()
            for variants in experiments.values()
            for runs_at_variant in variants.values()
            for run in runs_at_variant
        ]
        root_sub.append((repo, repo, len(repo_runs), _latest_run_id(repo_runs)))
    root_index = render_index(
        level="repository", meta=root_meta, runs=(), sub_levels=root_sub
    )
    write_catalog_file(root / "INDEX.md", root_index)

    index_json_data = {
        "schema_version": 1,
        "runs": [
            {
                "run_id": run.run_id,
                "repo": run.repo.name,
                "campaign": run.campaign,
                "experiment": run.experiment,
                "variant": run.variant,
                "created_at": run.created_at.isoformat(),
                "headline": run.headline.model_dump(mode="json") if run.headline else None,
                "usage": {"cost_usd": run.usage.get("cost_usd", 0.0)},
                "path": (
                    f"{run.repo.name}/{run.campaign}/{run.experiment}/"
                    f"{run.variant}/runs/{run.run_id}"
                ),
            }
            for run in runs
        ],
    }
    index_json_str = json.dumps(index_json_data, indent=2) + "\n"
    write_catalog_file(root / "index.json", index_json_str)

    for repo_name, campaigns in tree.items():
        repo_dir = root / repo_name
        repo_meta = load_meta(repo_dir, kind="repo", fallback_title=repo_name)
        repo_children = [(campaign, f"{campaign}/AGENTS.md") for campaign in campaigns]
        repo_agents = render_agents(
            level="campaign", meta=repo_meta, children=repo_children
        )
        write_catalog_file(repo_dir / "AGENTS.md", repo_agents)

        repo_sub = []
        for campaign in campaigns:
            campaign_runs = [
                run
                for experiments in campaigns[campaign].values()
                for variants in experiments.values()
                for run in variants
            ]
            repo_sub.append(
                (
                    campaign,
                    campaign,
                    len(campaign_runs),
                    _latest_run_id(campaign_runs),
                )
            )
        repo_index = render_index(
            level="campaign", meta=repo_meta, runs=(), sub_levels=repo_sub
        )
        write_catalog_file(repo_dir / "INDEX.md", repo_index)

        for campaign_name, experiments in campaigns.items():
            campaign_dir = repo_dir / campaign_name
            campaign_meta = load_meta(
                campaign_dir, kind="campaign", fallback_title=campaign_name
            )
            campaign_children = [
                (experiment, f"{experiment}/AGENTS.md")
                for experiment in experiments
            ]
            campaign_agents = render_agents(
                level="experiment", meta=campaign_meta, children=campaign_children
            )
            write_catalog_file(campaign_dir / "AGENTS.md", campaign_agents)

            campaign_sub = []
            for experiment in experiments:
                experiment_runs = [
                    run
                    for variants in experiments[experiment].values()
                    for run in variants
                ]
                campaign_sub.append(
                    (
                        experiment,
                        experiment,
                        len(experiment_runs),
                        _latest_run_id(experiment_runs),
                    )
                )
            campaign_index = render_index(
                level="experiment",
                meta=campaign_meta,
                runs=(),
                sub_levels=campaign_sub,
            )
            write_catalog_file(campaign_dir / "INDEX.md", campaign_index)

            for experiment_name, variants in experiments.items():
                experiment_dir = campaign_dir / experiment_name
                experiment_meta = load_meta(
                    experiment_dir,
                    kind="experiment",
                    fallback_title=experiment_name,
                )
                experiment_children = [
                    (variant, f"{variant}/AGENTS.md") for variant in variants
                ]
                experiment_agents = render_agents(
                    level="variant",
                    meta=experiment_meta,
                    children=experiment_children,
                )
                write_catalog_file(experiment_dir / "AGENTS.md", experiment_agents)

                experiment_sub = [
                    (variant, variant, len(variant_runs), _latest_run_id(variant_runs))
                    for variant, variant_runs in variants.items()
                ]
                experiment_index = render_index(
                    level="variant",
                    meta=experiment_meta,
                    runs=(),
                    sub_levels=experiment_sub,
                )
                write_catalog_file(experiment_dir / "INDEX.md", experiment_index)

                for variant_name, variant_runs in variants.items():
                    variant_dir = experiment_dir / variant_name
                    variant_meta = load_meta(
                        variant_dir, kind="variant", fallback_title=variant_name
                    )
                    variant_children = [
                        (run.run_id, f"runs/{run.run_id}/AGENTS.md")
                        for run in variant_runs
                    ]
                    variant_agents = render_agents(
                        level="runs", meta=variant_meta, children=variant_children
                    )
                    write_catalog_file(variant_dir / "AGENTS.md", variant_agents)

                    variant_index = render_index(
                        level="runs",
                        meta=variant_meta,
                        runs=variant_runs,
                        sub_levels=(),
                    )
                    write_catalog_file(variant_dir / "INDEX.md", variant_index)

                    for run in variant_runs:
                        run_dir = variant_dir / "runs" / run.run_id
                        run_meta = LevelMeta(
                            kind="variant", title=f"Run {run.run_id}", notes=run.notes
                        )
                        run_agents = render_agents(
                            level="run", meta=run_meta, children=(), run=run
                        )
                        write_catalog_file(run_dir / "AGENTS.md", run_agents)

                        run_index = render_run_index(run)
                        write_catalog_file(run_dir / "INDEX.md", run_index)

    return tuple(stale_paths)
