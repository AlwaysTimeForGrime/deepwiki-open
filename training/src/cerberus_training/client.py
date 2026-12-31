"""Async HTTP client for a llama-server hosting the Guardian GGUF."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Self

import httpx
import httpx2
from openai import AsyncOpenAI


@dataclass(frozen=True)
class Decision:
    """Parsed and validated Guardian decision."""

    decision: str | None
    reason: str
    valid: bool
    error: str = ""


def parse_decision(content: str) -> Decision:
    """Parse and validate Guardian's strict JSON response."""
    text = content.strip()
    try:
        # pyrefly: ignore[explicit-any-use]
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        return Decision(
            decision=None,
            reason="",
            valid=False,
            error=f"invalid JSON: {exc.msg}",
        )

    if not isinstance(payload, dict):
        return Decision(
            decision=None,
            reason="",
            valid=False,
            error="response is not a JSON object",
        )

    # pyrefly: ignore[partially-unknown-type]
    reason = payload.get("reason")
    # pyrefly: ignore[partially-unknown-type]
    decision = payload.get("decision")
    if not isinstance(reason, str):
        return Decision(
            decision=None,
            reason="",
            valid=False,
            error="missing or non-string reason",
        )
    # pyrefly: ignore[unknown-argument-type]
    if decision not in ("approve", "deny"):
        return Decision(
            decision=None,
            reason=reason,
            valid=False,
            error="decision must be 'approve' or 'deny'",
        )
    # pyrefly: ignore[partially-unknown-type]
    extra = set(payload) - {"reason", "decision"}
    # pyrefly: ignore[implicit-bool]
    if extra:
        return Decision(
            decision=None,
            reason=reason,
            valid=False,
            # pyrefly: ignore[partially-unknown-type]
            error=f"unexpected fields: {sorted(extra)}",
        )

    return Decision(decision=decision, reason=reason, valid=True)


class GuardianClient:
    """Thin OpenAI-compatible async client for llama-server."""

    def __init__(
        self,
        base_url: str,
        model: str = "guardian",
        timeout: float = 300.0,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        openai_client: AsyncOpenAI | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._token_client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            transport=transport,
            trust_env=False,
        )
        # pyrefly: ignore[implicit-bool]
        self._openai = openai_client or AsyncOpenAI(
            base_url=f"{self.base_url}/v1",
            api_key="not-needed",
            timeout=timeout,
            http_client=httpx2.AsyncClient(timeout=timeout, trust_env=False),
        )

    async def aclose(self) -> None:
        """Close the underlying async HTTP clients."""
        # pyrefly: ignore[partially-unknown-type]
        await self._token_client.aclose()
        # pyrefly: ignore[partially-unknown-type]
        await self._openai.close()

    async def __aenter__(self) -> Self:
        """Return this client for use as an async context manager."""
        return self

    async def __aexit__(self, *args: object) -> None:
        """Close the client when leaving an async context manager."""
        # pyrefly: ignore[partially-unknown-type]
        await self.aclose()

    async def count_tokens(self, text: str) -> int:
        """Count tokens using the server tokenizer endpoint."""
        # pyrefly: ignore[partially-unknown-type]
        response = await self._token_client.post(
            "/tokenize",
            json={"content": text, "add_special": False},
        )
        # pyrefly: ignore[unused-call-result]
        response.raise_for_status()
        # pyrefly: ignore[explicit-any-use]
        return len(response.json()["tokens"])

    async def complete(
        self,
        system_prompt: str,
        user_text: str,
        *,
        temperature: float = 0.5,
        max_tokens: int = 256,
        top_k: int = 1,
        top_p: float = 1.0,
        repeat_penalty: float = 1.0,
        sampling_seed: int = 42,
    ) -> str:
        """Request one chat completion and return its raw content."""
        response = await self._openai.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_text},
            ],
            temperature=temperature,
            max_tokens=max_tokens,
            extra_body={
                "top_k": top_k,
                "top_p": top_p,
                "repeat_penalty": repeat_penalty,
                "seed": sampling_seed,
            },
        )
        return response.choices[0].message.content or ""
