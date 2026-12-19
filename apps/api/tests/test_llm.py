from collections.abc import AsyncIterator
from types import SimpleNamespace

import httpx
import pytest

from app.config import get_settings
from app.db.models import EMBEDDING_DIM
from app.llm import client as llm


def ollama_running() -> bool:
    try:
        httpx.get(f"{get_settings().ollama_base_url}/models", timeout=1.0).raise_for_status()
    except httpx.HTTPError:
        return False
    return True


needs_ollama = pytest.mark.skipif(not ollama_running(), reason="Ollama is not running")


@pytest.fixture(autouse=True)
async def fresh_client() -> AsyncIterator[None]:
    # Each async test runs in its own event loop, and a client must not outlive its loop:
    # start with no cached client, and close the one the test made before its loop ends.
    llm.get_client.cache_clear()
    yield
    if llm.get_client.cache_info().currsize:
        await llm.get_client().close()
        llm.get_client.cache_clear()


# Unit test: no Ollama, a fake client that records each request.


class FakeEmbeddings:
    def __init__(self) -> None:
        self.batches: list[list[str]] = []

    async def create(self, model: str, input: list[str]) -> SimpleNamespace:
        self.batches.append(input)
        # Return items in reverse order, to prove embed() sorts them by index.
        items = [
            SimpleNamespace(index=i, embedding=[float(len(text))]) for i, text in enumerate(input)
        ]
        return SimpleNamespace(data=list(reversed(items)))


@pytest.mark.anyio
async def test_embed_batches_and_keeps_order(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeEmbeddings()
    monkeypatch.setattr(llm, "get_client", lambda: SimpleNamespace(embeddings=fake))

    vectors = await llm.embed(["a", "bb", "ccc", "dddd", "eeeee"], batch_size=2)

    assert [len(b) for b in fake.batches] == [2, 2, 1]
    assert vectors == [[1.0], [2.0], [3.0], [4.0], [5.0]]


@pytest.mark.anyio
async def test_embed_empty_makes_no_request(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeEmbeddings()
    monkeypatch.setattr(llm, "get_client", lambda: SimpleNamespace(embeddings=fake))

    assert await llm.embed([]) == []
    assert fake.batches == []


# Integration tests: real Ollama, skipped when it is down.


@needs_ollama
@pytest.mark.anyio
async def test_embed_real() -> None:
    vectors = await llm.embed(["def add(a, b): return a + b", "class User: pass"])

    assert len(vectors) == 2
    assert all(len(v) == EMBEDDING_DIM for v in vectors)


@needs_ollama
@pytest.mark.anyio
async def test_chat_real() -> None:
    reply = await llm.chat([{"role": "user", "content": "Reply with the single word: pong"}])

    assert "pong" in reply.lower()


@needs_ollama
@pytest.mark.anyio
async def test_chat_stream_real() -> None:
    messages = [{"role": "user", "content": "Count from 1 to 5, separated by spaces."}]
    pieces = [piece async for piece in llm.chat_stream(messages)]

    assert len(pieces) > 1
    assert "1" in "".join(pieces)
