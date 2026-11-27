"""Validated loading and auditing for the legacy flat query dataset."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .models import CodeSpan, Query


class QueryRecord(BaseModel):
    """One record in the legacy ``query/file/doc_start/start/end`` format."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    query: str
    file: str
    doc_start: int
    start: int
    end: int

    @field_validator("query", "file")
    @classmethod
    def value_must_not_be_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("query and file must not be empty")
        return value

    @model_validator(mode="after")
    def validate_span(self) -> "QueryRecord":
        CodeSpan(file=self.file, start_line=self.start, end_line=self.end)
        if self.doc_start < 1:
            raise ValueError("doc_start must be positive")
        return self

    def to_query(self, query_id: str) -> Query:
        return Query(
            id=query_id,
            text=self.query,
            target=CodeSpan(file=self.file, start_line=self.start, end_line=self.end),
            origin="legacy",
        )


class QueryDataset(BaseModel):
    """Immutable, validated query records and their canonical content digest."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    records: tuple[QueryRecord, ...] = Field(default_factory=tuple)

    @classmethod
    def from_records(cls, records: Sequence[QueryRecord | Mapping[str, Any]]) -> "QueryDataset":
        return cls(records=tuple(record if isinstance(record, QueryRecord) else QueryRecord.model_validate(record) for record in records))

    @classmethod
    def from_json(cls, payload: str) -> "QueryDataset":
        decoded = json.loads(payload)
        if not isinstance(decoded, list):
            raise ValueError("query JSON must contain a list of records")
        return cls.from_records(decoded)

    @classmethod
    def load(cls, path: str | Path) -> "QueryDataset":
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    @property
    def queries(self) -> tuple[Query, ...]:
        return tuple(record.to_query(f"q-{index:04d}") for index, record in enumerate(self.records, 1))

    @property
    def digest(self) -> str:
        canonical = [record.model_dump(mode="json") for record in self.records]
        encoded = json.dumps(canonical, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    @property
    def content_digest(self) -> str:
        return self.digest

    def audit_leakage(self, identifiers: Iterable[str]) -> tuple[int, ...]:
        terms = tuple(sorted({identifier for identifier in identifiers if identifier}))
        return tuple(
            index
            for index, record in enumerate(self.records)
            if any(identifier in record.query for identifier in terms)
        )
