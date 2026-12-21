"""Persistent, read-only SCIP reference queries over JSON lines.

Coordinates exposed by this module are one-based Unicode code-point positions;
range ends are exclusive. Native SCIP ranges are included alongside them.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

SCHEMA_REVISION = "27511a87ba3a6a86d29013e38deff480d4d0e919"


class ConsumerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _canonical_path(relative: str) -> str:
    normalized = relative.replace("\\", "/")
    parts = normalized.split("/")
    if (
        not relative
        or PureWindowsPath(relative).drive
        or PureWindowsPath(relative).root
        or PurePosixPath(normalized).is_absolute()
        or any(p in ("", ".", "..") for p in parts)
    ):
        raise ConsumerError("invalid_path", f"Invalid SCIP relative path: {relative!r}")
    return normalized


def _source_path(root: Path, relative: str) -> Path:
    parts = _canonical_path(relative).split("/")
    path = root.joinpath(*parts)
    if not path.is_file():
        raise ConsumerError("missing_source", f"Source file does not exist: {relative}")
    if path.is_symlink() or any(
        parent.is_symlink() for parent in path.parents if parent != root
    ):
        raise ConsumerError("invalid_path", f"Symlink in source path: {relative}")
    return path


# pyrefly: ignore[implicit-any-parameter]
def _root_from_metadata(metadata) -> Path:
    uri = urlparse(metadata.project_root)
    if uri.scheme != "file" or uri.netloc not in ("", "localhost"):
        raise ConsumerError(
            "invalid_source_root",
            "Provide source_root when the index project_root is not a local file URI",
        )
    return Path(url2pathname(unquote(uri.path))).resolve()


def _position(line: str, offset: int, encoding: int) -> int:
    if offset < 0:
        raise ConsumerError("invalid_range", "Negative SCIP column")
    if encoding not in (1, 2, 3):
        raise ConsumerError(
            "unsupported_position_encoding",
            f"Unsupported SCIP position encoding: {encoding}",
        )
    units = 0
    for i, char in enumerate(line):
        if units == offset:
            return i + 1
        units += (
            len(char.encode("utf-8"))
            if encoding == 1
            else (len(char.encode("utf-16-le")) // 2 if encoding == 2 else 1)
        )
        if units > offset:
            raise ConsumerError(
                "invalid_range", "SCIP column splits an encoded character"
            )
    if units == offset:
        return len(line) + 1
    raise ConsumerError("invalid_range", "SCIP column exceeds source line")


# pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
def _range(raw, lines: list[str], encoding: int) -> dict:
    values = list(raw)
    if len(values) == 3:
        sl, sc, ec = values
        el = sl
    elif len(values) == 4:
        sl, sc, el, ec = values
    else:
        raise ConsumerError(
            "invalid_range", f"Expected 3 or 4 SCIP range integers, got {len(values)}"
        )
    if (
        sl < 0
        or el < sl
        or sl >= len(lines)
        or el >= len(lines)
        or (sl == el and ec < sc)
    ):
        raise ConsumerError("invalid_range", f"Invalid SCIP range: {values}")
    return {
        "start": {"line": sl + 1, "column": _position(lines[sl], sc, encoding)},
        "end": {"line": el + 1, "column": _position(lines[el], ec, encoding)},
    }


def _lines(path: Path, encoding: int) -> list[str]:
    try:
        text = path.read_text(encoding={0: "utf-8", 1: "utf-8", 2: "utf-16"}[encoding])
    except KeyError:
        raise ConsumerError(
            "unsupported_text_encoding", f"Unsupported SCIP text encoding: {encoding}"
        ) from None
    except (OSError, UnicodeError) as exc:
        raise ConsumerError("source_read_error", f"Cannot read {path}: {exc}") from exc
    # split('\n') retains the final empty line, which is a valid end position.
    return text.split("\n")


class Consumer:
    # pyrefly: ignore[implicit-any-parameter]
    def __init__(self, index_factory, metadata_to_dict) -> None:
        self.index_factory = index_factory
        self.metadata_to_dict = metadata_to_dict
        # pyrefly: ignore[implicit-any-attribute]
        self.index = None
        self.provenance = {}
        # pyrefly: ignore[implicit-any-attribute]
        self.root = None
        self.documents = {}
        self.document_paths = {}
        self.source_lines = {}

    # pyrefly: ignore[implicit-any-type-argument]
    def load(self, request: dict) -> dict:
        override = request.get("position_encoding_override")
        if "position_encoding_override" in request and (
            type(override) is not int or override not in (1, 2, 3)
        ):
            raise ConsumerError(
                "invalid_position_encoding_override",
                "Position encoding override must be 1 (UTF-8), 2 (UTF-16), or 3 (UTF-32)",
            )
        index_path = Path(request["index"])
        data = index_path.read_bytes()
        index = self.index_factory()
        index.ParseFromString(data)
        root_value = request.get("source_root")
        descriptor = request.get("descriptor")
        if not root_value and isinstance(descriptor, dict):
            root_value = descriptor.get("source_root")
        root = (
            Path(root_value).resolve()
            if root_value
            else _root_from_metadata(index.metadata)
        )
        if not root.is_dir():
            raise ConsumerError(
                "invalid_source_root", f"Source root is not a directory: {root}"
            )
        documents = {}
        document_paths = {}
        for document in index.documents:
            name = _canonical_path(document.relative_path)
            _source_path(root, name)
            if name in documents:
                raise ConsumerError(
                    "duplicate_document", f"Duplicate SCIP document: {name}"
                )
            documents[name] = document
            document_paths[id(document)] = name
        provenance = {
            "index_digest": hashlib.sha256(data).hexdigest(),
            "metadata": self.metadata_to_dict(index.metadata),
            "descriptor": descriptor,
            "schema_revision": request.get("schema_revision", SCHEMA_REVISION),
            "position_encoding_override": override,
        }
        self.index, self.root, self.documents, self.document_paths = (
            index,
            root,
            documents,
            document_paths,
        )
        # pyrefly: ignore[implicit-any-empty-container]
        self.source_lines, self.provenance = {}, provenance
        return {
            "op": "load",
            "status": "ok",
            **provenance,
            "document_count": len(documents),
        }

    # pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
    def occurrence(self, document, occurrence) -> dict:
        name = self.document_paths[id(document)]
        if name not in self.source_lines:
            self.source_lines[name] = _lines(
                # pyrefly: ignore[bad-argument-type]
                _source_path(self.root, name),
                # pyrefly: ignore[missing-attribute]
                self.index.metadata.text_document_encoding,
            )
        encoding = (
            document.position_encoding
            or self.provenance["position_encoding_override"]
            or 0
        )
        return {
            "path": name,
            "range": _range(occurrence.range, self.source_lines[name], encoding),
            "native_range": list(occurrence.range),
            "position_encoding": document.position_encoding,
            "symbol": occurrence.symbol,
            "symbol_roles": occurrence.symbol_roles,
        }

    # pyrefly: ignore[implicit-any-type-argument]
    def references(self, request: dict) -> dict:
        if self.index is None:
            raise ConsumerError(
                "not_loaded", "Load an index before querying references"
            )
        path, line, column = request["path"], request["line"], request["column"]
        if (
            not isinstance(path, str)
            or type(line) is not int
            or type(column) is not int
            or line < 1
            or column < 1
        ):
            raise ConsumerError(
                "invalid_request",
                "path must be a string and line/column must be positive integers",
            )
        path = _canonical_path(path)
        document = self.documents.get(path)
        if document is None:
            raise ConsumerError("missing_document", f"Document not in index: {path}")
        definitions = []
        for occ in document.occurrences:
            if occ.symbol_roles & 1:
                item = self.occurrence(document, occ)
                if item["range"]["start"] == {"line": line, "column": column}:
                    definitions.append(item)
        symbols = {item["symbol"] for item in definitions if item["symbol"]}
        if not symbols:
            raise ConsumerError(
                "missing_definition", f"No definition at {path}:{line}:{column}"
            )
        if len(symbols) != 1:
            raise ConsumerError(
                "ambiguous_definition",
                f"Multiple symbols at {path}:{line}:{column}: {sorted(symbols)}",
            )
        symbol = next(iter(symbols))
        occurrences = []
        for other in self.index.documents:
            if symbol.startswith("local ") and self.document_paths[id(other)] != path:
                continue
            for occ in other.occurrences:
                if occ.symbol == symbol:
                    occurrences.append(self.occurrence(other, occ))
        return {
            "op": "references",
            "status": "ok",
            **self.provenance,
            "symbol": symbol,
            "definition": next(
                item for item in definitions if item["symbol"] == symbol
            ),
            "occurrences": occurrences,
        }

    # pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
    def handle(self, request) -> dict:
        op = request.get("op") if isinstance(request, dict) else None
        try:
            if not isinstance(request, dict):
                raise ConsumerError("invalid_request", "Request must be a JSON object")
            if op == "load":
                return self.load(request)
            if op == "references":
                return self.references(request)
            raise ConsumerError("unknown_operation", f"Unknown operation: {op!r}")
        except ConsumerError as exc:
            return {
                "op": op,
                "status": "error",
                **self.provenance,
                "error": {"code": exc.code, "message": str(exc)},
            }
        except (KeyError, TypeError, ValueError, OSError) as exc:
            return {
                "op": op,
                "status": "error",
                **self.provenance,
                "error": {"code": "request_error", "message": str(exc)},
            }
        except Exception as exc:  # noqa: BLE001 - a producer failure must not end the session
            # Parse errors from protobuf and other producer failures must be explicit
            # without ending the persistent session.
            return {
                "op": op,
                "status": "error",
                **self.provenance,
                "error": {"code": "consumer_error", "message": str(exc)},
            }


# pyrefly: ignore[implicit-any-parameter]
def serve(consumer: Consumer, input_stream, output_stream) -> None:
    for line in input_stream:
        try:
            request = json.loads(line)
        except (ValueError, TypeError) as exc:
            response = {
                "op": None,
                "status": "error",
                "error": {"code": "invalid_json", "message": str(exc)},
            }
        else:
            response = consumer.handle(request)
        output_stream.write(json.dumps(response, ensure_ascii=True) + "\n")
        output_stream.flush()


# pyrefly: ignore[implicit-any-parameter]
def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scip-bindings",
        required=True,
        help="Directory containing generated scip_pb2.py",
    )
    args = parser.parse_args(argv)
    sys.path.insert(0, str(Path(args.scip_bindings).resolve()))
    try:
        bindings = importlib.import_module("scip_pb2")
        from google.protobuf.json_format import MessageToDict
    except ImportError as exc:
        print(f"Cannot import SCIP bindings or protobuf: {exc}", file=sys.stderr)
        return 1
    serve(
        Consumer(
            bindings.Index,
            # pyrefly: ignore[implicit-any-lambda]
            lambda message: MessageToDict(
                message, preserving_proto_field_name=True, use_integers_for_enums=True
            ),
        ),
        sys.stdin,
        sys.stdout,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
