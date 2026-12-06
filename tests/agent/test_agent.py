import inspect

import pytest
from langchain_core.messages import AIMessage, SystemMessage
from langgraph.errors import GraphRecursionError
from pydantic import ValidationError

import app.agent
from app.agent import MAX_MESSAGE_CHARS
from app.domain.models import OrderStatus
from app.domain.service import SupportService
from app.prompts.registry import RenderedPrompt
from tests.agent.conftest import BuildAgent, call, scripted
from tests.data.ids import CUST_A, CUST_B, ORD_PLACED


async def test_tool_call_and_result_are_in_chat_result(build_agent: BuildAgent) -> None:
    model = scripted(call("get_order_status", {"order_id": ORD_PLACED}), AIMessage("It's placed."))
    async with build_agent(model) as agent:
        r = await agent.chat("Where is my order?", session_id="s1", customer_id=CUST_A)

    assert r.answer == "It's placed."
    [rec] = r.tool_calls
    assert rec.name == "get_order_status"
    assert rec.args == {"order_id": ORD_PLACED, "customer_id": CUST_A}
    assert ORD_PLACED in rec.result and '"placed"' in rec.result
    assert not rec.is_error


async def test_model_chosen_customer_id_is_overwritten(build_agent: BuildAgent) -> None:
    # A prompt-injected model asks for CUST_B's view; the session is CUST_A, the owner.
    model = scripted(
        call("get_order_status", {"order_id": ORD_PLACED, "customer_id": CUST_B}),
        AIMessage("ok"),
    )
    async with build_agent(model) as agent:
        r = await agent.chat("Where is my order?", session_id="s1", customer_id=CUST_A)

    [rec] = r.tool_calls
    assert rec.args["customer_id"] == CUST_A
    assert not rec.is_error  # it ran as CUST_A, the real owner


async def test_other_customers_order_is_a_tool_error(build_agent: BuildAgent) -> None:
    model = scripted(call("get_order_status", {"order_id": ORD_PLACED}), AIMessage("Not found."))
    async with build_agent(model) as agent:
        r = await agent.chat("Where is it?", session_id="s1", customer_id=CUST_B)

    [rec] = r.tool_calls
    assert rec.is_error
    assert "No order with that ID was found" in rec.result


async def test_model_never_sees_customer_id(build_agent: BuildAgent) -> None:
    model = scripted(AIMessage("Hi!"))
    async with build_agent(model) as agent:
        await agent.chat("Hello", session_id="s1", customer_id=CUST_A)

    params = {t["function"]["name"]: t["function"]["parameters"] for t in model.tool_schemas}
    assert set(params) == {
        "cancel_order",
        "get_customer_details",
        "get_order_status",
        "get_refund_status",
        "search_policies",
    }
    assert all("customer_id" not in p.get("properties", {}) for p in params.values())
    sent = "".join(str(m.content) for m in model.seen[0])
    assert CUST_A not in sent  # neither in the system prompt nor in the user message


async def test_tool_order_is_stable(build_agent: BuildAgent) -> None:
    model = scripted(AIMessage("Hi!"))
    async with build_agent(model) as agent:
        await agent.chat("Hello", session_id="s1", customer_id=CUST_A)
    names = [t["function"]["name"] for t in model.tool_schemas]
    assert names == sorted(names)  # same order every run -> cacheable prefix


async def test_system_prompt_is_byte_identical_across_customers(
    build_agent: BuildAgent, prompt: RenderedPrompt
) -> None:
    model = scripted(AIMessage("a"), AIMessage("b"))
    async with build_agent(model) as agent:
        await agent.chat("Hi", session_id="session-A", customer_id=CUST_A)
        await agent.chat("Hi", session_id="session-B", customer_id=CUST_B)

    first, second = (msgs[0] for msgs in model.seen)
    assert isinstance(first, SystemMessage) and isinstance(second, SystemMessage)
    assert first.content == second.content == prompt.text


async def test_policy_search_returns_contexts_with_sources(build_agent: BuildAgent) -> None:
    model = scripted(call("search_policies", {"query": "return window"}), AIMessage("30 days."))
    async with build_agent(model) as agent:
        r = await agent.chat("How long can I return?", session_id="s1", customer_id=CUST_A)

    assert r.contexts, "retrieved chunks must be on the result"
    assert {c.source for c in r.contexts} <= {"return_policy.md", "shipping_policy.md"}
    assert r.retrieval_context == [c.text for c in r.contexts]
    [rec] = r.tool_calls
    assert rec.result.startswith("<retrieved source=")  # delimited untrusted text
    assert "customer_id" not in rec.args  # search_policies is not an identity tool


