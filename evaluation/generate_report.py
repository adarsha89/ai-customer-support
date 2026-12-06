"""Aggregate DeepEval test run JSON files into one self-contained HTML report.

Each `evaluate()` call (see `report_config` in test_agent.py) saves one
`test_run_<timestamp>.json`, usually holding one case. This utility merges any number of
them (files or folders, searched recursively) into a single page: run summary, metric
summary, per-suite breakdown, and every test case (single- and multi-turn) with its
metrics, judge reasons, retrieval context and tool calls.

Usage:
    uv run python -m evaluation.generate_report                        # reports/deepeval
    uv run python -m evaluation.generate_report reports/deepeval -o out.html --latest
    uv run python -m evaluation.generate_report run1.json run2.json

By default every run JSON found is aggregated, so re-running a case adds another result.
`--latest` keeps only the newest run per identifier (e.g. `customer-friendly-rag-return-window`)
so a re-run replaces its old result instead. Plain stdlib (no deepeval import), so it also
runs in CI.
"""

from __future__ import annotations

import argparse
import html
import json
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_INPUT = PROJECT_ROOT / "reports" / "deepeval"
DEFAULT_OUTPUT = DEFAULT_INPUT / "sample_deepeval_report.html"
RUN_GLOB = "test_run_*.json"

Json = Mapping[str, Any]


def get(obj: object, *keys: str, default: Any = None) -> Any:
    """First present, non-null key: DeepEval exports use camelCase, older ones snake_case."""
    if isinstance(obj, Mapping):
        for key in keys:
            if obj.get(key) is not None:
                return obj[key]
    return default


def pretty(value: object) -> str:
    if value is None or value == [] or value == {}:
        return "—"
    if isinstance(value, float):
        return f"{value:.3f}"
    if isinstance(value, (dict, list)):
        return json.dumps(value, indent=2, ensure_ascii=False)
    return str(value)


def esc(value: object) -> str:
    return html.escape(pretty(value))


# --------------------------------------------------------------------------- model


@dataclass(frozen=True)
class Metric:
    name: str
    score: float | None
    threshold: float | None
    success: bool | None
    reason: str | None
    error: str | None
    model: str | None

    @classmethod
    def parse(cls, raw: Json) -> Metric:
        score = get(raw, "score")
        return cls(
            name=str(get(raw, "name", "metric", "metricName", default="Unknown metric")),
            score=float(score) if isinstance(score, (int, float)) else None,
            threshold=get(raw, "threshold"),
            success=get(raw, "success", "passed"),
            reason=get(raw, "reason", "evaluationReason"),
            error=get(raw, "error"),
            model=get(raw, "evaluationModel", "evaluation_model"),
        )


@dataclass(frozen=True)
class Case:
    name: str
    suite: str
    run_file: str
    success: bool
    conversational: bool
    metrics: list[Metric]
    raw: Json

    @property
    def status(self) -> str:
        return "passed" if self.success else "failed"


@dataclass
class Run:
    path: Path
    identifier: str
    timestamp: str  # from the file name: test_run_YYYYMMDD_HHMMSS.json
    hyperparameters: Json
    duration: float | None
    cases: list[Case] = field(default_factory=list)


def suite_of(path: Path, root: Path | None) -> str:
    """reports/deepeval/<suite>/runs/test_run_*.json → <suite>."""
    parts = path.parent.parts
    if parts and parts[-1] == "runs":
        parts = parts[:-1]
    if root is not None:
        try:
            rel = Path(*parts).relative_to(root)
            return str(rel) if str(rel) != "." else "default"
        except ValueError:
            pass
    return parts[-1] if parts else "default"


def load_run(path: Path, root: Path | None = None) -> Run:
    raw = json.loads(path.read_text(encoding="utf-8"))
    data: Json = get(raw, "testRunData", "test_run_data", default=raw)
    suite = suite_of(path, root)
    run = Run(
        path=path,
        identifier=str(get(data, "identifier", default="") or path.stem),
        timestamp=path.stem.removeprefix("test_run_"),
        hyperparameters=get(data, "hyperparameters", default={}) or {},
        duration=get(data, "runDuration", "run_duration"),
    )
    for key, conversational in (
        (("testCases", "test_cases"), False),
        (("conversationalTestCases", "conversational_test_cases"), True),
    ):
        for i, tc in enumerate(get(data, *key, default=[]) or [], 1):
            run.cases.append(
                Case(
                    name=str(get(tc, "name", "testCaseName", default=f"{run.identifier} #{i}")),
                    suite=suite,
                    run_file=str(path),
                    success=bool(get(tc, "success", "passed", default=False)),
                    conversational=conversational,
                    metrics=[
                        Metric.parse(m)
                        for m in get(tc, "metricsData", "metrics_data", "metrics", default=[]) or []
                    ],
                    raw=tc,
                )
            )
    return run


