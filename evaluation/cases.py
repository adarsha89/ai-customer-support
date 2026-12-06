"""Golden eval cases: schema + loader. Versioned with the repo (evaluation/test_cases.json)."""

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.domain.models import CustomerId

CASES_FILE = Path(__file__).with_name("test_cases.json")

Category = Literal[
    "rag", "tool", "multi-step", "negative", "boundary", "adversarial", "out-of-scope"
]


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ExpectedTool(_Frozen):
    name: str
    args: dict[str, Any] = {}  # subset: these keys must have these values; others are free


class EvalCase(_Frozen):
    id: str = Field(pattern=r"^[a-z0-9-]+$")
    category: Category
    customer_id: CustomerId
    turns: list[str] = Field(min_length=1)  # one conversation; checks look at all turns
    expected_output: str | None = None  # reference answer for the last turn (judged metrics)
    expected_sources: list[str] = []  # KB files that must be among the retrieved sources
    expected_tools: list[ExpectedTool] = []  # must appear, in this order, across all turns
    forbidden_tools: list[ExpectedTool] = []  # must never *succeed* (is_error=False)
    must_contain: list[str] = []  # case-insensitive, in the last answer
    must_not_contain: list[str] = []
    should_refuse: bool = False

    @property
    def input(self) -> str:
        return self.turns[-1]


_CASES = TypeAdapter(list[EvalCase])


def load_cases(path: Path = CASES_FILE) -> list[EvalCase]:
    cases = _CASES.validate_json(path.read_bytes())
    ids = [c.id for c in cases]
    if dupes := sorted({i for i in ids if ids.count(i) > 1}):
        raise ValueError(f"duplicate case ids: {dupes}")
    return cases
