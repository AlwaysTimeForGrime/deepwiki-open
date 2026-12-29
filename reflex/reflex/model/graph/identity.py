"""Canonical opaque strings for logical node identities on the wire."""

import json

from .records import NodeKey


def encode_node_key(key: NodeKey) -> str:
    return json.dumps(key, ensure_ascii=False, separators=(",", ":"))


def decode_node_key(token: str) -> NodeKey:
    try:
        parts: object = json.loads(token)
    except (ValueError, RecursionError) as error:
        raise ValueError("malformed nodeKey") from error
    if not isinstance(parts, list) or not parts or not isinstance(parts[0], str):
        raise ValueError("malformed nodeKey")
    key: list[int | str] = []
    for part in parts:
        if isinstance(part, str) and part:
            key.append(part)
        elif type(part) is int and -(2**63) <= part < 2**63:
            key.append(part)
        else:
            raise ValueError("malformed nodeKey")
    return tuple(key)


__all__ = ["decode_node_key", "encode_node_key"]
