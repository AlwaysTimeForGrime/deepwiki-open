"""Generate and decode Pyrefly SCIP indexes."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import override

from ...model.scip.index import ScipIndex
from ...ports.scip.ingestion import ScipGenerator
from .decode import PyreflyScipDecoder


def pyrefly_binary() -> str:
    """Resolve ``pyrefly`` from PATH — whatever the environment provides."""
    found = shutil.which("pyrefly")
    if found:
        return found
    raise SystemExit("pyrefly not found on PATH")


class PyreflyScipGenerator(ScipGenerator):
    """Run ``pyrefly check --report-scip`` and decode the resulting artifact."""

    def __init__(
        self,
        *,
        out: Path | None = None,
        decoder: PyreflyScipDecoder | None = None,
        timeout: float = 300,
    ) -> None:
        self._out = out
        self._decoder = decoder or PyreflyScipDecoder()
        self._timeout = timeout

    @property
    def output_path(self) -> Path | None:
        """The configured output path, or ``None`` for a temporary artifact."""
        return self._out

    @override
    def generate(self, root: Path) -> ScipIndex:
        root = Path(root).resolve()
        output = self._out
        temporary: tempfile.TemporaryDirectory[str] | None = None
        if output is None:
            temporary = tempfile.TemporaryDirectory(prefix="reflex-scip-")
            output = Path(temporary.name) / "index.scip"
        else:
            output = Path(output)
            output.parent.mkdir(parents=True, exist_ok=True)
        try:
            cmd = [
                pyrefly_binary(),
                "check",
                "--report-scip",
                str(output.resolve()),
            ]
            output.unlink(missing_ok=True)
            result = subprocess.run(
                cmd, cwd=root, check=False, timeout=self._timeout
            )
            return self._decoder.decode_with_context(
                output, expected_root=root, exit_code=result.returncode
            )
        finally:
            if temporary is not None:
                temporary.cleanup()


__all__ = ["PyreflyScipGenerator", "pyrefly_binary"]
