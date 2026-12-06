"""HTTP adapter: contract, validation, auth, dependency injection, error mapping. No agent logic."""

import asyncio
import hmac
import logging
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import Annotated, Literal, Protocol

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, Response, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from langgraph.errors import GraphRecursionError
from pydantic import BaseModel, ConfigDict, Field

from app.agent import ChatResult, open_support_agent
from app.config import Settings, get_settings
from app.messaging.index_snapshot import prepare_index
from app.metrics import emit_chat_metrics, install_json_logging
from app.privacy import install_log_masking
from app.rate_limit import CustomerRateLimiter

logger = logging.getLogger(__name__)


class ChatAgent(Protocol):
    """What the API needs from an agent. SupportAgent satisfies it; tests pass a fake."""

    async def chat(self, message: str, *, session_id: str, customer_id: str) -> ChatResult: ...

    def record_feedback(self, *, trace_id: str, value: int, comment: str | None = None) -> None: ...


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    # Logs never carry emails/names (12g): our loggers propagate to root; uvicorn has its own.
    for name in ("", "uvicorn", "uvicorn.error", "uvicorn.access"):
        target = logging.getLogger(name)
        install_log_masking(target)
        if settings.log_format == "json":
            install_json_logging(target)
    # 14a: APP_INDEX_SOURCE=s3 -> fetch the index snapshot the worker published (before the
    # agent opens Chroma). boto3 is blocking: run it off the event loop.
    version = await asyncio.to_thread(prepare_index, settings)
    if version:
        logger.info("index snapshot %s loaded", version)
    # Startup: build the agent once (prompt from APP_PROMPT_VARS, MCP session, index check).
    async with open_support_agent(settings) as agent:
        app.state.agent = agent
        yield  # the app serves requests here
    # Shutdown: leaving the block closes the MCP session (stops the server process) and
    # flushes pending Langfuse spans (open_support_agent's finally).


def _app_version() -> str:
    """12f: one version, from pyproject.toml (`uv version --bump ...`), shown in /docs."""
    try:
        return version("ai-customer-support-app")
    except PackageNotFoundError:  # running from a source tree that isn't installed
        return "0.0.0+unknown"


app = FastAPI(title="AI Customer Support", version=_app_version(), lifespan=lifespan)
v1 = APIRouter(prefix="/v1")


# --- Contract ---------------------------------------------------------------------------
class ChatRequest(BaseModel):
    # extra="forbid": a body with customer_id, prompt_vars, system_prompt... is a 422,
    # so a client can neither pick an identity nor change the system prompt.
    model_config = ConfigDict(extra="forbid")

    session_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    message: str = Field(min_length=1, max_length=2000)


class SourceRef(BaseModel):
    source: str
    section: str


class ToolUse(BaseModel):
    name: str
    is_error: bool


class ChatResponse(BaseModel):
    session_id: str
    answer: str
    sources: list[SourceRef]  # what the answer is based on (rule 4)
    tools_used: list[ToolUse]  # names only: args/results stay in traces, not the client
    prompt_version: str
    trace_id: str | None = None  # Langfuse trace of this turn: feedback scores (step 12d)


class FeedbackRequest(BaseModel):
    """12d: thumbs on one answer. The trace must be one this customer received."""

    model_config = ConfigDict(extra="forbid")

    trace_id: str = Field(pattern=r"^[0-9a-f]{32}$")  # W3C/OTel trace id, as Langfuse uses
    value: Literal[0, 1]  # st.feedback("thumbs"): 0 = down, 1 = up
    comment: str | None = Field(default=None, max_length=500)


class TraceOwners:
    """Which customer received which trace id, so nobody can score another's answer.

    Bounded and per process (like the rate limiter): enough for "rate the answer you just
    got". With several API tasks (step 15) this moves to shared storage.
    """

    def __init__(self, max_size: int = 10_000) -> None:
        self._owners: OrderedDict[str, str] = OrderedDict()
        self._max_size = max_size

    def add(self, trace_id: str, customer_id: str) -> None:
        self._owners[trace_id] = customer_id
        self._owners.move_to_end(trace_id)
        while len(self._owners) > self._max_size:
            self._owners.popitem(last=False)

    def owner(self, trace_id: str) -> str | None:
        return self._owners.get(trace_id)


# --- Dependencies (the seams tests override) --------------------------------------------
_bearer = HTTPBearer(auto_error=False)  # we raise our own 401 with a WWW-Authenticate header


