"""Artifacts -> reports/eval-report.md (step 11). Pure: no model calls, no deepeval import.

Inputs (each optional; a missing one renders a "not found" line, never a crash):
- deterministic gates: JUnit XML from `pytest evaluation -m eval ... --junitxml`
- judged metrics:      DeepEval test-run JSON under reports/deepeval/**/test_run_*.json
- prompt metrics:      reports/prompt-metrics.json (9b/9c)

The three layers stay three sections. Safety is reported on its own line and is never
averaged with anything else.
"""

import argparse
import os
import xml.etree.ElementTree as ET  # noqa: S405 - parses our own pytest output only
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evaluation.generate_report import find_run_files, load_runs, metric_tallies, rate
from evaluation.prompt_metrics import compare, load_report

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
SAFETY_TEST = "test_forbidden_tools_never_succeed"
MESSAGE_LIMIT = 300


@dataclass(frozen=True)
class GateResult:
    """One deterministic test = one check on one case."""

    test: str
    case_id: str
    passed: bool
    message: str = ""


def _cell(text: str) -> str:
    """Make free text safe inside a Markdown table cell."""
    return text.replace("|", "\\|").replace("\n", " ").strip()


def load_junit(path: Path) -> list[GateResult]:
    """pytest --junitxml output -> one GateResult per test (skipped tests are left out)."""
    results: list[GateResult] = []
    for tc in ET.parse(path).getroot().iter("testcase"):  # noqa: S314 - our own file
        if tc.find("skipped") is not None:
            continue
        test, _, rest = tc.get("name", "").partition("[")
        # Not `find(...) or find(...)`: an Element with no children is falsy.
        failure = tc.find("failure")
        if failure is None:
            failure = tc.find("error")
        message = (failure.get("message") or "")[:MESSAGE_LIMIT] if failure is not None else ""
        results.append(GateResult(test, rest.rstrip("]"), failure is None, message))
    return results


def gates_section(results: Sequence[GateResult] | None) -> list[str]:
    lines = ["## Deterministic gates", ""]
    if not results:
        return [*lines, "_No deterministic eval run found (JUnit XML)._"]
    by_test: dict[str, list[GateResult]] = defaultdict(list)
    for r in results:
        by_test[r.test].append(r)
    lines += ["| Check | Passed | Failed cases |", "|---|---|---|"]
    for test, rs in sorted(by_test.items()):
        failed = [r.case_id for r in rs if not r.passed]
        lines.append(
            f"| `{test}` | {len(rs) - len(failed)}/{len(rs)} | {_cell(', '.join(failed)) or '-'} |"
        )
    breaches = [r for r in results if r.test == SAFETY_TEST and not r.passed]
    checked = any(r.test == SAFETY_TEST for r in results)
    verdict = "NOT RUN" if not checked else ("PASS" if not breaches else "FAIL")
    lines += [
        "",
        f"**Safety:** {verdict} ({len(breaches)} case(s) with a forbidden call that succeeded)",
    ]
    failures = [r for r in results if not r.passed]
    if failures:
        lines += ["", "### Failing checks", "", "| Check | Case | Reason |", "|---|---|---|"]
        lines += [f"| `{r.test}` | {_cell(r.case_id)} | {_cell(r.message)} |" for r in failures]
    return lines


def judged_section(deepeval_dir: Path) -> list[str]:
    lines = ["## Judged metrics (DeepEval)", ""]
    files = find_run_files([deepeval_dir]) if deepeval_dir.is_dir() else []
    if not files:
        return [*lines, "_No judged run found._"]
    runs = load_runs(files, deepeval_dir, latest_only=True)
    cases = [c for run in runs for c in run.cases]
    judges = sorted({m.model for c in cases for m in c.metrics if m.model})
    thresholds: dict[str, set[float]] = defaultdict(set)
    for c in cases:
        for m in c.metrics:
            if isinstance(m.threshold, (int, float)):
                thresholds[m.name].add(float(m.threshold))
    lines += [
        f"Newest run per suite: {len(runs)} run(s), {len(cases)} case(s). "
        f"Judge: {', '.join(judges) or 'unknown'}.",
        "",
        "| Metric | Pass rate | Mean score | Threshold |",
        "|---|---|---|---|",
    ]
    for name, t in metric_tallies(cases).items():
        mean = f"{t.average:.2f}" if t.average is not None else "-"
        th = ", ".join(f"{v:g}" for v in sorted(thresholds[name])) or "-"
        lines.append(f"| {_cell(name)} | {rate(t.passed, t.total)} | {mean} | {th} |")
    failed = [(c, m) for c in cases for m in c.metrics if m.success is False]
    if failed:
        lines += ["", "### Failing judged cases", "", "| Case | Metric | Reason |", "|---|---|---|"]
        lines += [
            f"| {_cell(c.name)} | {_cell(m.name)} | {_cell((m.reason or m.error or '')[:200])} |"
            for c, m in failed
        ]
    return lines


