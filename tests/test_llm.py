"""Step 2: the model factory passes each provider exactly the kwargs it understands."""

from typing import Any
from unittest.mock import MagicMock

import pytest
from pytest_mock import MockerFixture

from app.config import Settings
from app.llm import get_chat_model, get_embeddings

FAKE_KEY = "sk-test-not-a-real-key"


@pytest.fixture
def init_chat(mocker: MockerFixture) -> MagicMock:
    # Patch where it is LOOKED UP (app.llm), not where it is defined (langchain.chat_models).
    return mocker.patch("app.llm.init_chat_model", autospec=True)


@pytest.fixture
def init_emb(mocker: MockerFixture) -> MagicMock:
    return mocker.patch("app.llm.init_embeddings", autospec=True)


def ollama_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, **overrides)


def openai_settings(**overrides: Any) -> Settings:
    return Settings(_env_file=None, llm_provider="openai", openai_api_key=FAKE_KEY, **overrides)


# 7. Chat model: exact kwargs per provider.
def test_chat_model_ollama(init_chat: MagicMock, mocker: MockerFixture) -> None:
    ollama_cls = mocker.patch("app.llm.CacheAwareChatOllama", autospec=True)
    model = get_chat_model(ollama_settings())

    # The cache-aware subclass, not init_chat_model (plain ChatOllama drops cache hits).
    assert model is ollama_cls.return_value
    init_chat.assert_not_called()
    # Exact match: also proves NO api_key / timeout / max_retries are sent to Ollama.
    ollama_cls.assert_called_once_with(
        model="qwen2.5:14b-instruct",
        temperature=0.0,
        base_url="http://localhost:11434",
        client_kwargs={"timeout": 60.0},
        keep_alive="30m",
    )


def test_chat_model_openai(init_chat: MagicMock) -> None:
    get_chat_model(openai_settings(chat_model="gpt-5-mini"))

    init_chat.assert_called_once_with(
        "gpt-5-mini",
        model_provider="openai",
        temperature=0.0,
        api_key=FAKE_KEY,  # plain str for the SDK, unwrapped from SecretStr
        timeout=60.0,
        max_retries=2,
        model_kwargs={"prompt_cache_key": "ai-customer-support"},
    )


def test_chat_model_openai_without_cache_key(init_chat: MagicMock) -> None:
    get_chat_model(openai_settings(openai_prompt_cache_key=None))
    assert "model_kwargs" not in init_chat.call_args.kwargs


# 8. Embeddings: exact kwargs per provider.
def test_embeddings_ollama(init_emb: MagicMock) -> None:
    emb = get_embeddings(ollama_settings())

    assert emb is init_emb.return_value
    init_emb.assert_called_once_with(
        "nomic-embed-text", provider="ollama", base_url="http://localhost:11434"
    )


def test_embeddings_openai(init_emb: MagicMock) -> None:
    get_embeddings(openai_settings(embedding_model="text-embedding-3-small"))

    init_emb.assert_called_once_with(
        "text-embedding-3-small", provider="openai", api_key=FAKE_KEY, timeout=60.0
    )


# 9. The app path (no Settings passed) reads config through get_settings().
def test_factory_without_args_uses_get_settings(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    ollama_cls = mocker.patch("app.llm.CacheAwareChatOllama", autospec=True)
    monkeypatch.setenv("APP_CHAT_MODEL", "llama3.1:8b")
    get_chat_model()
    assert ollama_cls.call_args.kwargs["model"] == "llama3.1:8b"
