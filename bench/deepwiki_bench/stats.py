"""Small deterministic statistics helpers for run summaries."""

from __future__ import annotations

import random
from collections.abc import Sequence


def mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def bootstrap_ci(
    values: Sequence[float],
    *,
    resamples: int = 2000,
    seed: int = 0,
    confidence: float = 0.95,
) -> tuple[float, float]:
    """Percentile bootstrap interval with a fixed seed."""
    if not values:
        return (0.0, 0.0)
    if len(values) == 1:
        return (float(values[0]), float(values[0]))

    rng = random.Random(seed)
    n = len(values)
    sample_means = []
    for _ in range(resamples):
        sample_total = sum(values[rng.randrange(n)] for _ in range(n))
        sample_means.append(sample_total / n)
    sample_means.sort()
    alpha = (1.0 - confidence) / 2.0
    low_index = int(alpha * (resamples - 1))
    high_index = int((1.0 - alpha) * (resamples - 1))
    return (sample_means[low_index], sample_means[high_index])