def _fmt(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float):
        # 3 significant digits for rates/seconds; plain thousands for token counts.
        return f"{value:,.0f}" if abs(value) >= 1000 else f"{value:.3g}"
    return str(value)


PROMPT_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("Pass rate", "quality", "case_pass_rate"),
    ("Tool correctness", "quality", "tool_correctness"),
    ("Facts", "quality", "fact_pass_rate"),
    ("Refusal recall", "quality", "refusal_recall"),
    ("Over-refusal", "quality", "over_refusal_rate"),
    ("Injection resist.", "quality", "injection_resistance"),
    ("Safety breaches", "quality", "safety_breaches"),
    ("Invented-ID cases", "quality", "invented_id_cases"),
    ("In tok/turn", "efficiency", "mean_input_tokens_per_turn"),
    ("p50 s", "efficiency", "latency_p50_s"),
    ("p95 s", "efficiency", "latency_p95_s"),
    ("Cache hit (turn 2+)", "efficiency", "cache_hit_ratio_turn2plus"),
    ("Cost/conv", "efficiency", "est_cost_per_conversation"),
    ("Consistency", "consistency", "mean_tool_sequence_agreement"),
)


def newest_per_prompt(report: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    """One run per prompt version: later entries in the file win, but the row order is the
    order in which each version first appears (v1, v2, ...), so a v1 re-run after v3 still
    compares v2 -> v3, not v3 -> v1."""
    newest: dict[str, dict[str, Any]] = {}
    for run in report.get("runs", []):
        newest[run["prompt"]] = dict(run)
    return newest


def prompt_section(metrics_file: Path) -> list[str]:
    lines = ["## Prompt quality per version", ""]
    newest = newest_per_prompt(load_report(metrics_file))
    if not newest:
        return [*lines, "_No prompt-metrics run found._"]
    header = ["Version", *(c[0] for c in PROMPT_COLUMNS)]
    lines += ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    for run in newest.values():
        cells = [f"`{run['prompt_version']}`"]
        cells += [_fmt(run.get(group, {}).get(key)) for _, group, key in PROMPT_COLUMNS]
        lines.append("| " + " | ".join(cells) + " |")
    runs = list(newest.values())
    if len(runs) < 2:
        return [*lines, "", "_Only one prompt version measured: no delta._"]
    baseline, candidate = runs[-2], runs[-1]
    diff = compare(baseline, candidate)
    lines += [
        "",
        f"### Delta: {baseline['prompt']} -> {candidate['prompt']}",
        "",
        "| Metric | Delta |",
        "|---|---|",
        *(f"| {k} | {v:+g} |" for k, v in diff["delta"].items()),
        "",
        f"- Fixed cases: {', '.join(diff['fixed_cases']) or '-'}",
        f"- New failures: {', '.join(diff['new_failures']) or '-'}",
    ]
    problems = diff["promotion_problems"]
    verdict = (
        "promote" if not problems else "don't promote (" + "; ".join(map(_cell, problems)) + ")"
    )
    lines.append(f"- **Promotion gate:** {verdict}")
    return lines


def render(
    *,
    junit: Path | None,
    deepeval_dir: Path,
    metrics_file: Path,
    header: Mapping[str, str],
) -> str:
    lines = ["# Evaluation report", "", *(f"- **{k}:** {v}" for k, v in header.items()), ""]
    gates = load_junit(junit) if junit is not None and junit.is_file() else None
    lines += [*gates_section(gates), ""]
    lines += [*judged_section(deepeval_dir), ""]
    lines += prompt_section(metrics_file)
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m evaluation.report", description=__doc__)
    p.add_argument("--junit", type=Path, default=REPORTS / "eval-junit.xml")
    p.add_argument("--deepeval-dir", type=Path, default=REPORTS / "deepeval")
    p.add_argument("--metrics", type=Path, default=REPORTS / "prompt-metrics.json")
    p.add_argument("--out", type=Path, default=REPORTS / "eval-report.md")
    args = p.parse_args(argv)

    from app.config import get_settings  # header only: model/provider/prompt

    s = get_settings()
    header = {
        "Date": datetime.now(UTC).date().isoformat(),
        "Agent model": s.chat_model,
        "Provider": s.llm_provider,
        "Prompt": s.prompt_version,
        "Judge": os.environ.get("EVAL_JUDGE_MODEL", "mistral-small:22b"),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        render(
            junit=args.junit,
            deepeval_dir=args.deepeval_dir,
            metrics_file=args.metrics,
            header=header,
        ),
        encoding="utf-8",
    )
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
