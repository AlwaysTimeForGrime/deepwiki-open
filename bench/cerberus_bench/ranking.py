"""Deterministic ranking primitives."""

from __future__ import annotations

from collections.abc import Iterable
from typing import TypeVar

T = TypeVar("T")


def order_by_score(items: Iterable[tuple[T, float]]) -> list[tuple[T, float]]:
    """Order score pairs descending while preserving input order for ties."""
    return sorted(items, key=lambda item: item[1], reverse=True)
