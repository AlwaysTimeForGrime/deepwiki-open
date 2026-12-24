"""Static guards and runtime parity for Reflex primitive brands."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import assert_type

import pytest

from cerberus_bench.reflex.cypher.idents import CypherIdent, safe_cypher_ident
from cerberus_bench.reflex.helpers.sources import (
    AbsPosixPath,
    RelPosixPath,
    abs_posix,
    rel_posix,
)
from support.typing_probe import check_typing


@pytest.fixture
def typing_dir() -> Iterator[Path]:
    with TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        yield Path(directory)


def test_cypher_identifier_preserves_string_value() -> None:
    name = "CALLS"
    assert assert_type(safe_cypher_ident(name), CypherIdent) is name
    with pytest.raises(ValueError, match="invalid Cypher identifier"):
        safe_cypher_ident("CALLS INVALID")


def test_typed_property_check_requires_validated_identifiers(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from cerberus_bench.reflex.cypher.idents import safe_cypher_ident
        from cerberus_bench.reflex.verify import _typed_prop_violation_query
        prop = safe_cypher_ident("line_number")
        _typed_prop_violation_query(safe_cypher_ident("CALLS"), prop, "INTEGER")
        """,
        (('_typed_prop_violation_query("CALLS", prop, "INTEGER")', "bad-argument-type"),),
    )


def test_posix_paths_keep_their_string_representation(tmp_path: Path) -> None:
    path = tmp_path / "src" / "sample.py"
    assert assert_type(abs_posix(path), AbsPosixPath) == path.as_posix()
    assert assert_type(rel_posix(path, tmp_path), RelPosixPath) == "src/sample.py"


def test_path_match_requires_a_relative_posix_path(typing_dir: Path) -> None:
    check_typing(
        typing_dir,
        """
        from pathlib import Path
        from cerberus_bench.reflex.analyzers import _path_matches
        from cerberus_bench.reflex.helpers.sources import abs_posix, rel_posix
        root = Path.cwd()
        path = root / "src.py"
        _path_matches({}, rel_posix(path, root))
        """,
        (("_path_matches({}, abs_posix(path))", "bad-argument-type"),),
    )
