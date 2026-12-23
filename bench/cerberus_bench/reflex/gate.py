"""Paired gate for Reflex rounds.

Runs the same retrieval configuration twice — context off vs on — collects
per-query recall@5, and bootstraps the paired difference. Paired, because both
arms see the same questions; per-arm intervals overlap even when the paired
difference is stable.

    python -m cerberus_bench.reflex.gate --context repo-context.json --reps 5000
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

# pyrefly: ignore[missing-import]
from cerberus_bench.config import RunSpec
# pyrefly: ignore[missing-import]
from cerberus_bench.providers.live_transports import build_embedding_provider
# pyrefly: ignore[missing-import]
from cerberus_bench.queries import QueryDataset
# pyrefly: ignore[missing-import]
from cerberus_bench.runners.retrieval import RetrievalRunner

from .paths import REPO
from .stats import bootstrap


def context_map(path: Path | None) -> dict[tuple[str, int], str] | None:
    """Load a context-map JSON file into a ``(file, line) -> text`` lookup.

    The payload may be either a bare mapping of ``file -> {line -> text}`` or a
    wrapper object containing a top-level ``files`` key with that same shape.

    Args:
        path: Path to the context-map JSON file, or ``None`` to disable context.

    Returns:
        A dictionary keyed by ``(filename, line_number)`` tuples mapping to the
        context text for that line, or ``None`` when no path is given.
    """
    if path is None:
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))
    entries = payload.get("files", payload)
    return {
        (file, int(line)): text
        for file, by_line in entries.items()
        for line, text in by_line.items()
    }


# pyrefly: ignore[implicit-any-parameter]
def recall_at(ranked, queries, k: int) -> dict[str, float]:
    """Compute per-query recall@k over ranked retrieval results.

    A query scores 1.0 when at least one retrieved chunk in the top-k overlaps
    the query's target line span in the same file; otherwise it scores 0.0.

    Args:
        ranked: Iterable of ranked result items, each exposing ``query_id``,
            ``rank``, and ``chunk`` (with ``file``, ``start_line``, ``end_line``).
        queries: Iterable of query objects exposing ``id`` and ``target``
            (with ``file``, ``start_line``, ``end_line``).
        k: Cutoff rank for recall.

    Returns:
        Mapping of ``query_id`` to a 0.0/1.0 recall score.
    """
    # pyrefly: ignore[implicit-any-type-argument]
    by_query: dict[str, list] = {}
    for item in ranked:
        if item.rank <= k:
            by_query.setdefault(item.query_id, []).append(item)
    scores = {}
    for query in queries:
        target = query.target
        hit = any(
            item.chunk.file == target.file
            and item.chunk.start_line <= target.end_line
            and target.start_line <= item.chunk.end_line
            for item in by_query.get(query.id, ())
        )
        scores[query.id] = 1.0 if hit else 0.0
    return scores


def main() -> int:
    """Run the paired retrieval gate and report the bootstrap result.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=str(REPO))
    ap.add_argument("--questions", required=True)
    ap.add_argument("--context", default=None, help="candidate context map")
    ap.add_argument("--baseline-context", default=None, help="baseline context map")
    ap.add_argument("--provider", default="voyage-context")
    ap.add_argument("--model", default="voyage-context-4")
    ap.add_argument("--dimensions", type=int, default=1024)
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--top-k", type=int, default=10)
    ap.add_argument("--k", type=int, default=5)
    ap.add_argument("--reps", type=int, default=5000)
    ap.add_argument(
        "--decider", action="store_true", help="gate retrieval vs retrieval+Decider"
    )
    ap.add_argument("--decider-model", default="pplx-decider-v1.3")
    ap.add_argument("--decider-top-k", type=int, default=100)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    for flag, value in (
        ("--context", args.context),
        ("--baseline-context", args.baseline_context),
    ):
        if value is not None and not value.strip():
            ap.error(f"{flag} must name a file")
    out = None
    if args.write:
        if not (args.context or "").strip():
            ap.error("--write requires --context to name the gate output")
        try:
            # Derive the output path before any provider work so an
            # underivable path fails argument validation, not evaluation.
            out = Path(args.context).with_suffix(".gate.json")
        except ValueError as exc:
            ap.error(f"--context does not yield a gate output path: {exc}")

    repository = Path(args.repo)
    questions = Path(args.questions)
    provider = build_embedding_provider(
        args.provider, args.model, dimensions=args.dimensions
    )
    dataset = QueryDataset.load(questions)
    maps = {
        "without": context_map(Path(args.baseline_context))
        if args.baseline_context
        else None,
        "with": context_map(Path(args.context)) if args.context else None,
    }

    if args.decider:
        # Decider arm: compare raw retrieval (with context) against
        # retrieval followed by a Decider rerank/filter pass.
        # pyrefly: ignore[missing-import]
        from cerberus_bench.providers.live_transports import LiveDecisionProvider
        # pyrefly: ignore[missing-import]
        from cerberus_bench.runners.decider import DeciderRunner

        decider = LiveDecisionProvider(provider="perplexity", model=args.decider_model)
        with tempfile.TemporaryDirectory(prefix="reflex-gate-") as workspace:
            spec = RunSpec(
                repository=repository,
                questions=questions,
                provider=args.provider,
                model=args.model,
                chunker="cast",
                budget=args.budget,
                top_k=args.top_k,
                k_values=(args.k,),
                parameters={"extensions": [".py"]},
                out_dir=Path(workspace),
            )
            result = RetrievalRunner().run(spec, provider, context_map=maps["with"])
            decided = DeciderRunner().run(
                result.run_dir,
                out_dir=Path(workspace) / "decided",
                provider="perplexity",
                model=args.decider_model,
                top_k=args.decider_top_k,
                k_values=(args.k,),
                decider=decider,
            )
        scores = {
            "without": recall_at(result.ranked, dataset.queries, args.k),
            "with": recall_at(decided.ranked, dataset.queries, args.k),
        }
        label_without, label_with = "retrieve+context", "retrieve+decider"
    else:
        if args.context is None:
            raise SystemExit("--context or --decider is required for a paired gate")
        label_without, label_with = "without", "with"
        scores = {}
        # Run both arms in isolated workspaces so outputs never collide.
        for label, cmap in maps.items():
            with tempfile.TemporaryDirectory(prefix="reflex-gate-") as workspace:
                spec = RunSpec(
                    repository=repository,
                    questions=questions,
                    provider=args.provider,
                    model=args.model,
                    chunker="cast",
                    budget=args.budget,
                    top_k=args.top_k,
                    k_values=(args.k,),
                    parameters={"extensions": [".py"]},
                    out_dir=Path(workspace),
                )
                result = RetrievalRunner().run(spec, provider, context_map=cmap)
                scores[label] = recall_at(result.ranked, dataset.queries, args.k)

    # Paired analysis: per-query differences keep the comparison on the same
    # questions, which is what makes the bootstrap interval meaningful.
    ids = sorted(scores["without"])
    diffs = [scores["with"][q] - scores["without"][q] for q in ids]
    mean_without = sum(scores["without"][q] for q in ids) / len(ids)
    mean_with = sum(scores["with"][q] for q in ids) / len(ids)
    lo, hi, p = bootstrap(diffs, args.reps)
    print(f"questions {len(ids)}  k={args.k}")
    print(
        f"{label_without} {mean_without:.3f}   {label_with} {mean_with:.3f}   "
        f"delta {mean_with - mean_without:+.3f}"
    )
    print(
        f"paired bootstrap {args.reps}: 95% CI [{lo:+.3f}, {hi:+.3f}]  p(delta<=0)={p:.3f}"
    )
    if args.write:
        assert out is not None
        out.write_text(
            json.dumps(
                {
                    "questions": len(ids),
                    "k": args.k,
                    "without": mean_without,
                    "with": mean_with,
                    "delta": mean_with - mean_without,
                    "ci": [lo, hi],
                    "p": p,
                    "reps": args.reps,
                },
                indent=1,
            ),
            encoding="utf-8",
        )
        print("wrote", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
