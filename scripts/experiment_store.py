"""Experiment and cache store for the code-intelligence bench (SQL Server 2025).

Canonical bundle (JSON):
    {
      "experiment": {"name": "...", "git_commit": "..."},
      "arm": {"name": "...", "config": {"...": "..."}},
      "queries": [
        {
          "text": "...",
          "expected": ["path"],
          "results": {"vector_rank": 1, "rerank_rank": 1, "metric": 0.98},
          "candidates": [{"rank": 1, "path": "...", "start": 1, "end": 2,
                          "vector_score": 0.5, "matched": true}],
          "rerank": [{"model": "rerank-3", "document": "...", "rank": 1,
                      "score": 0.99, "tokens": 10}],
          "answer": {"model": "...", "text": "...", "citations": ["..."],
                     "usage": {}},
          "judgments": [{"claim": "...", "label": "supported",
                         "support": 0.9, "contradicts": 0.01,
                         "checkable": 0.99, "tokens": 100}]
        }
      ]
    }

`results` is for rank-only artifacts; candidates/rerank carry richer data.

Connection (environment):
    DEEPWIKI_SQL_CONN      full ODBC connection string (wins)
  or
    DEEPWIKI_SQL_SERVER    default: 192.168.1.5,1433
    DEEPWIKI_SQL_DATABASE  default: deepwiki_lab
    DEEPWIKI_SQL_USER
    DEEPWIKI_SQL_PASSWORD
    DEEPWIKI_SQL_DRIVER    default: SQL Server

Commands:
    init                 create tables in the target database
    status               row counts per table
    load BUNDLE.json     insert a canonical run bundle

Run with the api environment:
    api\\.venv\\Scripts\\python.exe scripts\\experiment_store.py status
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import uuid
from ctypes import wintypes
from pathlib import Path

import pyodbc

SCHEMA = Path(__file__).resolve().parent / "sql" / "experiment_store.sql"
CRED_TARGET = os.environ.get("DEEPWIKI_SQL_CRED_TARGET", "deepwiki-lab-sql")


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", wintypes.DWORD),
        ("Type", wintypes.DWORD),
        ("TargetName", wintypes.LPWSTR),
        ("Comment", wintypes.LPWSTR),
        ("LastWritten", wintypes.FILETIME),
        ("CredentialBlobSize", wintypes.DWORD),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
        ("Persist", wintypes.DWORD),
        ("AttributeCount", wintypes.DWORD),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", wintypes.LPWSTR),
        ("UserName", wintypes.LPWSTR),
    ]


def read_windows_credential(target: str) -> tuple[str, str] | None:
    """Read a generic credential stored by `cmdkey /generic:<target>`."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = [ctypes.POINTER(_CREDENTIALW)]

    pointer = ctypes.POINTER(_CREDENTIALW)()
    if not advapi32.CredReadW(target, 1, 0, ctypes.byref(pointer)):
        return None
    try:
        credential = pointer.contents
        blob = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
        password = blob.decode("utf-16-le").rstrip("\x00")
        return credential.UserName or "", password
    finally:
        advapi32.CredFree(pointer)


def sql_credentials() -> tuple[str, str]:
    user = os.environ.get("DEEPWIKI_SQL_USER", "")
    password = os.environ.get("DEEPWIKI_SQL_PASSWORD", "")
    if user and password:
        return user, password
    found = read_windows_credential(CRED_TARGET)
    if found:
        return found
    user = os.environ.get("AZURE_USERNAME", "")
    password = os.environ.get("AZURE_PASSWORD", "")
    if user and password:
        return user, password
    raise SystemExit(
        f"No SQL credentials. Store them once:\n"
        f"  cmdkey /generic:{CRED_TARGET} /user:<login> /pass:<password>\n"
        f"or set DEEPWIKI_SQL_USER / DEEPWIKI_SQL_PASSWORD / AZURE_USERNAME / AZURE_PASSWORD."
    )


def connection_string() -> str:
    if os.environ.get("DEEPWIKI_SQL_CONN"):
        return os.environ["DEEPWIKI_SQL_CONN"]
    server = os.environ.get("DEEPWIKI_SQL_SERVER", "192.168.1.5,1433")
    database = os.environ.get("DEEPWIKI_SQL_DATABASE", "deepwiki_lab")
    driver = os.environ.get("DEEPWIKI_SQL_DRIVER", "SQL Server")
    user, password = sql_credentials()
    extra = "" if driver.lower() == "sql server" else ";Encrypt=no;TrustServerCertificate=yes"
    return (
        f"DRIVER={{{driver}}};SERVER={server};DATABASE={database};"
        f"UID={user};PWD={password}{extra}"
    )


