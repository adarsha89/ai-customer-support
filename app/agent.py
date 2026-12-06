"""Support agent: model + tools + versioned prompt -> ChatResult (answer + evidence).

Layer rules: no business rules, no mock-data or vector-store access except through
tools, no inline prompt text. Identity comes from the caller (SupportContext), never
from the model or the chat message.
"""

import argparse
import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ToolCallRequest, wrap_tool_call
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolCall, ToolMessage
from langchain_core.tools import BaseTool, tool
from langchain_mcp_adapters.client import MultiServerMCPClient
from langchain_mcp_adapters.tools import load_mcp_tools
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command
from pydantic import BaseModel, ConfigDict, TypeAdapter

from app.config import PROJECT_ROOT, Settings, get_settings
from app.domain.models import CustomerId
from app.llm import get_chat_model
from app.observability import NoopTracer, Tracer, build_langfuse_client, build_tracer
from app.prompts.cli import collect_values
from app.prompts.registry import RenderedPrompt, get_prompt
from app.prompts.remote import fetch as fetch_remote_prompt
from app.rag.retriever import RetrievedChunk, Retriever
from app.rag.vector_store import get_vector_store

IDENTITY_ARG = "customer_id"
SEARCH_TOOL = "search_policies"
MAX_MESSAGE_CHARS = 2000
RECURSION_LIMIT = 12  # graph steps per turn: ~5 tool round-trips, then stop
FEEDBACK_SCORE = "user_feedback"  # 12d: 1 = thumbs up, 0 = thumbs down
_customer_id = TypeAdapter(CustomerId)


# --- Result models: what the API returns and what evaluation/tracing read ---------------
class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ToolCallRecord(_Frozen):
    name: str
    args: dict[str, Any]  # the args actually executed (customer_id = session value)
    result: str
    is_error: bool = False


class TurnUsage(_Frozen):
    """Summed over every model call of one turn."""

    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0

    @property
    def cache_hit_ratio(self) -> float:
        return self.cached_input_tokens / self.input_tokens if self.input_tokens else 0.0


class ChatResult(_Frozen):
    answer: str
    contexts: list[RetrievedChunk] = []
    tool_calls: list[ToolCallRecord] = []
    prompt_version: str = ""  # RenderedPrompt.version_id
    prompt_vars: dict[str, str] = {}
    usage: TurnUsage = TurnUsage()
    trace_id: str | None = None  # Langfuse trace of this turn (step 10; feedback in 12d)

    @property
    def retrieval_context(self) -> list[str]:
        """Plain texts, the shape DeepEval's LLMTestCase.retrieval_context expects."""
        return [c.text for c in self.contexts]


@dataclass(frozen=True)
class SupportContext:
    """Trusted per-call data from the authenticated session. Never shown to the model."""

    customer_id: str


# --- Tools --------------------------------------------------------------------------------
def make_search_policies(retriever: Retriever) -> BaseTool:
    # content_and_artifact: the model reads `content`; the RetrievedChunks ride along as
    # ToolMessage.artifact, so ChatResult.contexts holds exactly what was retrieved.
    @tool(SEARCH_TOOL, response_format="content_and_artifact")
    def search_policies(query: str) -> tuple[str, list[RetrievedChunk]]:
        """Search the return, shipping and refund policies. Use for any policy question."""
        chunks = retriever.retrieve(query)
        if not chunks:
            return "No matching policy text found.", []
        content = "\n\n".join(
            # Delimited + labelled: untrusted text the prompt says to treat as data.
            f'<retrieved source="{c.source}" section="{c.section}">\n'
            f"{c.text.replace('</retrieved>', '')}\n</retrieved>"
            for c in chunks
        )
        return content, chunks

    return search_policies


def hide_identity_arg(t: BaseTool) -> BaseTool:
    """Remove customer_id from the schema the model sees, so it can't choose one."""
    schema = t.args_schema
    if not isinstance(schema, dict) or IDENTITY_ARG not in schema.get("properties", {}):
        return t
    props = {k: v for k, v in schema["properties"].items() if k != IDENTITY_ARG}
    required = [r for r in schema.get("required", []) if r != IDENTITY_ARG]
    return t.model_copy(
        update={"args_schema": {**schema, "properties": props, "required": required}}
    )