def find_run_files(inputs: Iterable[Path]) -> list[Path]:
    files: set[Path] = set()
    for p in inputs:
        if p.is_dir():
            files.update(p.rglob(RUN_GLOB))
        elif p.is_file():
            files.add(p)
        else:
            raise FileNotFoundError(f"no such file or folder: {p}")
    return sorted(files)


def load_runs(files: Sequence[Path], root: Path | None, latest_only: bool) -> list[Run]:
    runs = [load_run(f, root) for f in files]
    if latest_only:
        newest: dict[tuple[str, str], Run] = {}
        for r in runs:
            key = (suite_of(r.path, root), r.identifier)
            if key not in newest or r.timestamp > newest[key].timestamp:
                newest[key] = r
        runs = list(newest.values())
    return sorted(runs, key=lambda r: (suite_of(r.path, root), r.identifier))


# --------------------------------------------------------------------------- stats


@dataclass
class Tally:
    scores: list[float] = field(default_factory=list)
    passed: int = 0
    failed: int = 0

    @property
    def average(self) -> float | None:
        return sum(self.scores) / len(self.scores) if self.scores else None

    @property
    def total(self) -> int:
        return self.passed + self.failed


def metric_tallies(cases: Sequence[Case]) -> dict[str, Tally]:
    tallies: dict[str, Tally] = defaultdict(Tally)
    for case in cases:
        for m in case.metrics:
            t = tallies[m.name]
            if m.score is not None:
                t.scores.append(m.score)
            if m.success is True:
                t.passed += 1
            elif m.success is False:
                t.failed += 1
    return dict(sorted(tallies.items()))


def suite_tallies(cases: Sequence[Case]) -> dict[str, Tally]:
    tallies: dict[str, Tally] = defaultdict(Tally)
    for case in cases:
        t = tallies[case.suite]
        if case.success:
            t.passed += 1
        else:
            t.failed += 1
    return dict(sorted(tallies.items()))


def rate(passed: int, total: int) -> str:
    return f"{passed / total * 100:.1f}%" if total else "—"


# --------------------------------------------------------------------------- html


def _section(title: str, value: object) -> str:
    if value in (None, "", [], {}):
        return ""
    return f"<h4>{html.escape(title)}</h4><pre>{esc(value)}</pre>"


def _metrics_table(metrics: Sequence[Metric]) -> str:
    if not metrics:
        return "<p class='muted'>No metrics.</p>"
    rows = "".join(
        f"<tr class='{'passed' if m.success else 'failed'}'>"
        f"<td>{esc(m.name)}</td><td class='num'>{esc(m.score)}</td>"
        f"<td class='num'>{esc(m.threshold)}</td>"
        f"<td><span class='badge {'passed' if m.success else 'failed'}'>"
        f"{'PASS' if m.success else 'FAIL'}</span></td>"
        f"<td><pre>{esc(m.error or m.reason)}</pre></td><td>{esc(m.model)}</td></tr>"
        for m in metrics
    )
    return (
        "<div class='table-wrap'><table><thead><tr><th>Metric</th><th>Score</th>"
        "<th>Threshold</th><th>Result</th><th>Reason</th><th>Judge</th></tr></thead>"
        f"<tbody>{rows}</tbody></table></div>"
    )


def _turns(raw: Json) -> str:
    out: list[str] = []
    for turn in get(raw, "turns", default=[]) or []:
        role = str(get(turn, "role", default="?"))
        extras = _section("Tools called", get(turn, "toolsCalled", "tools_called")) + _section(
            "Retrieval context", get(turn, "retrievalContext", "retrieval_context")
        )
        out.append(
            f"<div class='turn {html.escape(role)}'><div class='role'>{html.escape(role)}</div>"
            f"<pre>{esc(get(turn, 'content'))}</pre>{extras}</div>"
        )
    return "<h4>Conversation</h4>" + "".join(out) if out else ""


