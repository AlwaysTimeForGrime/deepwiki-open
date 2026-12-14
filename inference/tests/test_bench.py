import json

import httpx
import pytest

from inference.bench import group, split_document, trim_document


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_client() -> httpx.AsyncClient:
    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/tokenize":
            content = json.loads(request.content)["content"]
            return httpx.Response(200, json={"tokens": [0] * (len(content) // 4)})
        return httpx.Response(200, json={"results": []})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


@pytest.mark.anyio
async def test_trim_respects_budget() -> None:
    async with make_client() as client:
        text = "x" * 400
        trimmed = await trim_document(client, "http://test", text, 40)
        assert len(trimmed) <= 160
        assert await await_token_count(client, trimmed) <= 40


@pytest.mark.anyio
async def test_trim_zero_is_noop() -> None:
    async with make_client() as client:
        text = "x" * 400
        assert await trim_document(client, "http://test", text, 0) == text


@pytest.mark.anyio
async def test_split_stays_under_limit() -> None:
    async with make_client() as client:
        text = "y" * 4000
        parts = await split_document(client, "http://test", text, 300, 0)
        assert "".join(parts) == text
        for part in parts:
            assert await await_token_count(client, part) <= 300


def test_group_sizes() -> None:
    documents = [str(i) for i in range(20)]
    grouped = group(documents, 4)
    assert len(grouped) == 5
    assert all(len(item) == 4 for item in grouped)


async def await_token_count(client: httpx.AsyncClient, text: str) -> int:
    from inference.bench import token_count

    return await token_count(client, "http://test", text)