def connect() -> pyodbc.Connection:
    return pyodbc.connect(connection_string(), timeout=10, autocommit=False)


def statements() -> list[str]:
    text = SCHEMA.read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if not line.strip().startswith("--")]
    return [part.strip() for part in "\n".join(lines).split(";") if part.strip()]


def init(args: argparse.Namespace) -> int:
    with connect() as conn:
        cursor = conn.cursor()
        created = 0
        for statement in statements():
            if statement.upper().startswith("CREATE TABLE"):
                name = statement.split()[2].strip("([")
                cursor.execute("SELECT OBJECT_ID(?, 'U')", name)
                if cursor.fetchone()[0] is not None:
                    continue
            cursor.execute(statement)
            created += 1
        conn.commit()
    print(f"initialized {created} new statements in {os.environ.get('DEEPWIKI_SQL_DATABASE', 'deepwiki_lab')}")
    return 0


def status(args: argparse.Namespace) -> int:
    tables = [
        "experiments", "arms", "queries", "candidates", "reranks", "answers",
        "judgments", "cache_embeddings", "cache_rerank", "cache_generation",
        "cache_judgments", "query_results",
    ]
    with connect() as conn:
        cursor = conn.cursor()
        for table in tables:
            try:
                cursor.execute(f"SELECT COUNT(*) FROM {table}")
                print(f"{table:<20} {cursor.fetchone()[0]}")
            except pyodbc.Error:
                print(f"{table:<20} (missing)")
    return 0


def _hash(value: str) -> str:
    import hashlib

    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def validate_bundle(bundle: object) -> list[str]:
    errors: list[str] = []
    if not isinstance(bundle, dict):
        return ["bundle must be a JSON object"]
    experiment = bundle.get("experiment")
    if not isinstance(experiment, dict) or not experiment.get("name"):
        errors.append("experiment.name is required")
    arm = bundle.get("arm")
    if not isinstance(arm, dict) or not arm.get("name"):
        errors.append("arm.name is required")
    queries = bundle.get("queries")
    if not isinstance(queries, list) or not queries:
        errors.append("queries must be a non-empty list")
        return errors
    for index, query in enumerate(queries):
        where = f"queries[{index}]"
        if not isinstance(query, dict):
            errors.append(f"{where} must be an object")
            continue
        if not query.get("text"):
            errors.append(f"{where}.text is required")
        candidates = query.get("candidates")
        if candidates is not None:
            if not isinstance(candidates, list):
                errors.append(f"{where}.candidates must be a list")
            else:
                for position, item in enumerate(candidates):
                    if not item.get("path"):
                        errors.append(f"{where}.candidates[{position}].path is required")
                    if not isinstance(item.get("rank"), int):
                        errors.append(f"{where}.candidates[{position}].rank must be an int")
        rerank = query.get("rerank")
        if rerank is not None:
            if not isinstance(rerank, list):
                errors.append(f"{where}.rerank must be a list")
            else:
                for position, item in enumerate(rerank):
                    if not item.get("model"):
                        errors.append(f"{where}.rerank[{position}].model is required")
                    if not isinstance(item.get("rank"), int):
                        errors.append(f"{where}.rerank[{position}].rank must be an int")
                    if not isinstance(item.get("score"), (int, float)):
                        errors.append(f"{where}.rerank[{position}].score must be a number")
        results = query.get("results")
        if results is not None:
            if not isinstance(results, dict):
                errors.append(f"{where}.results must be an object")
            else:
                for key in ("vector_rank", "rerank_rank"):
                    value = results.get(key)
                    if value is not None and not isinstance(value, int):
                        errors.append(f"{where}.results.{key} must be an int")
                metric = results.get("metric")
                if metric is not None and not isinstance(metric, (int, float)):
                    errors.append(f"{where}.results.metric must be a number")
        answer = query.get("answer")
        if answer is not None:
            if not isinstance(answer, dict):
                errors.append(f"{where}.answer must be an object")
            elif not answer.get("text"):
                errors.append(f"{where}.answer.text is required")
        judgments = query.get("judgments")
        if judgments is not None:
            if not isinstance(judgments, list):
                errors.append(f"{where}.judgments must be a list")
            else:
                for position, item in enumerate(judgments):
                    if not item.get("claim"):
                        errors.append(f"{where}.judgments[{position}].claim is required")
                    if item.get("label") not in {
                        "supported", "weak", "unsupported", "contradicted", "uncited", "not_checkable"
                    }:
                        errors.append(f"{where}.judgments[{position}].label is invalid")
    return errors


