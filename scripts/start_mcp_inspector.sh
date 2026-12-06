#!/usr/bin/env bash

## Start the MCP Inspector only (connect to a server from its UI, e.g. http://127.0.0.1:8765/mcp)

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR/.."

npx @modelcontextprotocol/inspector