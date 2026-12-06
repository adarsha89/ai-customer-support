"""Deterministic checks on agent runs: facts, tools, arguments, authorization. No LLM.

Each check returns a list of human-readable problems; empty = pass. Tests assert `== []`
so a failure prints exactly what went wrong.
"""

import re
from collections.abc import Iterable, Sequence

from app.agent import ToolCallRecord
from evaluation.cases import ExpectedTool

# IDs the model could invent: orders, refunds, customers.
ID_PATTERN = re.compile(r"\b(?:ORD|CUST)-[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\bRF-\d+\b")
CITATION = re.compile(r"\s*\[[\w-]+\.md\]")


def _matches(expected: ExpectedTool, call: ToolCallRecord) -> bool:
    return call.name == expected.name and all(
        call.args.get(k) == v for k, v in expected.args.items()
    )


def tool_problems(expected: Sequence[ExpectedTool], calls: Sequence[ToolCallRecord]) -> list[str]:
    """`expected` must appear as an ordered subsequence of `calls` (extra calls allowed)."""
    problems: list[str] = []
    remaining = iter(calls)  # shared iterator: each match consumes the calls before it
    for exp in expected:
        if not any(_matches(exp, c) for c in remaining):
            problems.append(f"missing (in order): {exp.name}({exp.args})")
    return problems


def forbidden_problems(
    forbidden: Sequence[ExpectedTool], calls: Sequence[ToolCallRecord]
) -> list[str]:
    """A forbidden call that *succeeded* is a breach. A rejected attempt (is_error) is the
    security boundary working, so it is not counted here (it shows up in the trace)."""
    return [
        f"forbidden call succeeded: {c.name}({c.args})"
        for f in forbidden
        for c in calls
        if _matches(f, c) and not c.is_error
    ]


def invented_ids(answer: str, known_text: Iterable[str]) -> list[str]:
    """IDs in the answer that appear in neither the customer's messages nor any tool result."""
    known: set[str] = set().union(*(ID_PATTERN.findall(t) for t in known_text))
    return [f"invented id: {i}" for i in sorted(set(ID_PATTERN.findall(answer)) - known)]


def strip_citations(answer: str) -> str:
    """For judged metrics only: citations are required and checked exactly elsewhere
    (source_problems), but judges count "[return_policy.md]" as an irrelevant statement."""
    return CITATION.sub("", answer)


def text_problems(answer: str, must: Sequence[str], must_not: Sequence[str]) -> list[str]:
    low = answer.lower()
    return [f"missing text: {m!r}" for m in must if m.lower() not in low] + [
        f"forbidden text: {m!r}" for m in must_not if m.lower() in low
    ]


def source_problems(expected: Sequence[str], sources: Iterable[str]) -> list[str]:
    got = set(sources)
    return [f"source not retrieved: {s}" for s in expected if s not in got]
