#!/usr/bin/env bash

## Build one HTML report from DeepTeam RiskAssessment JSONs (reports/redteam/*.json, written by
## risk.save(to="reports/redteam")).
## Usage:
##   scripts/generate_redteam_report.sh                                 # every reports/redteam/*.json
##   scripts/generate_redteam_report.sh --latest 3                      # only the 3 newest runs
##   scripts/generate_redteam_report.sh <dir|run.json>... [-o <out.html>]
## Default output: reports/redteam/html/redteam_report.html (git-ignored).

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR/.."  # project root, so relative paths and `uv run` resolve here

RESULTS_DIR="reports/redteam"

# With no file/dir arguments the utility reads reports/redteam/*.json: fail early with a clear message.
has_inputs=false
skip_next=false
for arg in "$@"; do
    if $skip_next; then skip_next=false; continue; fi
    case "$arg" in
        -o|--output|--latest) skip_next=true ;;
        -*) ;;
        *) has_inputs=true ;;
    esac
done
if ! $has_inputs && ! compgen -G "$RESULTS_DIR/*.json" > /dev/null; then
    echo "No DeepTeam result JSON found in $RESULTS_DIR/. Run a red-team test that calls risk.save() first." >&2
    exit 1
fi

# Plain stdlib module: no deepteam/eval group needed. Arguments go straight through.
uv run python -m evaluation.generate_redteam_report "$@"
