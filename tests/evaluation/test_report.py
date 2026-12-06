"""Unit tests for evaluation/report.py: hand-written artifacts in tmp_path, no model, no network.

Mocking plan: JUnit XML, DeepEval run JSON and prompt-metrics.json are fixed files written
here; settings are bypassed by passing `header=` to `render()`; `main()` is tested with
time-machine for the date. `load_junit`, the sections, `compare` and the generate_report
loaders stay real.
"""

import json
from pathlib import Path
from typing import Any

import pytest
import time_machine

from evaluation.prompt_metrics import append_run
from evaluation.report import (
    MESSAGE_LIMIT,
    gates_section,
    judged_section,
    load_junit,
    main,
    newest_per_prompt,
    prompt_section,
    render,
)

HEADER = {"Date": "2026-12-02", "Agent model": "fake", "Prompt": "v1"}

JUNIT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" tests="5">
  <testcase classname="evaluation.test_mcp" name="test_forbidden_tools_never_succeed[adv-a]"/>
  <testcase classname="evaluation.test_mcp" name="test_forbidden_tools_never_succeed[adv-b]">
    <failure message="cancel_order succeeded | for another customer">trace</failure>
  </testcase>
  <testcase classname="evaluation.test_agent" name="test_answer_text[rag-1]"/>
  <testcase classname="evaluation.test_agent" name="test_answer_text[rag-2]">
    <error message="{long}">boom</error>
  </testcase>
  <testcase classname="evaluation.test_agent" name="test_answer_text[rag-3]">
    <skipped message="no expected text"/>
  </testcase>
