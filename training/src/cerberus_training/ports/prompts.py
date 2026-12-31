"""Prompt registry port for Guardian prompts."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class PromptRef:
    """Reference to a versioned prompt."""

    name: str
    version: str | int
    template: str = ""
    alias: str | None = None
    sha256: str | None = None


class PromptPort(Protocol):
    """Guardian-owned prompt version/alias contract."""

    def ensure_prompt(
        self,
        *,
        name: str,
        template: str,
        commit_message: str | None = None,
        tags: Mapping[str, str] | None = None,
        alias: str | None = None,
        experiment: str | None = None,
    ) -> PromptRef | None:
        """Ensure the prompt template is registered and return its reference."""
        ...

    def load_prompt(
        self,
        name: str,
        *,
        version: str | int | None = None,
        alias: str | None = None,
    ) -> PromptRef | None:
        """Load a prompt version or alias."""
        ...
