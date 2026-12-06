from typing import Any

from langchain.chat_models import init_chat_model
from langchain.embeddings import init_embeddings
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel

from app.config import Settings, get_settings
from app.ollama_cache import CacheAwareChatOllama


def _chat_kwargs(settings: Settings) -> dict[str, Any]:
    if settings.llm_provider == "ollama":
        return {
            "base_url": settings.ollama_base_url,
            # ChatOllama has no `timeout`/`max_retries` fields and ignores unknown
            # kwargs, so passing them does nothing. The timeout goes to the httpx client.
            "client_kwargs": {"timeout": settings.request_timeout_s},
            "keep_alive": settings.ollama_keep_alive,  # keeps model + KV cache warm between turns
        }
    if settings.openai_api_key is None:
        raise RuntimeError("OPENAI_API_KEY should not be none")
    kwargs: dict[str, Any] = {
        "api_key": settings.openai_api_key.get_secret_value(),
        "timeout": settings.request_timeout_s,
        "max_retries": settings.max_retries,
    }
    if settings.openai_prompt_cache_key:
        # Not a ChatOpenAI field: pass it explicitly via model_kwargs (sent in the request body).
        kwargs["model_kwargs"] = {"prompt_cache_key": settings.openai_prompt_cache_key}
    return kwargs


def get_chat_model(settings: Settings | None = None) -> BaseChatModel:
    settings = settings or get_settings()
    if settings.llm_provider == "ollama":
        # Not init_chat_model: plain ChatOllama drops Ollama's prompt-cache count.
        return CacheAwareChatOllama(
            model=settings.chat_model,
            temperature=settings.temperature,
            **_chat_kwargs(settings),
        )
    # **kwargs (dict[str, Any]) could carry `configurable_fields`, so mypy can't pick one
    # init_chat_model overload and infers Any. The annotation gives it a concrete type.
    model: BaseChatModel = init_chat_model(
        settings.chat_model,
        model_provider=settings.llm_provider,
        temperature=settings.temperature,
        **_chat_kwargs(settings),
    )
    return model


def _embedding_kwargs(settings: Settings) -> dict[str, Any]:
    if settings.llm_provider == "ollama":
        # OllamaEmbeddings.keep_alive is int-only; skip it.
        return {"base_url": settings.ollama_base_url}
    if settings.openai_api_key is None:
        raise RuntimeError("OPENAI_API_KEY should not be none")
    return {
        "api_key": settings.openai_api_key.get_secret_value(),
        "timeout": settings.request_timeout_s,
    }


def get_embeddings(settings: Settings | None = None) -> Embeddings:
    settings = settings or get_settings()
    return init_embeddings(
        settings.embedding_model,
        provider=settings.llm_provider,
        **_embedding_kwargs(settings),
    )