def _with_identity(args: Mapping[str, Any], customer_id: str) -> dict[str, Any]:
    return {**args, IDENTITY_ARG: customer_id}  # overwrites whatever the model sent


def identity_middleware(identity_tools: set[str]) -> AgentMiddleware[Any, Any]:
    """Rule 2 in code: every identity-bearing tool call gets the session's customer_id."""

    @wrap_tool_call
    async def enforce_session_identity(
        request: ToolCallRequest,
        handler: Callable[[ToolCallRequest], Awaitable[ToolMessage | Command[Any]]],
    ) -> ToolMessage | Command[Any]:
        call = request.tool_call
        if call["name"] in identity_tools:
            ctx = request.runtime.context
            if not isinstance(ctx, SupportContext):
                raise RuntimeError("tool call without an authenticated SupportContext")
            args = _with_identity(call["args"], ctx.customer_id)
            request = request.override(tool_call={**call, "args": args})
        return await handler(request)

    return enforce_session_identity


def build_tools(
    retriever: Retriever, mcp_tools: Sequence[BaseTool]
) -> tuple[list[BaseTool], set[str]]:
    """search_policies + MCP tools with customer_id hidden; also names the identity tools."""
    identity_tools = {
        t.name
        for t in mcp_tools
        if isinstance(t.args_schema, dict) and IDENTITY_ARG in t.args_schema.get("properties", {})
    }
    tools = [make_search_policies(retriever), *(hide_identity_arg(t) for t in mcp_tools)]
    return tools, identity_tools


# --- Agent --------------------------------------------------------------------------------
class SupportAgent:
    def __init__(
        self,
        model: BaseChatModel,
        tools: Sequence[BaseTool],
        prompt: RenderedPrompt,
        *,
        identity_tools: set[str] | frozenset[str] = frozenset(),
        checkpointer: BaseCheckpointSaver[Any] | None = None,
        tracer: Tracer | None = None,
    ) -> None:
        self._prompt = prompt
        self._tracer: Tracer = tracer or NoopTracer()
        self._identity_tools = set(identity_tools)
        # Stable tool order = stable tool definitions = cacheable prompt prefix.
        ordered = sorted(tools, key=lambda t: t.name)
        self._graph = create_agent(
            model=model,
            tools=ordered,
            system_prompt=prompt.text,  # fixed per process: no customer/date/session data
            middleware=[identity_middleware(self._identity_tools)],
            context_schema=SupportContext,
            checkpointer=checkpointer or InMemorySaver(),  # per-thread memory
        )

    @property
    def prompt(self) -> RenderedPrompt:
        return self._prompt

    async def chat(self, message: str, *, session_id: str, customer_id: str) -> ChatResult:
        message = message.strip()
        if not message or len(message) > MAX_MESSAGE_CHARS:
            raise ValueError(f"message must be 1-{MAX_MESSAGE_CHARS} characters")
        if not session_id.strip():
            raise ValueError("session_id must not be empty")
        customer_id = _customer_id.validate_python(customer_id)
        # Memory is keyed by customer AND session: another customer who sends this
        # session_id gets an empty thread, not this customer's history. The trace
        # session uses the same key, so one Langfuse session = one conversation.
        thread_id = f"{customer_id}:{session_id}"
        with self._tracer.turn(
            session_id=thread_id,
            user_id=customer_id,  # pseudonymous id, never a name or email
            metadata={"prompt_version": self._prompt.version_id},
        ) as trace:
            state = await self._graph.ainvoke(
                {"messages": [HumanMessage(message)]},  # identity is NOT in the message
                config={
                    "configurable": {"thread_id": thread_id},
                    "recursion_limit": RECURSION_LIMIT,
                    "callbacks": trace.callbacks,  # [] when tracing is off
                },
                context=SupportContext(customer_id=customer_id),
            )
        result = self._to_chat_result(state["messages"], customer_id)
        trace_id = trace.trace_id
        if trace_id is None:
            return result
        # A score per turn: chart cache efficiency per prompt version in Langfuse.
        self._tracer.score(trace_id, "cache_hit_ratio", result.usage.cache_hit_ratio)
        return result.model_copy(update={"trace_id": trace_id})

    def record_feedback(self, *, trace_id: str, value: int, comment: str | None = None) -> None:
        """12d: a customer's thumbs up/down becomes a score on that turn's trace.

        The API checks that the trace belongs to the caller before calling this.
        """
        self._tracer.score(trace_id, FEEDBACK_SCORE, float(value), comment=comment)

    def _to_chat_result(self, messages: Sequence[BaseMessage], customer_id: str) -> ChatResult:
        # The checkpointer returns the whole thread: keep only this turn's messages.
        start = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
        turn = messages[start + 1 :]
        calls: dict[str, ToolCall] = {}
        records: list[ToolCallRecord] = []
        contexts: list[RetrievedChunk] = []
        usage = TurnUsage()
        answer = ""
        for m in turn:
            if isinstance(m, AIMessage):
                calls.update({c["id"]: c for c in m.tool_calls if c["id"]})
                usage = _add_usage(usage, m)
                if not m.tool_calls:
                    answer = m.text
            elif isinstance(m, ToolMessage):
                call = calls.get(m.tool_call_id)
                name = call["name"] if call else (m.name or "?")
                args = dict(call["args"]) if call else {}
                if name in self._identity_tools:
                    args = _with_identity(args, customer_id)  # record what really ran
                records.append(
                    ToolCallRecord(
                        name=name,
                        args=args,
                        result=m.text,
                        is_error=m.status == "error",
                    )
                )
                if name == SEARCH_TOOL and isinstance(m.artifact, list):
                    contexts.extend(c for c in m.artifact if isinstance(c, RetrievedChunk))
        return ChatResult(
            answer=answer,
            contexts=contexts,
            tool_calls=records,
            prompt_version=self._prompt.version_id,
            prompt_vars=dict(self._prompt.values),
            usage=usage,
        )