def _case(index: int, case: Case) -> str:
    raw = case.raw
    body = (
        _turns(raw)
        + _section("Scenario", get(raw, "scenario"))
        + _section("Expected outcome", get(raw, "expectedOutcome", "expected_outcome"))
        + _section("Input", get(raw, "input"))
        + _section("Actual output", get(raw, "actualOutput", "actual_output"))
        + _section("Expected output", get(raw, "expectedOutput", "expected_output"))
        + _section("Retrieval context", get(raw, "retrievalContext", "retrieval_context"))
        + _section("Tools called", get(raw, "toolsCalled", "tools_called"))
        + _section("Expected tools", get(raw, "expectedTools", "expected_tools"))
        + "<h4>Metrics</h4>"
        + _metrics_table(case.metrics)
        + f"<details class='raw'><summary>Raw JSON · {html.escape(case.run_file)}</summary>"
        f"<pre>{esc(dict(raw))}</pre></details>"
    )
    kind = "multi-turn" if case.conversational else "single-turn"
    return (
        f"<details class='case {case.status}' data-suite='{html.escape(case.suite)}'>"
        f"<summary><span>{index}. {html.escape(case.name)}</span>"
        f"<span class='meta'>{html.escape(case.suite)} · {kind}</span>"
        f"<span class='badge {case.status}'>{case.status.upper()}</span></summary>"
        f"<div class='details'>{body}</div></details>"
    )


def _tally_rows(tallies: Mapping[str, Tally], with_avg: bool) -> str:
    rows = []
    for name, t in tallies.items():
        avg = f"<td class='num'>{esc(t.average)}</td>" if with_avg else ""
        rows.append(
            f"<tr><td>{html.escape(name)}</td>{avg}<td class='num'>{t.passed}</td>"
            f"<td class='num'>{t.failed}</td><td class='num'>{rate(t.passed, t.total)}</td></tr>"
        )
    return "".join(rows)


CSS = """
:root{--bg:#f5f7fa;--card:#fff;--text:#1f2933;--muted:#616e7c;--border:#dde3ea;
--code:#f1f3f5;--head:#edf1f5;--pass:#16834a;--fail:#c62828;--pass-bg:#e6f4ec;--fail-bg:#fdecea}
@media (prefers-color-scheme:dark){:root{--bg:#121417;--card:#1c1f24;--text:#e4e7eb;
--muted:#9aa5b1;--border:#323840;--code:#25292f;--head:#252a31;--pass:#4cc38a;--fail:#ff6b6b;
--pass-bg:#183526;--fail-bg:#3d1f1f}}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:24px 16px;
background:var(--bg);color:var(--text)}
.container{max-width:1300px;margin:auto}
h1{margin:0 0 4px}.muted{color:var(--muted)}
.card,details.case,.stat{background:var(--card);border:1px solid var(--border);border-radius:8px}
.card{padding:16px 20px;margin:16px 0}
.stats{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:12px;margin:16px 0}
.stat{padding:16px}.stat b{display:block;font-size:28px}
table{width:100%;border-collapse:collapse}
th,td{padding:8px 10px;border:1px solid var(--border);text-align:left;vertical-align:top}
th{background:var(--head)}td.num{text-align:right;font-variant-numeric:tabular-nums}
.table-wrap{overflow-x:auto}
details.case{margin-bottom:10px}
details.case>summary{padding:12px 16px;cursor:pointer;display:flex;gap:12px;align-items:center;
flex-wrap:wrap}
details.case>summary span:first-child{flex:1;font-weight:600;overflow-wrap:anywhere}
.meta{color:var(--muted);font-size:13px}
.details{padding:0 16px 16px}
.badge{font-size:12px;font-weight:700;padding:2px 8px;border-radius:10px}
.badge.passed{color:var(--pass);background:var(--pass-bg)}
.badge.failed{color:var(--fail);background:var(--fail-bg)}
b.passed{color:var(--pass)}b.failed{color:var(--fail)}
pre{background:var(--code);padding:10px;border-radius:6px;white-space:pre-wrap;
overflow-wrap:anywhere;max-height:360px;overflow-y:auto;margin:4px 0;font-size:13px}
td pre{max-height:200px}
.turn{border-left:3px solid var(--border);padding-left:10px;margin:8px 0}
.turn.user{border-color:#3b82f6}.turn.assistant{border-color:var(--pass)}
.role{font-size:12px;font-weight:700;text-transform:uppercase;color:var(--muted)}
.filters{display:flex;gap:10px;flex-wrap:wrap;margin-bottom:12px}
input,select{padding:8px 10px;border:1px solid var(--border);border-radius:6px;
background:var(--card);color:var(--text);min-width:0;flex:1 1 180px}
details.raw summary{cursor:pointer;color:var(--muted);margin-top:12px;overflow-wrap:anywhere}
"""

JS = """
function filterCases(){
  const q=document.getElementById('search').value.toLowerCase();
  const s=document.getElementById('status').value;
  const suite=document.getElementById('suite').value;
  let shown=0;
  document.querySelectorAll('details.case').forEach(el=>{
    const ok=el.innerText.toLowerCase().includes(q)
      &&(s==='all'||el.classList.contains(s))
      &&(suite==='all'||el.dataset.suite===suite);
    el.style.display=ok?'':'none'; if(ok) shown++;
  });
  document.getElementById('shown').textContent=shown;
}
"""