def load(args: argparse.Namespace) -> int:
    bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    errors = validate_bundle(bundle)
    if errors:
        raise SystemExit("invalid bundle:\n  " + "\n  ".join(errors))
    experiment_id = str(uuid.uuid4())
    arm_id = str(uuid.uuid4())
    experiment = bundle.get("experiment") or {}
    arm = bundle.get("arm") or {}
    queries = bundle.get("queries") or []

    with connect() as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO experiments (id, name, git_commit) VALUES (?, ?, ?)",
            experiment_id,
            experiment.get("name", "unnamed"),
            experiment.get("git_commit"),
        )
        cursor.execute(
            "INSERT INTO arms (id, experiment_id, name, config_json, cache_key) VALUES (?, ?, ?, ?, ?)",
            arm_id,
            experiment_id,
            arm.get("name", "default"),
            json.dumps(arm.get("config") or {}),
            arm.get("cache_key"),
        )

        for ordinal, query in enumerate(queries):
            query_id = str(uuid.uuid4())
            cursor.execute(
                "INSERT INTO queries (id, experiment_id, ordinal, text, expected_json) VALUES (?, ?, ?, ?, ?)",
                query_id,
                experiment_id,
                ordinal,
                query["text"],
                json.dumps(query.get("expected") or []),
            )

            candidates = [
                (
                    query_id,
                    arm_id,
                    item["rank"],
                    item["path"],
                    item.get("start"),
                    item.get("end"),
                    item.get("vector_score"),
                    1 if item.get("matched") else 0,
                )
                for item in query.get("candidates") or []
            ]
            if candidates:
                cursor.executemany(
                    "INSERT INTO candidates (query_id, arm_id, rank, path, start_line, end_line, vector_score, matched)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    candidates,
                )

            reranks = [
                (
                    query_id,
                    arm_id,
                    item["model"],
                    item.get("doc_hash") or _hash(item.get("document", "")),
                    item["rank"],
                    item["score"],
                    item.get("tokens"),
                )
                for item in query.get("rerank") or []
            ]
            if reranks:
                cursor.executemany(
                    "INSERT INTO reranks (query_id, arm_id, model, doc_hash, rank, score, tokens)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    reranks,
                )

            results = query.get("results")
            if results:
                cursor.execute(
                    "INSERT INTO query_results (query_id, arm_id, vector_rank, rerank_rank, metric)"
                    " VALUES (?, ?, ?, ?, ?)",
                    query_id,
                    arm_id,
                    results.get("vector_rank"),
                    results.get("rerank_rank"),
                    results.get("metric"),
                )

            answer = query.get("answer")
            if answer:
                answer_id = str(uuid.uuid4())
                cursor.execute(
                    "INSERT INTO answers (id, query_id, arm_id, model, text, citations_json, usage_json)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    answer_id,
                    query_id,
                    arm_id,
                    answer.get("model", "unknown"),
                    answer.get("text", ""),
                    json.dumps(answer.get("citations") or []),
                    json.dumps(answer.get("usage") or {}),
                )
                judgments = [
                    (
                        answer_id,
                        ordinal,
                        item["claim"],
                        item["label"],
                        item.get("support"),
                        item.get("contradicts"),
                        item.get("checkable"),
                        item.get("tokens"),
                    )
                    for ordinal, item in enumerate(query.get("judgments") or [])
                ]
                if judgments:
                    cursor.executemany(
                        "INSERT INTO judgments (answer_id, ordinal, claim, label, support, contradicts, checkable, tokens)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        judgments,
                    )

        conn.commit()
    print(f"loaded {len(queries)} queries into experiment {experiment_id}")
    return 0


def validate(args: argparse.Namespace) -> int:
    bundle = json.loads(Path(args.bundle).read_text(encoding="utf-8"))
    errors = validate_bundle(bundle)
    if errors:
        print("\n".join(errors))
        return 1
    print("valid")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create tables")
    sub.add_parser("status", help="row counts")
    load_parser = sub.add_parser("load", help="insert a canonical run bundle")
    load_parser.add_argument("bundle")
    validate_parser = sub.add_parser("validate", help="validate a canonical run bundle")
    validate_parser.add_argument("bundle")

    args = parser.parse_args()
    return {"init": init, "status": status, "load": load, "validate": validate}[
        args.command
    ](args)


if __name__ == "__main__":
    sys.exit(main())
