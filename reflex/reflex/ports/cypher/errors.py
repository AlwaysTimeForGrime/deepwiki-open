"""Errors declared by the Cypher driver contract."""

from __future__ import annotations


class CypherDriverError(Exception):
    """Base error for Cypher driver contract violations."""


class DialectMismatchError(CypherDriverError):
    """The selected driver does not speak the required Cypher dialect."""


class CapabilityMismatchError(CypherDriverError):
    """The selected driver lacks capabilities required by a caller or stage."""


class UnsupportedProviderError(CypherDriverError):
    """The requested persistence provider is not supported."""
