"""Exercise the test SCIP generator against a real Reflex source fixture."""

import shutil
import subprocess
import sys
from pathlib import Path

from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from test_reflex_pilot_local import FIXTURE


def test_generate_reflex_test_scip_preserves_module_names(tmp_path: Path) -> None:
    repo = Path(__file__).resolve().parents[2]
    root = tmp_path / "source with spaces"
    root.mkdir()
    for source in FIXTURE.glob("*.py"):
        shutil.copyfile(source, root / source.name)
    config = root / "pyrefly.toml"
    config.write_text('preset = "strict"\n[errors]\nbad-return = "error"\n', encoding="utf-8")
    (root / ".gitignore").write_text("gamma.py\n", encoding="utf-8")
    probe = root / "probe.py"
    probe.write_text('def result() -> int:\n    return "text"\n', encoding="utf-8")
    original = {path.name: path.read_bytes() for path in root.iterdir()}

    output = tmp_path / "artifacts" / "index.scip"
    subprocess.run(
        [
            sys.executable,
            str(repo / "scripts" / "generate_test_scip.py"),
            str(root),
            str(output),
        ],
        check=True,
    )
    index = PyreflyScipDecoder().decode(output, expected_root=root)
    documents = {doc.relative_path: doc for doc in index.documents}
    assert set(documents) == {"alpha.py", "beta.py", "gamma.py", "probe.py"}
    for module in ("alpha", "beta", "gamma", "probe"):
        symbols = {occ.symbol for occ in documents[f"{module}.py"].occurrences}
        assert any(symbol.endswith(f" {module}/__init__:") for symbol in symbols)
        assert not any("__unknown__/" in symbol for symbol in symbols)

    derived = next(symbol for symbol in documents["gamma.py"].symbols if symbol.symbol.endswith(" gamma/Derived#"))
    assert any(rel.symbol.endswith(" beta/Base#") for rel in derived.relationships)
    assert {path.name: path.read_bytes() for path in root.iterdir()} == original
    assert list(output.parent.iterdir()) == [output]
