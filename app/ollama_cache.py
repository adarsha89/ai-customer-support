"""Report Ollama's prompt-cache hits as LangChain `input_token_details.cache_read`.

Ollama returns `prompt_eval_cached_count` (prompt tokens reused from the KV cache) on
the final chat chunk. Two layers drop it before the app can see it:

1. `ollama.ChatResponse` (ollama-python 0.6.x) has no such field, so pydantic discards it.
2. `langchain_ollama.ChatOllama` only maps `prompt_eval_count`/`eval_count` to usage.

Without it, `TurnUsage.cache_hit_ratio` and the Langfuse score are always 0.0.
`prompt_eval_count` already counts ALL prompt tokens (cached included), so
`cache_read / input_tokens` is the real hit ratio.

Both fixes hook private APIs of those libraries; tests/test_ollama_cache.py pins the
behaviour so an upgrade that changes them fails loudly instead of silently reporting 0.
"""

from collections.abc import AsyncIterator, Iterator
from typing import Any, Self

from langchain_core.messages import AIMessageChunk
from langchain_core.messages.ai import InputTokenDetails, UsageMetadata
from langchain_core.outputs import ChatGenerationChunk
from langchain_ollama import ChatOllama
from ollama import AsyncClient, ChatResponse, Client
from pydantic import model_validator

CACHED_COUNT_KEY = "prompt_eval_cached_count"


class _ChatResponseWithCache(ChatResponse):
    prompt_eval_cached_count: int | None = None


def _with_cache_field(cls: Any) -> Any:
    return _ChatResponseWithCache if cls is ChatResponse else cls


class _CacheAwareClient(Client):
    def _request(self, cls: Any, *args: Any, **kwargs: Any) -> Any:
        return super()._request(_with_cache_field(cls), *args, **kwargs)


class _CacheAwareAsyncClient(AsyncClient):
    async def _request(self, cls: Any, *args: Any, **kwargs: Any) -> Any:
        return await super()._request(_with_cache_field(cls), *args, **kwargs)


def _add_cache_read(chunk: ChatGenerationChunk) -> ChatGenerationChunk:
    cached = (chunk.generation_info or {}).get(CACHED_COUNT_KEY)
    message = chunk.message
    if cached is None or not isinstance(message, AIMessageChunk) or not message.usage_metadata:
        return chunk
    usage: UsageMetadata = message.usage_metadata
    details: InputTokenDetails = {**usage.get("input_token_details", {}), "cache_read": cached}
    message.usage_metadata = {**usage, "input_token_details": details}
    return chunk


class CacheAwareChatOllama(ChatOllama):
    """ChatOllama whose usage metadata includes prompt-cache hits."""

    @model_validator(mode="after")
    def _use_cache_aware_clients(self) -> Self:
        # Runs after ChatOllama._set_clients built the clients from host, auth headers
        # and client_kwargs. Re-classing (no new state) keeps all of that configuration.
        self._client.__class__ = _CacheAwareClient
        self._async_client.__class__ = _CacheAwareAsyncClient
        return self

    # Both invoke and stream go through these two methods, so one hook covers all paths.
    def _iterate_over_stream(self, *args: Any, **kwargs: Any) -> Iterator[ChatGenerationChunk]:
        for chunk in super()._iterate_over_stream(*args, **kwargs):
            yield _add_cache_read(chunk)

    async def _aiterate_over_stream(
        self, *args: Any, **kwargs: Any
    ) -> AsyncIterator[ChatGenerationChunk]:
        async for chunk in super()._aiterate_over_stream(*args, **kwargs):
            yield _add_cache_read(chunk)
