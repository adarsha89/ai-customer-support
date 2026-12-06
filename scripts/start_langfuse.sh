#!/usr/bin/env bash

## Self-hosted Langfuse for step 10 (the alternative to Langfuse Cloud).
## Usage:
##   scripts/start_langfuse.sh          # start (Colima if needed) + wait until healthy
##   scripts/start_langfuse.sh stop     # docker compose down (data volumes are kept)
## Then: http://localhost:3000 -> sign up -> project "ai-customer-support" -> API keys,
## and fill the self-hosted block in .env.local (it overrides the Cloud keys in .env).
## Docs: https://langfuse.com/self-hosting/deployment/docker-compose
## Resources: 7 containers; Langfuse asks for >= 4 cores / 16 GiB. With Ollama models
## loaded, give Colima ~8 GiB and expect it to be slow, or unload the judge model first.
## The compose file's default secrets are for localhost only: never expose this port.

set -euo pipefail

LANGFUSE_DIR="${LANGFUSE_DIR:-$HOME/langfuse}"
URL="http://localhost:3000"

if [[ "${1:-}" == "stop" ]]; then
  cd -- "$LANGFUSE_DIR" && docker compose down
  exit 0
fi

if ! docker info >/dev/null 2>&1; then
  if command -v colima >/dev/null 2>&1; then
    colima start --cpu 4 --memory 8
  else
    echo "Docker daemon not running and colima not installed" >&2
    exit 1
  fi
fi

if [[ ! -d "$LANGFUSE_DIR/.git" ]]; then
  git clone --depth 1 https://github.com/langfuse/langfuse.git "$LANGFUSE_DIR"
fi

cd -- "$LANGFUSE_DIR"
docker compose up -d

echo "Waiting for $URL (first start pulls images: a few minutes)..."
for _ in $(seq 1 90); do
  if curl -sf "$URL/api/public/health" >/dev/null; then
    echo "Langfuse is up: $URL"
    exit 0
  fi
  sleep 5
done
echo "Langfuse did not become healthy; check: docker compose -f $LANGFUSE_DIR/docker-compose.yml logs" >&2
exit 1
