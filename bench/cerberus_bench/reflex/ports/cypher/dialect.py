"""Cypher grammar/dialect tags.

Dialect names describe the query grammar only; engine guarantees such as
rollback or UNWIND batching are declared separately in ``capabilities``.
"""

from __future__ import annotations

CYPHER25 = "cypher25"
CYPHER5 = "cypher5"

KNOWN_DIALECTS = frozenset({CYPHER25, CYPHER5})
