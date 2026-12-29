"""Engine capability declarations for Cypher drivers."""

from __future__ import annotations

from dataclasses import dataclass

ROLLBACK = "rollback"
UNWIND_BATCHING = "unwind_batching"
CALL_SUBQUERY = "call_subquery"

CAPABILITY_NAMES = frozenset({ROLLBACK, UNWIND_BATCHING, CALL_SUBQUERY})


@dataclass(frozen=True, slots=True)
class CypherCapabilities:
    """Engine guarantees available through a Cypher driver."""

    rollback: bool = False
    unwind_batching: bool = False
    call_subquery: bool = False

    def provides(self, capability: str) -> bool:
        """Whether the named capability is available."""
        if capability not in CAPABILITY_NAMES:
            return False
        return bool(getattr(self, capability))

    def missing(self, required: frozenset[str]) -> frozenset[str]:
        """Return required capabilities this engine does not provide."""
        return frozenset(name for name in required if not self.provides(name))

    def satisfies(self, required: frozenset[str]) -> bool:
        """Whether every required capability is available."""
        return not self.missing(required)