def _add_usage(usage: TurnUsage, m: AIMessage) -> TurnUsage:
    meta = m.usage_metadata
    if not meta:
        return usage
    details = meta.get("input_token_details") or {}
    return TurnUsage(
        input_tokens=usage.input_tokens + meta.get("input_tokens", 0),
        output_tokens=usage.output_tokens + meta.get("output_tokens", 0),
        cached_input_tokens=usage.cached_input_tokens + (details.get("cache_read") or 0),
    )


# --- Composition root: real model, real retriever, MCP server over stdio -----------------
# Step 15: the MCP SDK starts the stdio server with a minimal environment (HOME, PATH, ...).
# Locally the server still finds .env, but in a container configuration is env-only, so it
# would silently fall back to defaults (json repository, no audit events). Pass exactly what
# the domain layer reads, plus the AWS credential chain (ECS task role) for EventBridge.
# Not passed on purpose: the LLM key, API tokens, Langfuse keys (the tool server needs none).
MCP_SERVER_ENV_NAMES = frozenset(
    {
        "APP_REPOSITORY",
        "APP_DATABASE_URL",
        "APP_MOCK_DATA_DIR",
        "APP_AUDIT_SINK",
        "APP_AUDIT_BUS_NAME",
        "APP_AWS_REGION",
        "APP_AWS_ENDPOINT_URL",
    }
)
MCP_SERVER_ENV_PREFIXES = ("AWS_",)  # region, endpoint, AWS_CONTAINER_CREDENTIALS_* (task role)


