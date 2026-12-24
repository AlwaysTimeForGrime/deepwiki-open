import sys
from collections.abc import Iterator
from importlib.metadata import distribution
from pathlib import Path

import pytest


BENCH_ROOT = Path(__file__).resolve().parents[1]
if str(BENCH_ROOT) not in sys.path:
    sys.path.insert(0, str(BENCH_ROOT))


@pytest.fixture(scope="module")
def replay_typeshed() -> Iterator[None]:
    """Use the locked Jedi stdlib stubs for the saved Reflex replay."""
    from cerberus_bench.reflex.app.pipeline.stages import derive_stubresolve

    stdlib = Path(str(distribution("jedi").locate_file("jedi/third_party/typeshed/stdlib")))
    if not (stdlib / "builtins.pyi").is_file():
        pytest.fail(f"locked Jedi package is missing its builtins stub: {stdlib}")

    def _default_roots(_root: Path) -> list[tuple[Path, bool]]:
        return [(stdlib, False)]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(derive_stubresolve, "default_roots", _default_roots)
        yield