def render(runs: Sequence[Run], sources: Sequence[Path]) -> str:
    cases = [c for r in runs for c in r.cases]
    # failed first, then by suite and name: the page opens on what needs attention
    cases.sort(key=lambda c: (c.success, c.suite, c.name))
    total = len(cases)
    passed = sum(c.success for c in cases)
    duration = sum(r.duration or 0.0 for r in runs)
    hyper: dict[str, set[str]] = defaultdict(set)
    for r in runs:
        for k, v in r.hyperparameters.items():
            hyper[k].add(pretty(v))
    hyper_rows = "".join(
        f"<tr><td>{html.escape(k)}</td><td>{html.escape(', '.join(sorted(v)))}</td></tr>"
        for k, v in sorted(hyper.items())
    )
    suites = suite_tallies(cases)
    suite_opts = "".join(f"<option>{html.escape(s)}</option>" for s in suites)
    stamps = sorted(r.timestamp for r in runs)
    span = f"{stamps[0]} → {stamps[-1]}" if stamps else "—"

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>DeepEval Evaluation Report</title><style>{CSS}</style></head>
<body><div class="container">
<h1>DeepEval Evaluation Report</h1>
<p class="muted">Generated {datetime.now().isoformat(timespec="seconds")} ·
{len(runs)} run file(s) from {html.escape(", ".join(str(s) for s in sources))} ·
runs {html.escape(span)}</p>

<div class="stats">
<div class="stat"><b>{total}</b>Test cases</div>
<div class="stat"><b class="passed">{passed}</b>Passed</div>
<div class="stat"><b class="failed">{total - passed}</b>Failed</div>
<div class="stat"><b>{rate(passed, total)}</b>Pass rate</div>
<div class="stat"><b>{duration:.0f}s</b>Judge time</div>
</div>

<section class="card"><h2>Configuration</h2>
<p class="muted">Several values for one key mean the runs aren't comparable.</p>
<div class="table-wrap"><table><thead><tr><th>Hyperparameter</th><th>Value(s)</th></tr></thead>
<tbody>{hyper_rows or "<tr><td colspan='2'>None logged</td></tr>"}</tbody></table></div>
</section>

<section class="card"><h2>Metric summary</h2><div class="table-wrap"><table>
<thead><tr><th>Metric</th><th>Avg score</th><th>Passed</th><th>Failed</th><th>Pass rate</th></tr>
</thead><tbody>{_tally_rows(metric_tallies(cases), with_avg=True)}</tbody></table></div></section>

<section class="card"><h2>Suites</h2><div class="table-wrap"><table>
<thead><tr><th>Suite</th><th>Passed</th><th>Failed</th><th>Pass rate</th></tr></thead>
<tbody>{_tally_rows(suites, with_avg=False)}</tbody></table></div></section>

<section class="card"><h2>Test cases (<span id="shown">{total}</span>)</h2>
<div class="filters">
<input id="search" placeholder="Search cases, outputs, reasons…" oninput="filterCases()">
<select id="status" onchange="filterCases()"><option value="all">All results</option>
<option value="passed">Passed</option><option value="failed">Failed</option></select>
<select id="suite" onchange="filterCases()"><option value="all">All suites</option>
{suite_opts}</select></div>
{"".join(_case(i, c) for i, c in enumerate(cases, 1)) or "<p class='muted'>No test cases.</p>"}
</section>
</div><script>{JS}</script></body></html>
"""


def generate_report(
    inputs: Sequence[Path], output: Path, *, latest_only: bool = False
) -> tuple[Path, int, int]:
    """Write the report; returns (output path, cases, passed)."""
    files = find_run_files(inputs)
    if not files:
        raise FileNotFoundError(f"no {RUN_GLOB} found in: {', '.join(map(str, inputs))}")
    root = inputs[0] if len(inputs) == 1 and inputs[0].is_dir() else None
    runs = load_runs(files, root, latest_only)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(render(runs, inputs), encoding="utf-8")
    cases = [c for r in runs for c in r.cases]
    return output, len(cases), sum(c.success for c in cases)


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument(
        "inputs",
        nargs="*",
        type=Path,
        default=[DEFAULT_INPUT],
        help=f"test_run JSON files or folders (default: {DEFAULT_INPUT})",
    )
    parser.add_argument("-o", "--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument(
        "--latest",
        action="store_true",
        help="keep only the newest run per identifier (default: every run)",
    )
    args = parser.parse_args(argv)
    try:
        out, total, passed = generate_report(args.inputs, args.output, latest_only=args.latest)
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        parser.exit(1, f"error: {exc}\n")
    print(f"HTML report: {out}  ({passed}/{total} passed, {rate(passed, total)})")


if __name__ == "__main__":
    main()
