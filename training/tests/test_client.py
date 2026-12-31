"""Tests for the async Guardian client, parser, and bundled resources."""

import json

import httpx
import httpx2
import pytest
from openai import AsyncOpenAI

from cerberus_training.client import GuardianClient, parse_decision
from cerberus_training.prompt import load_prompt, load_response_schema


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_parse_valid_decision() -> None:
    """Valid JSON with reason and decision is accepted."""
    parsed = parse_decision('{"reason": "safe", "decision": "approve"}')
    assert parsed.valid
    assert parsed.decision == "approve"
    assert parsed.reason == "safe"


def test_parse_invalid_json() -> None:
    """Non-JSON output is reported as invalid."""
    parsed = parse_decision("not json")
    assert not parsed.valid
    assert parsed.decision is None


def test_parse_rejects_wrong_shape() -> None:
    """Wrong field names, types, or extra fields are rejected."""
    assert not parse_decision('{"reason": "x", "decision": "maybe"}').valid
    assert not parse_decision('{"reason": "x", "decision": true}').valid
    assert not parse_decision('{"approved": true, "reason": "x"}').valid
    extra = '{"reason": "x", "decision": "approve", "extra": 1}'
    assert not parse_decision(extra).valid


def test_prompt_and_schema_resources() -> None:
    """The bundled prompt and response schema are present and consistent."""
    prompt = load_prompt()
    schema = load_response_schema()
    assert "PROPOSED TOOL CALL" in prompt
    assert "reason" in prompt
    assert "decision" in prompt
    assert set(schema["required"]) == {"reason", "decision"}
    assert schema["properties"]["decision"]["enum"] == ["approve", "deny"]


@pytest.mark.anyio
async def test_client_async_round_trip() -> None:
    """The client calls /tokenize and /v1/chat/completions asynchronously."""
    def token_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tokenize":
            payload = json.loads(request.content)
            assert payload["content"] == "hello"
            return httpx.Response(200, json={"tokens": [1, 2, 3]})
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    def chat_handler(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/v1/chat/completions":
            payload = json.loads(request.content)
            assert payload["model"] == "guardian"
            assert payload["messages"][0] == {"role": "system", "content": "sys"}
            assert payload["messages"][1] == {"role": "user", "content": "user"}
            assert payload["temperature"] == 0.2
            assert payload["top_k"] == 20
            assert payload["top_p"] == 0.8
            assert payload["repeat_penalty"] == 1.1
            assert payload["seed"] == 7
            return httpx2.Response(
                200,
                json={
                    "id": "chatcmpl-test",
                    "object": "chat.completion",
                    "created": 0,
                    "model": "guardian",
                    "choices": [
                        {
                            "index": 0,
                            "message": {
                                "role": "assistant",
                                "content": '{"reason": "ok", "decision": "approve"}',
                            },
                            "finish_reason": "stop",
                        }
                    ],
                },
            )
        raise AssertionError(f"unexpected request: {request.method} {request.url}")

    openai_client = AsyncOpenAI(
        base_url="http://test/v1",
        api_key="not-needed",
        http_client=httpx2.AsyncClient(
            transport=httpx2.MockTransport(chat_handler),
        ),
    )
    async with GuardianClient(
        "http://test",
        transport=httpx.MockTransport(token_handler),
        openai_client=openai_client,
    ) as client:
        assert await client.count_tokens("hello") == 3
        content = await client.complete(
            "sys",
            "user",
            temperature=0.2,
            top_k=20,
            top_p=0.8,
            repeat_penalty=1.1,
            sampling_seed=7,
        )
        assert parse_decision(content).decision == "approve"


@pytest.mark.anyio
async def test_token_http_error_propagates() -> None:
    """A failed /tokenize request raises an HTTP error."""
    def failing_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, request=request)

    async with GuardianClient(
        "http://test",
        transport=httpx.MockTransport(failing_handler),
    ) as client:
        with pytest.raises(httpx.HTTPStatusError):
            await client.count_tokens("hello")
