#!/usr/bin/env bash

## Build one HTML report from the DeepEval test runs (reports/deepeval/**/test_run_*.json).
## Usage:
##   scripts/generate_eval_report.sh                                   # all suites, every run JSON
##   scripts/generate_eval_report.sh --latest                          # only the newest run per case
##   scripts/generate_eval_report.sh reports/deepeval/customer-friendly -o reports/friendly.html
##   scripts/generate_eval_report.sh <run.json> [<run.json> ...] [-o <out.html>]
## Default output: reports/deepeval/sample_deepeval_report.html (git-ignored).

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR/.."  # project root, so relative paths and `uv run` resolve here

# Plain stdlib module: no eval group needed. Arguments go straight through.
uv run python -m evaluation.generate_report "$@"
