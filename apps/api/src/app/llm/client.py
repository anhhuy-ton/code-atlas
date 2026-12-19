"""The one place that talks to Ollama, through its OpenAI-compatible API."""

from collections.abc import AsyncIterator
from functools import lru_cache

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessageParam

from app.config import get_settings

# How many texts go to Ollama in one embeddings request.
EMBED_BATCH_SIZE = 32


@lru_cache
def get_client() -> AsyncOpenAI:
    settings = get_settings()

    return AsyncOpenAI(base_url=settings.ollama_base_url, api_key="ollama", timeout=120.0)


async def embed(texts: list[str], batch_size: int = EMBED_BATCH_SIZE) -> list[list[float]]:
    """Embed texts in batches. Returns one vector per text, in the same order."""
    model = get_settings().embedding_model
    client = get_client()
    vectors: list[list[float]] = []

    for start in range(0, len(texts), batch_size):
        batch = texts[start : start + batch_size]

        res = await client.embeddings.create(model=model, input=batch)
        vectors.extend(item.embedding for item in sorted(res.data, key=lambda d: d.index))

    return vectors


async def chat(messages: list[ChatCompletionMessageParam], temperature: float = 0.0) -> str:
    """Send a conversation and wait for the whole reply."""
    res = await get_client().chat.completions.create(
        model=get_settings().chat_model, messages=messages, temperature=temperature
    )

    return res.choices[0].message.content or ""


async def chat_stream(
    messages: list[ChatCompletionMessageParam], temperature: float = 0.0
) -> AsyncIterator[str]:
    """Send a conversation and yield the reply piece by piece as it is generated."""
    stream = await get_client().chat.completions.create(
        model=get_settings().chat_model, messages=messages, temperature=temperature, stream=True
    )

    async for chunk in stream:
        if chunk.choices and (delta := chunk.choices[0].delta.content):
            yield delta
