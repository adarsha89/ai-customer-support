#!/usr/bin/env bash

## Start the MCP Inspector, which launches the MCP server over stdio

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR/.."  # project root, so `uv run` finds pyproject.toml and .env

npx @modelcontextprotocol/inspector uv run -m app.mcp.server ## with mcp server run in stdio along with inspector
