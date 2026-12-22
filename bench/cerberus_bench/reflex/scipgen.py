"""Regenerate the pyrefly SCIP index so downstream writers never see stale input.

The SCIP index is a derived artifact: it is exactly ``pyrefly check
--report-scip`` over the project, and pyrefly runs in about a second. Treating
it as committed state is what let ``bench/index.scip`` drift out of sync with
the sources and silently drop CALLS edges (the ``call_col`` join keys point at
lines that no longer exist). This module makes the index a pipeline input
instead of a file someone has to remember to refresh.

    python -m cerberus_bench.reflex.scipgen --root bench --out /tmp/bench.scip

Pyrefly exits nonzero when the project has diagnostics but still emits the
index, so success is judged by the output file existing, not the exit code.
Because callers may pre-create the output path (``build.py`` reserves a temp
name), the file is deleted before the run and validated afterwards: it must
parse as a SCIP index containing at least one document. An empty protobuf
parses cleanly and would otherwise be accepted as "zero symbols", letting
the node reconciler treat every live definition as stale.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from . import scip_pb2
from .paths import REPO


def pyrefly_binary() -> str:
    """Resolve ``pyrefly`` from PATH — whatever the environment provides."""
    found = shutil.which("pyrefly")
    if found:
        return found
    raise SystemExit("pyrefly not found on PATH")


# pyrefly: ignore[missing-attribute]
def validate_index(  # pyrefly: ignore[missing-attribute]
    out: Path, root: Path, exit_code: int | None = None
) -> scip_pb2.Index:  # pyrefly: ignore[missing-attribute]
    """Parse ``out`` and refuse it unless it is a usable index for ``root``.

    An empty protobuf parses cleanly with zero documents, and a valid index
    of the wrong project parses with plenty — both must be rejected before
    downstream writers reconcile nodes against them. ``exit_code`` is pyrefly's
    return code when the index was just generated; pass ``None`` when
    validating a user-supplied file.

    Args:
        out: Path pyrefly was asked to write, or a supplied index file.
        root: Expected project root the index must describe.
        exit_code: Pyrefly's exit code, used only in error messages.

    Returns:
        The parsed ``scip_pb2.Index``.

    Raises:
        SystemExit: If the file is missing, empty, unparseable, has no
            documents, or records a different ``project_root``.
    """
    ran = f" (pyrefly exited {exit_code})" if exit_code is not None else ""
    if not out.is_file() or out.stat().st_size == 0:
        raise SystemExit(f"no usable SCIP index at {out}{ran}")
    index = scip_pb2.Index()  # pyrefly: ignore[missing-attribute]
    index.ParseFromString(out.read_bytes())
    if not index.documents:
        raise SystemExit(
            f"{out} is not a usable SCIP index: zero documents{ran}"
        )
    from urllib.parse import unquote, urlparse
    from urllib.request import url2pathname

    uri = urlparse(index.metadata.project_root)
    produced = (
        Path(url2pathname(unquote(uri.path))).resolve()
        if uri.scheme == "file"
        else None
    )
    if produced != root:
        raise SystemExit(
            f"{out} indexes {produced or index.metadata.project_root}, "
            f"not {root} — refusing to build edges against the wrong project"
        )
    return index


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default="bench", help="project directory")
    ap.add_argument("--out", type=Path, required=True, help="SCIP output path")
    args = ap.parse_args(argv)

    root = Path(args.root)
    if not root.is_absolute():
        root = REPO / root
    root = root.resolve()
    args.out.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        pyrefly_binary(),
        "check",
        "--report-scip",
        str(args.out.resolve()),
    ]
    print(f"=== scipgen {' '.join(cmd)}", flush=True)
    # A pre-created empty file must not satisfy the post-run check.
    args.out.unlink(missing_ok=True)
    result = subprocess.run(cmd, cwd=root, check=False)
    index = validate_index(args.out, root, result.returncode)
    print(
        f"index written: {args.out} ({args.out.stat().st_size} bytes, "
        f"{len(index.documents)} documents)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