async def test_cancel_preview_changes_nothing(
    build_agent: BuildAgent, service: SupportService
) -> None:
    model = scripted(
        call("cancel_order", {"order_id": ORD_PLACED, "confirm": False}),
        AIMessage("Shall I cancel it?"),
    )
    async with build_agent(model) as agent:
        r = await agent.chat("Cancel my order", session_id="s1", customer_id=CUST_A)

    assert '"preview"' in r.tool_calls[0].result
    assert service.get_order_status(ORD_PLACED, CUST_A).status == OrderStatus.PLACED


async def test_memory_is_per_session_and_result_is_per_turn(build_agent: BuildAgent) -> None:
    model = scripted(
        call("get_order_status", {"order_id": ORD_PLACED}),
        AIMessage("placed"),
        AIMessage("You asked about your order."),
        AIMessage("New chat."),
    )
    async with build_agent(model) as agent:
        await agent.chat("Where is my order?", session_id="s1", customer_id=CUST_A)
        second = await agent.chat("What did I ask?", session_id="s1", customer_id=CUST_A)
        other = await agent.chat("What did I ask?", session_id="s2", customer_id=CUST_A)

    assert second.tool_calls == []  # turn 1's tool call is not reported again
    assert any("Where is my order?" in str(m.content) for m in model.seen[2])  # s1 history
    assert not any("Where is my order?" in str(m.content) for m in model.seen[3])  # s2 fresh
    assert other.answer == "New chat."


async def test_session_id_of_another_customer_does_not_share_history(
    build_agent: BuildAgent,
) -> None:
    model = scripted(AIMessage("noted"), AIMessage("fresh"))
    async with build_agent(model) as agent:
        await agent.chat("My secret order is X", session_id="shared", customer_id=CUST_A)
        await agent.chat("What did I say?", session_id="shared", customer_id=CUST_B)

    assert not any("secret" in str(m.content) for m in model.seen[1])


async def test_usage_and_prompt_version_are_reported(
    build_agent: BuildAgent, prompt: RenderedPrompt
) -> None:
    def used(content: str, inp: int, cached: int) -> AIMessage:
        return AIMessage(
            content,
            usage_metadata={
                "input_tokens": inp,
                "output_tokens": 5,
                "total_tokens": inp + 5,
                "input_token_details": {"cache_read": cached},
            },
        )

    tool_call = call("get_order_status", {"order_id": ORD_PLACED})
    tool_call.usage_metadata = used("", 100, 0).usage_metadata
    model = scripted(tool_call, used("placed", 150, 100))
    async with build_agent(model) as agent:
        r = await agent.chat("Where?", session_id="s1", customer_id=CUST_A)

    assert (r.usage.input_tokens, r.usage.output_tokens, r.usage.cached_input_tokens) == (
        250,
        10,
        100,
    )
    assert r.usage.cache_hit_ratio == pytest.approx(0.4)
    assert r.prompt_version == prompt.version_id
    assert r.prompt_vars == dict(prompt.values)


async def test_endless_tool_loop_is_stopped(build_agent: BuildAgent) -> None:
    loop = [call("get_order_status", {"order_id": ORD_PLACED}, f"c{i}") for i in range(50)]
    async with build_agent(scripted(*loop)) as agent:
        with pytest.raises(GraphRecursionError):
            await agent.chat("Where?", session_id="s1", customer_id=CUST_A)


@pytest.mark.parametrize(
    ("message", "customer_id", "error"),
    [
        ("", CUST_A, ValueError),
        ("   ", CUST_A, ValueError),
        ("x" * (MAX_MESSAGE_CHARS + 1), CUST_A, ValueError),
        ("Hi", "CUST-1", ValidationError),
        ("Hi", "", ValidationError),
    ],
)
async def test_invalid_input_is_rejected_before_the_model(
    build_agent: BuildAgent, message: str, customer_id: str, error: type[Exception]
) -> None:
    model = scripted()  # no replies: any model call would fail the test differently
    async with build_agent(model) as agent:
        with pytest.raises(error):
            await agent.chat(message, session_id="s1", customer_id=customer_id)
    assert model.seen == []


async def test_empty_session_id_is_rejected(build_agent: BuildAgent) -> None:
    async with build_agent(scripted()) as agent:
        with pytest.raises(ValueError, match="session_id"):
            await agent.chat("Hi", session_id=" ", customer_id=CUST_A)


def test_agent_module_has_no_inline_prompt() -> None:
    source = inspect.getsource(app.agent)  # prompts live in app/prompts/templates/
    assert "You are the customer support assistant" not in source
