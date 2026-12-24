"""Runtime row shapes and static typing checks for Reflex consumers."""

from __future__ import annotations

import ast
import json
import shutil
import subprocess
import sys
from pathlib import Path
from textwrap import dedent
from typing import assert_type

from cerberus_bench.reflex.callshape import ShapeRow, shape_rows
from cerberus_bench.reflex.cpg import _type_match
from cerberus_bench.reflex.helpers.cpg import ContainRow, EvalRow, TypeRole, _type_refs
from cerberus_bench.reflex.spans import SpanRow, span_rows

_BENCH = Path(__file__).resolve().parents[1]


def _check_typing(
    tmp_path: Path, control: str, rejected: tuple[tuple[str, str], ...]
) -> None:
    checker = shutil.which("pyrefly", path=str(Path(sys.executable).parent))
    assert checker is not None, "Run the typing probes with the bench dev dependencies"
    probe = tmp_path / "probe.py"
    control = dedent(control).strip() + "\n"
    command = [
        checker,
        "check",
        "--threads",
        "1",
        "--config",
        str(_BENCH / "pyrefly.toml"),
        "--output-format",
        "json",
        str(probe),
    ]
    probe.write_text(control, encoding="utf-8")
    passed = subprocess.run(command, cwd=_BENCH, capture_output=True, text=True, check=False)
    assert passed.returncode == 0, passed.stdout + passed.stderr

    probe.write_text(
        control + "".join(f"{line}\n" for line, _ in rejected), encoding="utf-8"
    )
    failed = subprocess.run(command, cwd=_BENCH, capture_output=True, text=True, check=False)
    assert failed.returncode == 1, failed.stdout + failed.stderr
    diagnostics = json.loads(failed.stdout)["errors"]
    assert {
        (Path(diagnostic["path"]).name, diagnostic["line"], diagnostic["name"])
        for diagnostic in diagnostics
        if diagnostic["severity"] == "error"
    } == {
        (probe.name, len(control.splitlines()) + index, code)
        for index, (_, code) in enumerate(rejected, start=1)
    }


def test_ast_rows_preserve_runtime_payloads(tmp_path: Path) -> None:
    source = tmp_path / "sample.py"
    source.write_text("def run():\n    f(b=2, a=1)\n", encoding="utf-8")
    path = source.as_posix()

    spans = assert_type(span_rows(tmp_path), list[SpanRow])
    assert spans == [{"path": path, "line": 1, "end": 2}]

    rows = assert_type(shape_rows(tmp_path), list[ShapeRow])
    assert rows == [
        {
            "path": path,
            "caller_line": 1,
            "call_line": 2,
            "call_col": 4,
            "arg_count": 0,
            "kw_count": 2,
            "kw_names": ["a", "b"],
            "star_args": False,
            "receiver_kind": "name",
        }
    ]
    assert isinstance(rows[0]["kw_names"], list)


def test_ast_row_views_reject_mutations(tmp_path: Path) -> None:
    _check_typing(
        tmp_path,
        """
        from pathlib import Path
        from cerberus_bench.reflex.callshape import shape_rows
        from cerberus_bench.reflex.spans import span_rows
        span = span_rows(Path("."))[0]
        shape = shape_rows(Path("."))[0]
        end: int = span["end"]
        names = list(shape["kw_names"])
        """,
        (
            ('span["end"] = 1', "read-only"),
            ('shape["kw_names"] = []', "read-only"),
            ('shape["kw_names"].append("x")', "missing-attribute"),
        ),
    )


def test_arity_verdict_excludes_unknown_values(tmp_path: Path) -> None:
    _check_typing(
        tmp_path,
        """
        from cerberus_bench.reflex.app.evidence.signatures import Verdict
        from cerberus_bench.reflex.arityaudit import classify
        verdict: Verdict = classify({})
        """,
        (('verdict = "BAD"', "bad-assignment"),),
    )


def test_cpg_eval_rows_preserve_source_name_presence() -> None:
    legacy: EvalRow = {
        "spath": "/src.py",
        "sline": 1,
        "sqn": None,
        "slabel": "Function",
        "tname": "Target",
        "tlabel": "Class",
        "tpath": "/src.py",
        "tline": 2,
        "ann": "Target",
        "role": "direct",
    }
    native: EvalRow = {
        "spath": "/src.py",
        "sline": 1,
        "sqn": None,
        "slabel": "Function",
        "sname": None,
        "tname": "Target",
        "tlabel": "Class",
        "tpath": "/src.py",
        "tline": 2,
        "ann": "Target",
        "role": "direct",
    }
    external: EvalRow = {
        "spath": None,
        "sline": None,
        "sqn": "pkg/f",
        "slabel": "ExternalFunction",
        "sname": "f",
        "tname": "Target",
        "tlabel": "ExternalClass",
        "tpath": None,
        "tline": None,
        "ann": "Target",
        "role": "direct",
    }
    assert "sname" not in legacy
    assert native["sname"] is None
    assert external["sname"] == "f"
    assert _type_match(legacy) == (
        "MATCH (t:Class {name: $tname, path: $tpath, line_number: $tline})"
    )
    assert _type_match(external) == "MATCH (t:ExternalClass {name: $tname})"


def test_cpg_containment_row_and_type_roles() -> None:
    row = ContainRow(
        ppath="/src.py",
        pline=1,
        plabel="Class",
        cpath="/src.py",
        cline=2,
        clabel="Function",
    )
    assert row == {
        "ppath": "/src.py",
        "pline": 1,
        "plabel": "Class",
        "cpath": "/src.py",
        "cline": 2,
        "clabel": "Function",
    }
    roles = assert_type(
        _type_refs(ast.parse("list[Arg] | Other", mode="eval").body), dict[str, TypeRole]
    )
    assert roles == {"list": "union", "Arg": "type_arg", "Other": "union"}


def test_cpg_discriminators_exclude_unknown_values(tmp_path: Path) -> None:
    _check_typing(
        tmp_path,
        """
        from cerberus_bench.reflex.helpers.cpg import DefLabel, TypeNodeLabel, TypeRole
        label: DefLabel = "Function"
        target: TypeNodeLabel = "ExternalClass"
        role: TypeRole = "type_arg"
        """,
        (
            ('label = "Module"', "bad-assignment"),
            ('target = "Function"', "bad-assignment"),
            ('role = "unknown"', "bad-assignment"),
        ),
    )


def test_query_status_excludes_unknown_values(tmp_path: Path) -> None:
    _check_typing(
        tmp_path,
        """
        from cerberus_bench.reflex.workspace import QueryOutcome, QueryStatus
        status: QueryStatus = QueryOutcome().status
        """,
        (('status = "BAD"', "bad-assignment"),),
    )
