"""Versioned local artifacts for offline-first evaluation runs."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from diskcache import Cache


@dataclass(frozen=True, slots=True)
class CacheKey:
    kind: str
    payload: dict[str, Any]
    schema_version: int = 1

    @property
    def digest(self) -> str:
        encoded = json.dumps(
            {"kind": self.kind, "payload": self.payload, "schema_version": self.schema_version},
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()


class FileArtifactStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def path_for(self, key: CacheKey) -> Path:
        return self.root / key.kind / f"{key.digest}.json"

    def put_json(self, key: CacheKey, value: Any) -> Path:
        path = self.path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value, sort_keys=True), encoding="utf-8")
        temporary.replace(path)
        return path

    def get_json(self, key: CacheKey) -> Any | None:
        path = self.path_for(key)
        if not path.exists():
            return None
        return json.loads(path.read_text(encoding="utf-8"))


class DiskCacheArtifactStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.cache = Cache(str(self.root))

    @staticmethod
    def _cache_key(key: CacheKey) -> tuple[str, str, int, str]:
        return ("cerberus_bench.CacheKey", key.kind, key.schema_version, key.digest)

    def put_json(self, key: CacheKey, value: Any) -> None:
        encoded = json.dumps(value, sort_keys=True)
        self.cache.set(self._cache_key(key), json.loads(encoded))

    def get_json(self, key: CacheKey) -> Any | None:
        return self.cache.get(self._cache_key(key), default=None)

    def clear(self) -> None:
        self.cache.clear()

    def close(self) -> None:
        self.cache.close()