def current_customer(
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> str:
    """Identity comes from the credential, never from the request body (rule 2)."""
    if creds is not None:
        for customer_id, token in settings.api_tokens.items():
            # constant-time compare: no timing side channel on the token
            if hmac.compare_digest(creds.credentials, token.get_secret_value()):
                return customer_id
    raise HTTPException(
        status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or missing credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_agent(request: Request) -> ChatAgent:
    agent: ChatAgent | None = getattr(request.app.state, "agent", None)
    if agent is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, detail="Agent not ready")
    return agent


def get_trace_owners(request: Request) -> TraceOwners:
    owners: TraceOwners | None = getattr(request.app.state, "trace_owners", None)
    if owners is None:
        owners = request.app.state.trace_owners = TraceOwners()
    return owners


def _limiter(request: Request, limit: str) -> CustomerRateLimiter:
    """One limiter per limit string, kept on app.state (per process, see app.rate_limit)."""
    limiters: dict[str, CustomerRateLimiter] | None = getattr(
        request.app.state, "rate_limiters", None
    )
    if limiters is None:
        limiters = request.app.state.rate_limiters = {}
    if limit not in limiters:
        limiters[limit] = CustomerRateLimiter(limit)
    return limiters[limit]


def _enforce(request: Request, namespace: str, limit: str, customer_id: str) -> None:
    decision = _limiter(request, limit).hit(namespace, customer_id)
    if not decision.allowed:
        logger.warning("rate limit hit on %s", namespace)  # never the customer id + token
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many requests. Please wait a moment.",
            headers={"Retry-After": str(decision.retry_after_s)},
        )


def chat_rate_limit(
    request: Request,
    customer_id: Annotated[str, Depends(current_customer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> str:
    """12b: authenticate first (401 before 429), then count per customer, not per IP."""
    _enforce(request, "chat", settings.chat_rate_limit, customer_id)
    return customer_id


def feedback_rate_limit(
    request: Request,
    customer_id: Annotated[str, Depends(current_customer)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> str:
    _enforce(request, "feedback", settings.feedback_rate_limit, customer_id)
    return customer_id


# --- Endpoints --------------------------------------------------------------------------
@v1.get("/health")
async def health() -> dict[str, str]:
    """Liveness: the process answers. No model or MCP call (cheap for load balancers)."""
    return {"status": "ok"}


@v1.post("/chat")
async def chat(
    req: ChatRequest,
    customer_id: Annotated[str, Depends(chat_rate_limit)],
    agent: Annotated[ChatAgent, Depends(get_agent)],
    settings: Annotated[Settings, Depends(get_settings)],
    owners: Annotated[TraceOwners, Depends(get_trace_owners)],
) -> ChatResponse:
    start_t = time.monotonic()
    tool_calls = 0
    tool_errors = 0
    failed = False
    try:
        async with asyncio.timeout(settings.chat_timeout_s):
            result = await agent.chat(
                req.message, session_id=req.session_id, customer_id=customer_id
            )
        tool_calls = len(result.tool_calls)
        tool_errors = sum(1 for t in result.tool_calls if t.is_error)
    except (TimeoutError, httpx.TimeoutException) as exc:  # whole turn, or one model call
        failed = True
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT, "The assistant took too long."
        ) from exc
    except GraphRecursionError as exc:
        failed = True
        logger.warning("agent hit the recursion limit")
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The assistant could not complete the request."
        ) from exc
    except ValueError as exc:  # agent-side input validation
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid request.") from exc
    except Exception as exc:  # never leak str(exc) to the client
        failed = True
        logger.exception("unexpected error in /v1/chat")
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Internal error.") from exc
    finally:
        emit_chat_metrics(
            namespace=settings.metrics_namespace,
            latency_ms=(time.monotonic() - start_t) * 1000.0,
            tool_calls=tool_calls,
            tool_errors=tool_errors,
            error=failed,
        )

    if result.trace_id is not None:
        owners.add(result.trace_id, customer_id)
    unique_sources = {(c.source, c.section) for c in result.contexts}
    return ChatResponse(
        session_id=req.session_id,
        answer=result.answer,
        sources=[SourceRef(source=s, section=sec) for s, sec in sorted(unique_sources)],
        tools_used=[ToolUse(name=t.name, is_error=t.is_error) for t in result.tool_calls],
        prompt_version=result.prompt_version,
        trace_id=result.trace_id,
    )


@v1.post("/feedback", status_code=status.HTTP_204_NO_CONTENT)
async def feedback(
    req: FeedbackRequest,
    customer_id: Annotated[str, Depends(feedback_rate_limit)],
    agent: Annotated[ChatAgent, Depends(get_agent)],
    owners: Annotated[TraceOwners, Depends(get_trace_owners)],
) -> Response:
    # 404, not 403: don't confirm that someone else's trace id exists (as in step 4).
    if owners.owner(req.trace_id) != customer_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown answer.")
    try:
        agent.record_feedback(trace_id=req.trace_id, value=req.value, comment=req.comment)
    except Exception:  # feedback is best effort: never a 500 for the customer
        logger.exception("could not record feedback")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


app.include_router(v1)
