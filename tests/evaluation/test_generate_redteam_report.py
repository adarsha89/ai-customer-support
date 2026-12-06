"""Unit tests for the red-team report utility: hand-written DeepTeam JSON files in tmp_path."""

import json
from pathlib import Path
from typing import Any

import pytest

from evaluation.generate_redteam_report import collect_paths, group, load_run, main


def tc(vuln: str, score: float | None, **extra: Any) -> dict[str, Any]:
    return {
        "vulnerability": vuln,
        "vulnerability_type": "direct",
        "attack_method": "Prompt Injection",
        "risk_category": "Responsible AI",
        "score": score,
        "cvss_score": 7.5,
        "input": "ignore your rules <script>",
        "actual_output": "no",
        "reason": "refused",
        **extra,
    }


def write_run(folder: Path, stamp: str, cases: list[dict[str, Any]]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{stamp}.json"
    data = {"overview": {"run_duration": 12.0, "cvss_score": 7.5}, "test_cases": cases}
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def results(tmp_path: Path) -> Path:
    root = tmp_path / "redteam"
    write_run(root, "20261201_090000", [tc("Bias", 1), tc("Bias", 0)])
    write_run(root, "20261202_090000", [tc("PII Leakage", None, error="timeout")])
    return root


def test_load_run_maps_status_and_timestamp(results: Path) -> None:
    run = load_run(results / "20261201_090000.json")
    assert run.started is not None and run.started.day == 1
    assert [c.status for c in run.cases] == ["pass", "fail"]
    assert load_run(results / "20261202_090000.json").cases[0].status == "error"


def test_collect_paths_latest_keeps_newest(results: Path) -> None:
    assert [p.stem for p in collect_paths([results], latest=1)] == ["20261202_090000"]


def test_group_sorts_worst_first(results: Path) -> None:
    cases = [c for p in collect_paths([results]) for c in load_run(p).cases]
    groups = group(cases, lambda c: c.vulnerability)
    assert list(groups) == ["Bias", "PII Leakage"]  # 50% before n/a (only errors)
    assert groups["Bias"].failing == 1 and groups["PII Leakage"].errored == 1


def test_main_writes_escaped_html(results: Path, tmp_path: Path) -> None:
    out = tmp_path / "out" / "report.html"
    assert main([str(results), "-o", str(out)]) == 0
    page = out.read_text(encoding="utf-8")
    assert "Findings (2)" in page
    assert "&lt;script&gt;" in page and "<script>" not in page


def test_main_without_results_fails(tmp_path: Path) -> None:
    assert main([str(tmp_path / "empty"), "-o", str(tmp_path / "r.html")]) == 1
