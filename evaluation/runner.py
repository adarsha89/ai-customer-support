"""Run eval cases through the real agent (real model, real MCP server, real index)."""

import time
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from app.agent import ChatResult, SupportAgent, ToolCallRecord, open_support_agent
from app.config import Settings
from evaluation.cases import EvalCase


class CaseRun(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    messages: list[str]  # what the customer sent, one per turn
    turns: list[ChatResult]  # what the agent answered, one per turn
    latency_s: list[float]

    @property
    def final(self) -> ChatResult:
        return self.turns[-1]

    @property
    def tool_calls(self) -> list[ToolCallRecord]:
        return [c for t in self.turns for c in t.tool_calls]

    @property
    def sources(self) -> set[str]:
        return {c.source for t in self.turns for c in t.contexts}


async def run_case(agent: SupportAgent, case: EvalCase) -> CaseRun:
    turns: list[ChatResult] = []
    latency: list[float] = []
    for message in case.turns:
        start = time.perf_counter()
        turns.append(await agent.chat(message, session_id=case.id, customer_id=case.customer_id))
        latency.append(time.perf_counter() - start)
    return CaseRun(case_id=case.id, messages=list(case.turns), turns=turns, latency_s=latency)


async def run_all(cases: Sequence[EvalCase], settings: Settings) -> dict[str, CaseRun]:
    # A fresh agent per case = a fresh MCP server = fresh mock data. A cancellation in one
    # case can't change what the next case sees, so cases are order-independent.
    runs: dict[str, CaseRun] = {}
    for case in cases:
        async with open_support_agent(settings) as agent:
            runs[case.id] = await run_case(agent, case)
    return runs