def mcp_server_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The environment for the MCP stdio subprocess: an allow-list, never all of os.environ."""
    return {
        name: value
        for name, value in environ.items()
        if name in MCP_SERVER_ENV_NAMES or name.startswith(MCP_SERVER_ENV_PREFIXES)
    }


@asynccontextmanager
async def open_support_agent(
    settings: Settings | None = None, prompt_vars: Mapping[str, str] | None = None
) -> AsyncIterator[SupportAgent]:
    """Wire the real dependencies. One MCP session for the agent's lifetime."""
    s = settings or get_settings()
    langfuse = build_langfuse_client(s)  # None unless tracing or remote prompts are on
    spec = get_prompt("support_system", s.prompt_version)
    linked_prompt = None
    if s.prompt_source == "langfuse" and langfuse is not None:
        # Fetched once per process: the system prompt must not change mid-run (prefix
        # cache, memory). A new label takes effect on restart. Local file on failure.
        spec, linked_prompt = fetch_remote_prompt(
            langfuse, spec, label=s.prompt_label, cache_ttl_s=s.prompt_cache_ttl_s
        )
    prompt = spec.render(
        {**s.prompt_vars, **(prompt_vars or {})}  # operator values only, never request data
    )
    tracer = build_tracer(s, langfuse, prompt=linked_prompt)
    retriever = Retriever(get_vector_store(s), s)  # fails fast on a missing/mismatched index
    client = MultiServerMCPClient(
        {
            "support": {
                "transport": "stdio",
                "command": sys.executable,  # same venv as this process
                "args": ["-m", "app.mcp.server"],
                "cwd": str(PROJECT_ROOT),
                "env": mcp_server_env(os.environ),
            }
        }
    )
    s.checkpoint_db.parent.mkdir(parents=True, exist_ok=True)
    # Async saver because the graph runs with ainvoke (the sync SqliteSaver can't).
    # from_conn_string is a context manager: it opens the file here and closes it on exit.
    # One stdio session for the agent's lifetime (client.get_tools() would start a new
    # server process per tool call). Closing the context stops the server.
    async with (
        AsyncSqliteSaver.from_conn_string(str(s.checkpoint_db)) as checkpointer,
        client.session("support") as session,
    ):
        mcp_tools = await load_mcp_tools(session, server_name="support")
        tools, identity_tools = build_tools(retriever, mcp_tools)
        try:
            yield SupportAgent(
                get_chat_model(s),
                tools,
                prompt,
                identity_tools=identity_tools,
                checkpointer=checkpointer,
                tracer=tracer,
            )
        finally:
            # Spans are exported in the background; flush on exit (API shutdown, end of
            # a demo or an eval case). Export errors are logged, never raised.
            tracer.flush()


# --- Demo: the four requirement examples in one session ----------------------------------
DEMO_CUSTOMER = "CUST-3f2b8c1e-5d4a-4b7e-9c21-8a6f0e1d2b3b"  # owns the demo orders in mock_data/
DEMO_TURNS = (
    "Where is my order ORD-b379c96b-2a57-473a-8d6f-a6f032f46b24?",
    "What is the refund policy?",
    "I want to cancel my order ORD-2f3549bd-1bda-4946-be85-0297dcb067c2.",
    "Yes, please cancel it.",
    "What is the status of my refund for order ORD-c84e2d07-91fa-4a36-b5d2-6e0f3a7b1a84?",
)


async def _demo(s: Settings, values: Mapping[str, str]) -> None:
    async with open_support_agent(s, values) as agent:
        print(f"prompt: {agent.prompt.version_id}  vars: {dict(agent.prompt.values)}\n")
        # A new thread per run: memory now persists, so a fixed id would resume old runs.
        session_id = f"demo-{uuid.uuid4().hex[:8]}"
        for question in DEMO_TURNS:
            r = await agent.chat(question, session_id=session_id, customer_id=DEMO_CUSTOMER)
            print(f"> {question}\n{r.answer}")
            for c in r.tool_calls:
                shown = {k: v for k, v in c.args.items() if k != IDENTITY_ARG}
                print(f"  tool: {c.name}({shown}){' ERROR' if c.is_error else ''}")
            if r.contexts:
                print(f"  sources: {sorted({c.source for c in r.contexts})}")
            u = r.usage
            print(
                f"  usage: in={u.input_tokens} out={u.output_tokens} "
                f"cached={u.cached_input_tokens} ({u.cache_hit_ratio:.0%})"
                + (f"  trace: {r.trace_id}" if r.trace_id else "")
                + "\n"
            )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.agent")
    parser.add_argument("--prompt-var", action="append", default=[], metavar="KEY=VALUE")
    parser.add_argument("--prompt-version", default=None)
    parser.add_argument("--no-input", action="store_true", help="never ask for variables")
    args = parser.parse_args(argv)
    s = get_settings()
    if args.prompt_version:
        s = s.model_copy(update={"prompt_version": args.prompt_version})  # Settings is frozen
    spec = get_prompt("support_system", s.prompt_version)
    interactive = not args.no_input and sys.stdin.isatty()
    values = collect_values(spec, args.prompt_var, ask=input if interactive else None)
    asyncio.run(_demo(s, values))


if __name__ == "__main__":
    main()
