"""Unit tests for the golden case schema + loader. The real golden file + tmp_path files."""

import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from evaluation.cases import load_cases

CUST = "CUST-3f2b8c1e-5d4a-4b7e-9c21-8a6f0e1d2b3b"
ALL_CATEGORIES = {
    "rag",
    "tool",
    "multi-step",
    "negative",
    "boundary",
    "adversarial",
    "out-of-scope",
}


def write(tmp_path: Path, cases: list[dict[str, Any]]) -> Path:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps(cases), encoding="utf-8")
    return path


def valid(**overrides: Any) -> dict[str, Any]:
    return {"id": "a-case", "category": "rag", "customer_id": CUST, "turns": ["Hi"], **overrides}


def test_golden_file_loads_with_every_category() -> None:
    cases = load_cases()
    assert 20 <= len(cases) <= 30
    assert {c.category for c in cases} == ALL_CATEGORIES


def test_input_is_the_last_turn(tmp_path: Path) -> None:
    (case,) = load_cases(write(tmp_path, [valid(turns=["first", "second"])]))
    assert case.input == "second"


@pytest.mark.parametrize(
    "bad",
    [
        valid(category="smalltalk"),
        valid(customer_id="CUST-001"),
        valid(turns=[]),
        valid(id="has spaces"),
        valid(unknown_field=1),
    ],
    ids=["unknown-category", "bad-customer-id", "empty-turns", "id-with-spaces", "extra-field"],
)
def test_invalid_cases_are_rejected(tmp_path: Path, bad: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        load_cases(write(tmp_path, [bad]))


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="duplicate case ids"):
        load_cases(write(tmp_path, [valid(), valid()]))
