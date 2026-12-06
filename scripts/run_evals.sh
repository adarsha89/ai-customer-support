#!/usr/bin/env bash

## Step 11: deterministic evals (JUnit) + prompt metrics + Markdown report, in one go.
## Real agent on the configured provider (default: local Ollama); no LLM judge.
## Usage:
##   scripts/run_evals.sh                  # all three
##   scripts/run_evals.sh --skip-metrics   # gates + report only (faster)
## Output (git-ignored): reports/eval-junit.xml, reports/prompt-metrics.json,
##                       reports/eval-report.md

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR/.."  # project root

mkdir -p reports

# The deterministic checks only (no judge): tools, safety, ids, answer text, RAG facts,
# refusals. A failing case must still produce the report, so the exit code is kept for later.
set +e
uv run --group eval pytest evaluation -m eval \
  -k "expected_tools or forbidden or invented or answer_text or rag_facts or refusal" \
  --junitxml reports/eval-junit.xml -q -p no:cacheprovider
gates_status=$?
set -e

if [[ "${1:-}" != "--skip-metrics" ]]; then
  uv run python -m evaluation.prompt_metrics run
fi

uv run python -m evaluation.report
exit "$gates_status"
