"""Compatibility CLI forwarder and facade over ``app.pipeline.build``."""

from __future__ import annotations

from typing import TYPE_CHECKING

from .app.pipeline.build import rebuild, stamp_revision

if TYPE_CHECKING:
    from .ports.graph.store import GraphStore
    from .ports.scip.ingestion import ScipDecoder, ScipGenerator


def main(
    argv: list[str] | None = None,
    *,
    generator: ScipGenerator | None = None,
    decoder: ScipDecoder | None = None,
    graph_store: GraphStore | None = None,
) -> int:
    """Thin composition wrapper over ``cli.build.run``."""
    from .cli.build import run

    return run(
        argv,
        generator=generator,
        decoder=decoder,
        graph_store=graph_store,
    )


__all__ = ["main", "rebuild", "stamp_revision"]


if __name__ == "__main__":
    from .cli.build import main as _composition_main

    raise SystemExit(_composition_main())