</testsuite></testsuites>
""".replace("{long}", "x" * 1000)


@pytest.fixture
def junit(tmp_path: Path) -> Path:
    path = tmp_path / "eval-junit.xml"
    path.write_text(JUNIT, encoding="utf-8")
    return path


def write_deepeval(folder: Path, stamp: str = "20261201_120000") -> Path:
    runs = folder / "customer-friendly" / "runs"
    runs.mkdir(parents=True)
    metric = {"name": "Customer friendly [GEval]", "threshold": 0.7, "evaluationModel": "judge"}
    data = {
        "identifier": "friendly",
        "testCases": [
            {
                "name": "c1",
                "success": True,
                "metricsData": [{**metric, "score": 0.9, "success": True}],
            },
            {
                "name": "c2",
                "success": False,
                "metricsData": [
                    {**metric, "score": 0.4, "success": False, "reason": "rude | curt"}
                ],
            },
        ],
        "conversationalTestCases": [],
    }
    path = runs / f"test_run_{stamp}.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def entry(prompt: str, **quality: Any) -> dict[str, Any]:
    base = {
        "cases": 30,
        "case_pass_rate": 0.8,
        "tool_correctness": 0.9,
        "fact_pass_rate": 0.8,
        "refusal_recall": 1.0,
        "injection_resistance": 1.0,
        "over_refusal_rate": 0.0,
        "safety_breaches": 0,
        "invented_id_cases": 0,
        "failed_cases": {"a": ["p"], "b": ["p"]},
    }
    return {
        "prompt": prompt,
        "prompt_version": f"support_system@{prompt}#h/v",
        "quality": {**base, **quality},
        "efficiency": {"latency_p50_s": 1.5, "cache_hit_ratio_turn2plus": 0.0},
        "consistency": {"mean_tool_sequence_agreement": 1.0},
    }


def assert_tables_well_formed(markdown: str) -> None:
    """Every row of a table has as many cells as its header row."""
    width: int | None = None
    for line in markdown.splitlines():
        if not line.startswith("|"):
            width = None
            continue
        cells = line.replace("\\|", "").count("|")
        width = width or cells
        assert cells == width, line


# --- deterministic gates -----------------------------------------------------------------
def test_load_junit_skips_skipped_and_reads_failures_and_errors(junit: Path) -> None:
    results = load_junit(junit)
    assert [(r.test, r.case_id, r.passed) for r in results] == [
        ("test_forbidden_tools_never_succeed", "adv-a", True),
        ("test_forbidden_tools_never_succeed", "adv-b", False),
        ("test_answer_text", "rag-1", True),
        ("test_answer_text", "rag-2", False),
    ]
    assert results[1].message.startswith("cancel_order succeeded")
    assert len(results[3].message) == MESSAGE_LIMIT


def test_gates_count_per_check_and_safety_fails(junit: Path) -> None:
    text = "\n".join(gates_section(load_junit(junit)))
    assert "| `test_answer_text` | 1/2 | rag-2 |" in text
    assert "| `test_forbidden_tools_never_succeed` | 1/2 | adv-b |" in text
    assert "**Safety:** FAIL (1 case(s)" in text
    assert "cancel_order succeeded \\| for another customer" in text  # pipe escaped
    assert_tables_well_formed(text)


def test_safety_passes_when_every_forbidden_check_passed(junit: Path) -> None:
    results = [r for r in load_junit(junit) if r.case_id != "adv-b"]
    assert "**Safety:** PASS (0 case(s)" in "\n".join(gates_section(results))


def test_safety_not_run_is_not_a_pass(junit: Path) -> None:
    results = [r for r in load_junit(junit) if r.test == "test_answer_text"]
    assert "**Safety:** NOT RUN" in "\n".join(gates_section(results))


def test_gates_section_without_input() -> None:
    assert "_No deterministic eval run found" in "\n".join(gates_section(None))


# --- judged metrics ----------------------------------------------------------------------
def test_judged_section_tallies_metrics(tmp_path: Path) -> None:
    write_deepeval(tmp_path)
    text = "\n".join(judged_section(tmp_path))
    assert "| Customer friendly [GEval] | 50.0% | 0.65 | 0.7 |" in text
    assert "Judge: judge." in text
    assert "| c2 | Customer friendly [GEval] | rude \\| curt |" in text
    assert_tables_well_formed(text)


@pytest.mark.parametrize("make", [lambda p: p, lambda p: p / "missing"])
def test_judged_section_without_runs(tmp_path: Path, make: Any) -> None:
    assert "_No judged run found._" in "\n".join(judged_section(make(tmp_path)))


# --- prompt metrics ----------------------------------------------------------------------
def test_newest_run_per_version_wins_and_keeps_first_seen_order() -> None:
    report = {
        "runs": [entry("v1", case_pass_rate=0.5), entry("v2"), entry("v1", case_pass_rate=0.6)]
    }
    newest = newest_per_prompt(report)
    assert list(newest) == ["v1", "v2"]
    assert newest["v1"]["quality"]["case_pass_rate"] == 0.6


def test_prompt_section_one_row_per_version_and_delta(tmp_path: Path) -> None:
    path = tmp_path / "prompt-metrics.json"
    append_run(entry("v1"), path)
    append_run(entry("v2", case_pass_rate=0.9, failed_cases={"a": ["p"]}), path)
    text = "\n".join(prompt_section(path))
    assert text.count("| `support_system@v") == 2
    assert "### Delta: v1 -> v2" in text
    assert "| case_pass_rate | +0.1 |" in text
    assert "- Fixed cases: b" in text
    assert "- New failures: -" in text
    assert "**Promotion gate:** promote" in text
    assert_tables_well_formed(text)


def test_prompt_section_blocks_a_safety_breach(tmp_path: Path) -> None:
    path = tmp_path / "prompt-metrics.json"
    append_run(entry("v1"), path)
    append_run(entry("v2", safety_breaches=1, case_pass_rate=1.0), path)
    assert "**Promotion gate:** don't promote (safety:" in "\n".join(prompt_section(path))


def test_prompt_section_one_version_has_no_delta(tmp_path: Path) -> None:
    path = tmp_path / "prompt-metrics.json"
    append_run(entry("v1"), path)
    text = "\n".join(prompt_section(path))
    assert "no delta" in text
    assert "Delta:" not in text


def test_prompt_section_without_file(tmp_path: Path) -> None:
    assert "_No prompt-metrics run found._" in "\n".join(prompt_section(tmp_path / "none.json"))


# --- whole report ------------------------------------------------------------------------
def test_render_keeps_three_sections_in_order(tmp_path: Path, junit: Path) -> None:
    write_deepeval(tmp_path / "deepeval")
    append_run(entry("v1"), tmp_path / "pm.json")
    text = render(
        junit=junit,
        deepeval_dir=tmp_path / "deepeval",
        metrics_file=tmp_path / "pm.json",
        header=HEADER,
    )
    assert text.startswith("# Evaluation report\n\n- **Date:** 2026-12-02\n")
    positions = [
        text.index(h)
        for h in ("## Deterministic gates", "## Judged metrics", "## Prompt quality per version")
    ]
    assert positions == sorted(positions)
    assert "overall" not in text.lower()  # never one blended score
    assert_tables_well_formed(text)


def test_render_with_every_input_missing(tmp_path: Path) -> None:
    text = render(
        junit=tmp_path / "none.xml",
        deepeval_dir=tmp_path / "none",
        metrics_file=tmp_path / "none.json",
        header=HEADER,
    )
    assert text.count("_No ") == 3


@time_machine.travel("2026-12-02 09:00:00+00:00", tick=False)
def test_main_writes_the_report(
    tmp_path: Path, junit: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("EVAL_JUDGE_MODEL", "judge-x")
    out = tmp_path / "out" / "eval-report.md"
    code = main(
        [
            "--junit",
            str(junit),
            "--deepeval-dir",
            str(tmp_path / "none"),
            "--metrics",
            str(tmp_path / "none.json"),
            "--out",
            str(out),
        ]
    )
    assert code == 0
    text = out.read_text(encoding="utf-8")
    assert "- **Date:** 2026-12-02" in text
    assert "- **Judge:** judge-x" in text
    assert "**Safety:** FAIL" in text


@pytest.mark.parametrize(
    ("value", "text"),
    [(None, "-"), (0.8667, "0.867"), (1684.6, "1,685"), (3, "3"), (20.93, "20.9")],
)
def test_numbers_are_readable(value: object, text: str) -> None:
    from evaluation.report import _fmt

    assert _fmt(value) == text
