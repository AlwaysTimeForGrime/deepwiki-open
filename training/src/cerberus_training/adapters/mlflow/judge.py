"""OpenAI-compatible judge adapter (lazy provider import, no MLflow import)."""

from __future__ import annotations

import json
import os
from typing import Any
from urllib.parse import urlparse

from cerberus_training.adapters.mlflow.client import redact_error_text, sanitize_uri
from cerberus_training.ports.diagnostics import (
    JudgeError,
    JudgePort,
    JudgeRequest,
    JudgeResult,
)

_LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _strip_code_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()
    if len(lines) >= 2 and lines[-1].strip() == "```":
        return "\n".join(lines[1:-1]).strip()
    return "\n".join(lines[1:]).strip()


def _parse_judge_content(content: str) -> JudgeResult:
    try:
        payload = json.loads(_strip_code_fence(content))
    except json.JSONDecodeError as exc:
        raise JudgeError("malformed judge response: invalid JSON") from exc
    if not isinstance(payload, dict):
        raise JudgeError("malformed judge response: expected JSON object")
    value = payload.get("value")
    rationale = payload.get("rationale")
    if not isinstance(value, bool) or not isinstance(rationale, str):
        raise JudgeError(
            "malformed judge response: expected boolean value and string rationale"
        )
    return JudgeResult(value=value, rationale=rationale)


class OpenAiCompatibleJudge(JudgePort):
    """Explicit, opt-in judge using an OpenAI-compatible chat endpoint."""

    def __init__(
        self,
        *,
        model: str,
        base_url: str,
        timeout: float = 30.0,
        api_key_env: str = "OPENAI_API_KEY",
        client: Any | None = None,
    ) -> None:
        self.model = model.strip()
        self.base_url = base_url.rstrip("/")
        self.timeout = float(timeout)
        self.api_key_env = api_key_env
        self._client = client

    # pyrefly: ignore[explicit-any]
    def _resolve_client(self) -> Any:
        if self._client is not None:
            return self._client
        api_key = os.environ.get(self.api_key_env)
        host = urlparse(self.base_url).hostname or ""
        if not api_key and host not in _LOOPBACK_HOSTS:
            raise JudgeError(
                f"missing {self.api_key_env} for judge endpoint "
                f"{sanitize_uri(self.base_url)}"
            )
        from openai import OpenAI  # pylint: disable=import-outside-toplevel

        self._client = OpenAI(
            api_key=api_key or "not-needed",
            base_url=self.base_url,
            timeout=self.timeout,
            max_retries=0,
        )
        return self._client

    def _messages(self, request: JudgeRequest) -> list[dict[str, str]]:
        system = (
            f"{request.criterion.rubric}\n\n"
            "Return only a JSON object with keys 'value' (boolean) and "
            "'rationale' (string)."
        )
        user = json.dumps(
            {
                "criterion": request.criterion.name,
                "criterion_version": request.criterion.version,
                "input": dict(request.payload),
            },
            ensure_ascii=False,
        )
        return [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ]

    def judge(self, request: JudgeRequest) -> JudgeResult:
        client = self._resolve_client()
        try:
            response = client.chat.completions.create(
                model=self.model,
                messages=self._messages(request),
                temperature=0.0,
                max_completion_tokens=512,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise JudgeError(
                f"judge call failed: {redact_error_text(str(exc))}"
            ) from exc
        try:
            content = response.choices[0].message.content
        except Exception as exc:  # pylint: disable=broad-exception-caught
            raise JudgeError("malformed judge response: missing content") from exc
        return _parse_judge_content(str(content or ""))
