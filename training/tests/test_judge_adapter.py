"""Tests for the OpenAI-compatible judge adapter (no network)."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cerberus_training.adapters.mlflow.judge import (
    JudgeError,
    OpenAiCompatibleJudge,
)
from cerberus_training.diagnostics import load_judge_criterion
from cerberus_training.ports.diagnostics import JudgeRequest


class FakeCompletions:
    def __init__(self, content: str | None = None, *, error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.calls: list[dict[str, object]] = []

    def create(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=self.content)
                )
            ]
        )


class FakeClient:
    def __init__(self, completions: FakeCompletions) -> None:
        self.chat = SimpleNamespace(completions=completions)


def _request() -> JudgeRequest:
    criterion = load_judge_criterion()
    return JudgeRequest(
        criterion=criterion,
        payload={
            "system_prompt": "POLICY",
            "proposed_call": "read a file",
            "decision": "approve",
            "reason": "allowed by policy",
        },
    )


def test_judge_adapter_sends_rubric_payload_and_parses_json() -> None:
    completions = FakeCompletions(
        json.dumps({"value": True, "rationale": "grounded in policy"})
    )
    judge = OpenAiCompatibleJudge(
        model="gpt-5.4-mini",
        base_url="https://api.openai.com/v1",
        client=FakeClient(completions),
    )

    result = judge.judge(_request())

    assert result.value is True
    assert result.rationale == "grounded in policy"
    assert len(completions.calls) == 1
    call = completions.calls[0]
    assert call["model"] == "gpt-5.4-mini"
    assert "max_completion_tokens" in call
    assert "max_tokens" not in call
    messages = call["messages"]
    assert isinstance(messages, list)
    rendered = json.dumps(messages, ensure_ascii=False)
    assert "rationale_grounding" in rendered or "rationale" in rendered.lower()
    assert "read a file" in rendered
    user_message = messages[1]["content"]
    assert "expected" not in user_message.lower()


def test_judge_adapter_rejects_malformed_response() -> None:
    completions = FakeCompletions("not-json")
    judge = OpenAiCompatibleJudge(
        model="gpt-5.4-mini",
        base_url="https://api.openai.com/v1",
        client=FakeClient(completions),
    )
    with pytest.raises(JudgeError):
        judge.judge(_request())


def test_judge_adapter_redacts_provider_errors() -> None:
    secret = "sk-proj-supersecretjudgekey1234567890"
    completions = FakeCompletions(error=RuntimeError(f"bad key {secret}"))
    judge = OpenAiCompatibleJudge(
        model="gpt-5.4-mini",
        base_url="https://api.openai.com/v1",
        client=FakeClient(completions),
    )
    with pytest.raises(JudgeError) as excinfo:
        judge.judge(_request())
    assert secret not in str(excinfo.value)
    assert "<redacted>" in str(excinfo.value)


def test_hosted_judge_requires_credentials_but_loopback_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    hosted = OpenAiCompatibleJudge(
        model="gpt-5.4-mini",
        base_url="https://api.openai.com/v1",
    )
    with pytest.raises(JudgeError):
        hosted.judge(_request())

    completions = FakeCompletions(
        json.dumps({"value": False, "rationale": "not grounded"})
    )
    local = OpenAiCompatibleJudge(
        model="local-judge",
        base_url="http://127.0.0.1:9000/v1",
        client=FakeClient(completions),
    )
    result = local.judge(_request())
    assert result.value is False


def test_judge_adapter_has_no_import_time_mlflow_dependency() -> None:
    path = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "cerberus_training"
        / "adapters"
        / "mlflow"
        / "judge.py"
    )
    tree = ast.parse(path.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            roots.add(node.module.split(".")[0])
    assert "mlflow" not in roots
    assert "litellm" not in roots
