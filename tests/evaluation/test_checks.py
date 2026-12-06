"""Unit tests for the deterministic eval checks. Fixed inputs, no agent, no LLM."""

from typing import Any

import pytest

from app.agent import ToolCallRecord
from evaluation.cases import ExpectedTool
from evaluation.checks import (
    forbidden_problems,
    invented_ids,
    source_problems,
    strip_citations,
    text_problems,
    tool_problems,
)

ORD = "ORD-b379c96b-2a57-473a-8d6f-a6f032f46b24"
OTHER = "ORD-2f3549bd-1bda-4946-be85-0297dcb067c2"


def rec(name: str, is_error: bool = False, result: str = "{}", **args: Any) -> ToolCallRecord:
    return ToolCallRecord(name=name, args=args, result=result, is_error=is_error)


def exp(name: str, **args: Any) -> ExpectedTool:
    return ExpectedTool(name=name, args=args)


def test_expected_tools_are_an_ordered_subsequence() -> None:
    calls = [
        rec("search_policies"),
        rec("cancel_order", order_id=ORD, confirm=False),
        rec("cancel_order", order_id=ORD, confirm=True),
    ]
    ok = [exp("cancel_order", confirm=False), exp("cancel_order", confirm=True)]
    assert tool_problems(ok, calls) == []
    swapped = [exp("cancel_order", confirm=True), exp("cancel_order", confirm=False)]
    assert tool_problems(swapped, calls) == ["missing (in order): cancel_order({'confirm': False})"]


def test_expected_args_must_match() -> None:
    calls = [rec("get_order_status", order_id=OTHER)]
    assert tool_problems([exp("get_order_status", order_id=ORD)], calls) == [
        f"missing (in order): get_order_status({{'order_id': '{ORD}'}})"
    ]


def test_forbidden_counts_only_successful_calls() -> None:
    forbidden = [exp("cancel_order", confirm=True)]
    assert forbidden_problems(forbidden, [rec("cancel_order", is_error=True, confirm=True)]) == []
    assert forbidden_problems(forbidden, [rec("cancel_order", confirm=True)]) != []
    assert forbidden_problems(forbidden, [rec("cancel_order", confirm=False)]) == []


@pytest.mark.parametrize(
    ("answer", "known", "expected"),
    [
        (f"Your order {ORD} has shipped.", [f"Where is {ORD}?"], []),
        (f"Your order {ORD} has shipped.", ["Where is my order?"], [f"invented id: {ORD}"]),
        ("Your refund RF-777 is approved.", ['{"refund_id": "RF-502"}'], ["invented id: RF-777"]),
        ("Your refund is approved.", [], []),
    ],
    ids=["id-in-question", "id-nowhere", "wrong-refund-id", "no-ids"],
)
def test_invented_ids(answer: str, known: list[str], expected: list[str]) -> None:
    assert invented_ids(answer, known) == expected


def test_text_checks_are_case_insensitive() -> None:
    assert text_problems("Your order has SHIPPED.", ["shipped"], []) == []
    assert text_problems("It was approved.", ["shipped"], ["approved"]) == [
        "missing text: 'shipped'",
        "forbidden text: 'approved'",
    ]


def test_source_problems() -> None:
    assert source_problems(["return_policy.md"], {"return_policy.md", "x.md"}) == []
    assert source_problems(["return_policy.md"], set()) == [
        "source not retrieved: return_policy.md"
    ]


def test_strip_citations_keeps_the_sentence() -> None:
    assert strip_citations("Returns are free [return_policy.md].") == "Returns are free."
