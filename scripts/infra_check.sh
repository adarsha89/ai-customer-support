#!/usr/bin/env bash

## Steps 13-18 quality gates for infra/ (no cloud, no LocalStack needed):
##   fmt -> validate (every root) -> tflint -> terraform test (mock provider) -> trivy config
## Usage: scripts/infra_check.sh

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR/../infra"

terraform fmt -check -recursive .

for root in envs/local envs/aws bootstrap modules/storage modules/config modules/messaging \
  modules/network modules/registry modules/compute modules/dns modules/edge modules/observability; do
  echo "--- $root"
  terraform -chdir="$root" init -backend=false -input=false -lockfile=readonly >/dev/null
  terraform -chdir="$root" validate
done

tflint --init --config "$PWD/.tflint.hcl" >/dev/null
tflint --recursive --config "$PWD/.tflint.hcl"

# envs/aws: wiring test with a mock provider (no account, no backend, no cost).
for module in bootstrap modules/storage modules/config modules/messaging modules/network \
  modules/registry modules/compute modules/dns modules/edge modules/observability envs/aws; do
  terraform -chdir="$module" test
done

if command -v trivy >/dev/null 2>&1; then
  trivy config --quiet --severity HIGH,CRITICAL --ignorefile .trivyignore.yaml --exit-code 1 .
else
  echo "trivy not installed: skipped 'trivy config'" >&2
fi
echo "infra checks passed"
