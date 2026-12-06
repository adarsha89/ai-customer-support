"""Conversation memory in SQLite survives an agent restart (AsyncSqliteSaver)."""

from pathlib import Path

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

from app.rag.retriever import RetrievedChunk
from tests.agent.conftest import BuildAgent, call, scripted
from tests.data.ids import CUST_A, CUST_B


def search(call_id: str) -> AIMessage:
    # A fresh message each time: LangGraph sets .id on the object it stores, and a reused
    # object would *replace* the stored message instead of adding a new one.
    return call("search_policies", {"query": "return window"}, call_id)


async def test_conversation_survives_a_restart(build_agent: BuildAgent, tmp_path: Path) -> None:
    db = str(tmp_path / "checkpoints.sqlite")
    first = scripted(search("c1"), AIMessage("30 days."))
    async with AsyncSqliteSaver.from_conn_string(db) as saver, build_agent(first, saver) as agent:
        await agent.chat("How long can I return items?", session_id="s1", customer_id=CUST_A)

    # "Restart": new saver, new agent, same file.
    second = scripted(AIMessage("As I said, 30 days."), AIMessage("Hello!"))
    async with AsyncSqliteSaver.from_conn_string(db) as saver, build_agent(second, saver) as agent:
        r = await agent.chat("Remind me?", session_id="s1", customer_id=CUST_A)
        await agent.chat("Hi", session_id="s1", customer_id=CUST_B)

    resumed = second.seen[0]
    assert any("How long can I return items?" in str(m.content) for m in resumed)
    # the earlier tool call + result were stored and loaded back
    [tool_msg] = [m for m in resumed if isinstance(m, ToolMessage)]
    assert tool_msg.name == "search_policies" and "<retrieved" in str(tool_msg.content)
    assert r.answer == "As I said, 30 days."
    assert r.tool_calls == []  # the result is still only this turn's messages
    # same session_id, other customer: a different thread, even in the shared file
    assert not any("How long can I return" in str(m.content) for m in second.seen[1])


async def test_contexts_are_typed_after_a_restart(build_agent: BuildAgent, tmp_path: Path) -> None:
    # Stored artifacts come back as plain dicts; this turn's must still be RetrievedChunks,
    # or ChatResult.contexts (used by the step 9 evals) would silently be empty.
    db = str(tmp_path / "checkpoints.sqlite")
    async with (
        AsyncSqliteSaver.from_conn_string(db) as saver,
        build_agent(scripted(search("c1"), AIMessage("30 days.")), saver) as agent,
    ):
        await agent.chat("Return window?", session_id="s1", customer_id=CUST_A)
    async with (
        AsyncSqliteSaver.from_conn_string(db) as saver,
        build_agent(scripted(search("c2"), AIMessage("Still 30 days.")), saver) as agent,
    ):
        r = await agent.chat("And again?", session_id="s1", customer_id=CUST_A)

    assert r.contexts
    assert all(isinstance(c, RetrievedChunk) for c in r.contexts)
