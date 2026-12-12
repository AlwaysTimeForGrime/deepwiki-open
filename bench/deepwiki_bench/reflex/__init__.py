"""Reflex: closed-loop enrichment of the code graph.

The graph is both the context source for an annotation pass and the artifact
being measured. Proposals are written back with provenance, accepted only when a
held-out retrieval metric improves, and never allowed to alter identity or
edges — those stay compiler-derived.

This package starts as a placeholder for the loop; see README.md.
"""

__all__: list[str] = []
