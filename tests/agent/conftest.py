"""Agent test doubles: a scripted fake chat model; everything below it stays real.

Real: create_agent loop, middleware, MCP protocol (in memory), SupportService over
tests/data/domain, Retriever over tests/data/kb with fake embeddings.
"""

import shutil
from collections.abc import AsyncIterator, Iterator, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any, Protocol

import pytest
from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatResult as LCChatResult
from langchain_core.utils.function_calling import convert_to_openai_tool
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.base import BaseCheckpointSaver
from mcp.shared.memory import create_connected_server_and_client_session
from pydantic import Field

from app.agent import SupportAgent, build_tools
from app.config import Settings
from app.domain.repository import JsonSupportRepository
from app.domain.service import SupportService
from app.mcp.server import build_server
from app.observability import Tracer
from app.prompts.registry import RenderedPrompt, get_prompt
from app.rag.ingestion import ingest
from app.rag.retriever import Retriever
from app.rag.vector_store import get_vector_store
from tests.data import DOMAIN_DATA_DIR, KB_DATA_DIR


class ScriptedChatModel(GenericFakeChatModel):
    """Returns the scripted AIMessages in order and records what it was sent.

    GenericFakeChatModel has no bind_tools; create_agent calls it, so return self
    (and keep the tool schemas to assert what the model could see).
    """

    seen: list[list[BaseMessage]] = Field(default_factory=list)
    tool_schemas: list[dict[str, Any]] = Field(default_factory=list)

    def bind_tools(self, tools: Sequence[Any], **kwargs: Any) -> "ScriptedChatModel":
        self.tool_schemas = [convert_to_openai_tool(t) for t in tools]
        return self

    def _generate(self, messages: list[BaseMessage], *args: Any, **kwargs: Any) -> LCChatResult:
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


def call(name: str, args: dict[str, Any], call_id: str = "call_1") -> AIMessage:
    """An AIMessage that asks for one tool call."""
    return AIMessage("", tool_calls=[{"name": name, "args": args, "id": call_id}])


def scripted(*replies: AIMessage) -> ScriptedChatModel:
    replies_iter: Iterator[AIMessage] = iter(replies)
    return ScriptedChatModel(messages=replies_iter)


@pytest.fixture
def service() -> SupportService:
    return SupportService(JsonSupportRepository(DOMAIN_DATA_DIR))


@pytest.fixture
def retriever(tmp_path: Path) -> Retriever:
    kb = Path(shutil.copytree(KB_DATA_DIR, tmp_path / "kb"))
    s = Settings(chroma_dir=tmp_path / "chroma", collection_name="agent_kb", embedding_model="fake")
    store = get_vector_store(s, embeddings=DeterministicFakeEmbedding(size=32))
    ingest(store, kb)
    return Retriever(store, s)


@pytest.fixture
def prompt() -> RenderedPrompt:
    return get_prompt("support_system", "v1").render()


class BuildAgent(Protocol):
    def __call__(
        self,
        model: ScriptedChatModel,
        checkpointer: BaseCheckpointSaver[Any] | None = None,
        tracer: Tracer | None = None,
    ) -> AbstractAsyncContextManager[SupportAgent]: ...


@pytest.fixture
def build_agent(
    service: SupportService, retriever: Retriever, prompt: RenderedPrompt
) -> BuildAgent:
    """`async with build_agent(model) as agent:` inside the test (same-task rule, step 4)."""

    @asynccontextmanager
    async def _build(
        model: ScriptedChatModel,
        checkpointer: BaseCheckpointSaver[Any] | None = None,
        tracer: Tracer | None = None,
    ) -> AsyncIterator[SupportAgent]:
        async with create_connected_server_and_client_session(build_server(service)) as session:
            tools, identity_tools = build_tools(retriever, await load_mcp_tools(session))
            yield SupportAgent(
                model,
                tools,
                prompt,
                identity_tools=identity_tools,
                checkpointer=checkpointer,
                tracer=tracer,
            )

    return _build
