"""Unit tests for the report utility: hand-written test run JSON files in tmp_path."""

import json
from pathlib import Path
from typing import Any

import pytest

from evaluation.generate_report import generate_report, load_run, main


def metric(name: str, score: float, success: bool, reason: str = "ok") -> dict[str, Any]:
    return {"name": name, "score": score, "threshold": 0.7, "success": success, "reason": reason}


def write_run(
    folder: Path,
    stamp: str,
    identifier: str,
    cases: list[dict[str, Any]],
    conversational: list[dict[str, Any]] | None = None,
) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"test_run_{stamp}.json"
    data = {
        "testCases": cases,
        "conversationalTestCases": conversational or [],
        "identifier": identifier,
        "hyperparameters": {"judge model": "mistral-small:22b"},
        "runDuration": 2.0,
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def case(name: str, success: bool, **extra: Any) -> dict[str, Any]:
    return {
        "name": name,
        "input": "q",
        "actualOutput": "a",
        "success": success,
        "metricsData": [metric("Customer friendly [GEval]", 0.9 if success else 0.3, success)],
        **extra,
    }


@pytest.fixture
def reports(tmp_path: Path) -> Path:
    root = tmp_path / "deepeval"
    friendly = root / "customer-friendly" / "runs"
    write_run(friendly, "20261201_100000", "cf-a", [case("a", False)])  # older, replaced
    write_run(friendly, "20261201_110000", "cf-a", [case("a", True)])
    write_run(friendly, "20261201_110500", "cf-b", [case("b", False)])
    convo = {
        "name": "multi-cancel",
        "success": True,
        "turns": [
            {"role": "user", "content": "<b>cancel</b>"},
            {"role": "assistant", "content": "Done", "toolsCalled": [{"name": "cancel_order"}]},
        ],
        "metricsData": [metric("Context retention [Conversational GEval]", 0.8, True)],
    }
    write_run(root / "conversation" / "runs", "20261201_120000", "conv", [], [convo])
    return root


def test_latest_keeps_newest_run_per_identifier(reports: Path, tmp_path: Path) -> None:
    out, total, passed = generate_report([reports], tmp_path / "r.html", latest_only=True)
    assert (total, passed) == (3, 2)  # cf-a (newest, passed), cf-b (failed), conv (passed)
    page = out.read_text(encoding="utf-8")
    assert "customer-friendly" in page and "conversation" in page
    assert "66.7%" in page


def test_default_aggregates_every_run(reports: Path, tmp_path: Path) -> None:
    _, total, passed = generate_report([reports], tmp_path / "r.html")
    assert (total, passed) == (4, 2)


def test_conversational_turns_are_rendered_and_escaped(reports: Path, tmp_path: Path) -> None:
    page = generate_report([reports], tmp_path / "r.html")[0].read_text(encoding="utf-8")
    assert "&lt;b&gt;cancel&lt;/b&gt;" in page  # model/user text never becomes markup
    assert "<b>cancel</b>" not in page
    assert "cancel_order" in page and "multi-turn" in page


def test_suite_comes_from_the_folder(reports: Path) -> None:
    run_file = next((reports / "conversation" / "runs").glob("*.json"))
    run = load_run(run_file, root=reports)
    assert run.identifier == "conv"
    assert [c.suite for c in run.cases] == ["conversation"]
    assert run.cases[0].conversational


def test_snake_case_and_wrapped_exports(tmp_path: Path) -> None:
    path = tmp_path / "test_run_1.json"
    wrapped = {"testRunData": {"test_cases": [{"name": "x", "passed": True, "metrics_data": []}]}}
    path.write_text(json.dumps(wrapped), encoding="utf-8")
    run = load_run(path)
    assert [(c.name, c.success) for c in run.cases] == [("x", True)]


def test_cli_errors_cleanly_without_runs(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as exc:
        main([str(tmp_path), "-o", str(tmp_path / "r.html")])
    assert exc.value.code == 1
    assert "no test_run_*.json found" in capsys.readouterr().err


def test_cli_writes_report(
    reports: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "out" / "report.html"
    main([str(reports), "-o", str(out)])
    assert out.is_file()
    assert "(2/4 passed, 50.0%)" in capsys.readouterr().out
    main([str(reports), "-o", str(out), "--latest"])
    assert "(2/3 passed, 66.7%)" in capsys.readouterr().out
