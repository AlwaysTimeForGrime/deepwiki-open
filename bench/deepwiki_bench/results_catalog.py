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

    # Hierarchy tree: repo -> campaign -> experiment -> variant -> runs
    tree: dict[str, dict[str, dict[str, dict[str, list[RunRecord]]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    )
    for run in runs:
        tree[run.repo.name][run.campaign][run.experiment][run.variant].append(run)

    root_meta = load_meta(root, kind="root", fallback_title="Evaluation Bench Results")
    root_repos = [(repo, f"{repo}/AGENTS.md") for repo in tree]
    root_agents = render_agents(level="repository", meta=root_meta, children=root_repos)
    if write_if_changed(root / "AGENTS.md", root_agents, check=check):
        stale_paths.append(root / "AGENTS.md")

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
    if write_if_changed(root / "INDEX.md", root_index, check=check):
        stale_paths.append(root / "INDEX.md")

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
    if write_if_changed(root / "index.json", index_json_str, check=check):
        stale_paths.append(root / "index.json")

    for repo_name, campaigns in tree.items():
        repo_dir = root / repo_name
        repo_meta = load_meta(repo_dir, kind="repo", fallback_title=repo_name)
        repo_children = [(campaign, f"{campaign}/AGENTS.md") for campaign in campaigns]
        repo_agents = render_agents(
            level="campaign", meta=repo_meta, children=repo_children
        )
        if write_if_changed(repo_dir / "AGENTS.md", repo_agents, check=check):
            stale_paths.append(repo_dir / "AGENTS.md")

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
        if write_if_changed(repo_dir / "INDEX.md", repo_index, check=check):
            stale_paths.append(repo_dir / "INDEX.md")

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
            if write_if_changed(campaign_dir / "AGENTS.md", campaign_agents, check=check):
                stale_paths.append(campaign_dir / "AGENTS.md")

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
            if write_if_changed(
                campaign_dir / "INDEX.md", campaign_index, check=check
            ):
                stale_paths.append(campaign_dir / "INDEX.md")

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
                if write_if_changed(
                    experiment_dir / "AGENTS.md", experiment_agents, check=check
                ):
                    stale_paths.append(experiment_dir / "AGENTS.md")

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
                if write_if_changed(
                    experiment_dir / "INDEX.md", experiment_index, check=check
                ):
                    stale_paths.append(experiment_dir / "INDEX.md")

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
                    if write_if_changed(
                        variant_dir / "AGENTS.md", variant_agents, check=check
                    ):
                        stale_paths.append(variant_dir / "AGENTS.md")

                    variant_index = render_index(
                        level="runs",
                        meta=variant_meta,
                        runs=variant_runs,
                        sub_levels=(),
                    )
                    if write_if_changed(
                        variant_dir / "INDEX.md", variant_index, check=check
                    ):
                        stale_paths.append(variant_dir / "INDEX.md")

                    for run in variant_runs:
                        run_dir = variant_dir / "runs" / run.run_id
                        run_meta = LevelMeta(
                            kind="variant", title=f"Run {run.run_id}", notes=run.notes
                        )
                        run_agents = render_agents(
                            level="run", meta=run_meta, children=(), run=run
                        )
                        if write_if_changed(
                            run_dir / "AGENTS.md", run_agents, check=check
                        ):
                            stale_paths.append(run_dir / "AGENTS.md")

                        run_index = render_run_index(run)
                        if write_if_changed(
                            run_dir / "INDEX.md", run_index, check=check
                        ):
                            stale_paths.append(run_dir / "INDEX.md")

    return tuple(stale_paths)
