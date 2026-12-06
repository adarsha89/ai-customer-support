"""Ollama prompt-cache hits reach usage metadata (and so the cache_hit_ratio score).

Mocking plan: Ollama's HTTP API is replaced with httpx.MockTransport returning fixed NDJSON
lines in Ollama's wire format, so the real ollama-python and langchain-ollama parsing
runs and no socket is opened. The last test is an opt-in check against a real Ollama.
"""

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage

from app.agent import TurnUsage, _add_usage
from app.config import Settings
from app.llm import get_chat_model
from app.ollama_cache import CacheAwareChatOllama

MODEL = "qwen2.5:14b-instruct"


def ollama_lines(**final: Any) -> list[dict[str, Any]]:
    """A streamed /api/chat reply: one content chunk, then the final 'done' chunk."""
    created = "2026-12-04T10:00:00Z"
    return [
        {"model": MODEL, "created_at": created, "done": False,
         "message": {"role": "assistant", "content": "Hello"}},
        {"model": MODEL, "created_at": created, "done": True, "done_reason": "stop",
         "message": {"role": "assistant", "content": ""},
         "prompt_eval_count": 555, "eval_count": 3, **final},
    ]  # fmt: skip


def transport(lines: list[dict[str, Any]], seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = "".join(json.dumps(line) + "\n" for line in lines)
        return httpx.Response(200, text=body, headers={"content-type": "application/x-ndjson"})

    return httpx.MockTransport(handler)


Factory = Callable[..., tuple[CacheAwareChatOllama, list[httpx.Request]]]


@pytest.fixture
def model() -> Factory:
    def build(**final: Any) -> tuple[CacheAwareChatOllama, list[httpx.Request]]:
        seen: list[httpx.Request] = []
        llm = CacheAwareChatOllama(
            model=MODEL,
            base_url="http://ollama.test",
            client_kwargs={"transport": transport(ollama_lines(**final), seen)},
        )
        return llm, seen

    return build


def test_invoke_reports_cached_prompt_tokens(model: Factory) -> None:
    llm, seen = model(prompt_eval_cached_count=554)

    msg = llm.invoke("hi")

    assert msg.content == "Hello"
    assert msg.usage_metadata == {
        "input_tokens": 555,
        "output_tokens": 3,
        "total_tokens": 558,
        "input_token_details": {"cache_read": 554},
    }
    # The cache-aware client still uses ChatOllama's configured host and transport.
    assert [str(r.url) for r in seen] == ["http://ollama.test/api/chat"]


async def test_ainvoke_reports_cached_prompt_tokens(model: Factory) -> None:
    llm, _ = model(prompt_eval_cached_count=554)

    msg = await llm.ainvoke("hi")

    assert msg.usage_metadata is not None
    assert msg.usage_metadata["input_token_details"] == {"cache_read": 554}


def test_stream_reports_cached_prompt_tokens(model: Factory) -> None:
    llm, _ = model(prompt_eval_cached_count=554)

    chunks = list(llm.stream("hi"))
    merged = chunks[0]
    for chunk in chunks[1:]:
        merged += chunk

    assert merged.usage_metadata is not None
    assert merged.usage_metadata["input_token_details"] == {"cache_read": 554}


async def test_astream_reports_cached_prompt_tokens(model: Factory) -> None:
    llm, _ = model(prompt_eval_cached_count=554)

    cached = [
        c.usage_metadata["input_token_details"]["cache_read"]
        async for c in llm.astream("hi")
        if c.usage_metadata and "input_token_details" in c.usage_metadata
    ]

    assert cached == [554]


def test_cold_cache_reports_zero(model: Factory) -> None:
    llm, _ = model(prompt_eval_cached_count=0)

    msg = llm.invoke("hi")

    assert msg.usage_metadata is not None
    assert msg.usage_metadata["input_token_details"] == {"cache_read": 0}


def test_ollama_without_cached_count_leaves_usage_unchanged(model: Factory) -> None:
    # Older Ollama servers don't send the field: no made-up cache numbers.
    llm, _ = model()

    msg = llm.invoke("hi")

    assert msg.usage_metadata == {"input_tokens": 555, "output_tokens": 3, "total_tokens": 558}


def test_turn_usage_ratio_uses_ollama_cache_hits(model: Factory) -> None:
    # The value the agent sends to Langfuse as the cache_hit_ratio score.
    llm, _ = model(prompt_eval_cached_count=444)
    msg = llm.invoke("hi")
    assert isinstance(msg, AIMessage)

    usage = _add_usage(TurnUsage(), msg)

    assert usage.cached_input_tokens == 444
    assert usage.cache_hit_ratio == pytest.approx(444 / 555)


def test_factory_builds_cache_aware_ollama_model() -> None:
    llm = get_chat_model(Settings(_env_file=None))

    assert isinstance(llm, CacheAwareChatOllama)
    assert (llm.model, llm.keep_alive, llm.client_kwargs) == (MODEL, "30m", {"timeout": 60.0})


@pytest.mark.integration
@pytest.mark.enable_socket
def test_real_ollama_reports_cache_hits_on_repeat_prompt() -> None:
    """Run: uv run pytest -m integration tests/test_ollama_cache.py (needs `ollama serve`)."""
    llm = CacheAwareChatOllama(model=MODEL, num_predict=1, keep_alive="5m")
    messages = [("system", "You are a support agent for Acme. " * 60), ("user", "hi")]

    llm.invoke(messages)  # warms the KV cache
    msg = llm.invoke(messages)

    assert msg.usage_metadata is not None
    cached = msg.usage_metadata["input_token_details"]["cache_read"]
    assert 0 < cached <= msg.usage_metadata["input_tokens"]
