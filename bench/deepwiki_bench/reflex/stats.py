"""Shared statistics for the paired gates."""

from __future__ import annotations

import random


def bootstrap(
    diffs: list[float], reps: int = 5000, seed: int = 13
) -> tuple[float, float, float]:
    """Percentile bootstrap of the mean paired difference.

    Returns ``(lo, hi, p)``: the 2.5%/97.5% interval and the one-sided
    probability that the mean difference is <= 0.
    """
    rng = random.Random(seed)
    n = len(diffs)
    means = sorted(
        sum(diffs[rng.randrange(n)] for _ in range(n)) / n for _ in range(reps)
    )
    return (
        means[int(0.025 * reps)],
        means[int(0.975 * reps) - 1],
        sum(1 for m in means if m <= 0) / reps,
    )
