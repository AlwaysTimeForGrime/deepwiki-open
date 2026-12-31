"""Bundled prompt and response schema resources."""

from __future__ import annotations

import json
from importlib.resources import files
from typing import Any


def load_prompt() -> str:
    """Load the bundled Guardian system prompt."""
    return (
        files("cerberus_training")
        .joinpath("resources")
        .joinpath("context_prompt.txt")
        .read_text(encoding="utf-8")
        .strip()
    )


# pyrefly: ignore[explicit-any]
def load_response_schema() -> dict[str, Any]:
    """Load the bundled Guardian JSON response schema."""
    text = (
        files("cerberus_training")
        .joinpath("resources")
        .joinpath("response.schema.json")
        .read_text(encoding="utf-8")
    )
    # pyrefly: ignore[no-any-return-explicit]
    return json.loads(text)
