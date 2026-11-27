"""Offline-safe retry policies for future provider adapters."""

from __future__ import annotations

from collections.abc import Callable

from tenacity import Retrying, retry_if_exception, stop_after_attempt, wait_fixed


def _retry_standard_exceptions(error: BaseException) -> bool:
    return isinstance(error, Exception)


def retry_policy(
    *,
    max_attempts: int = 3,
    retryable_exception: Callable[[BaseException], bool] = _retry_standard_exceptions,
    wait_seconds: float = 0.0,
    reraise: bool = True,
) -> Retrying:
    """Build a bounded, deterministic Tenacity retry policy.

    The returned policy only executes a callable supplied by the caller; it does
    not perform network or provider operations itself.
    """
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    if wait_seconds < 0:
        raise ValueError("wait_seconds must be non-negative")

    return Retrying(
        retry=retry_if_exception(retryable_exception),
        stop=stop_after_attempt(max_attempts),
        wait=wait_fixed(wait_seconds),
        reraise=reraise,
    )
