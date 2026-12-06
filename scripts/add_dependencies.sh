#!/usr/bin/env bash

## Code to install packages under dependencies and correct dependency-groups

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd -- "$SCRIPT_DIR"

uv add "fastapi[standard]" pydantic pydantic-settings httpx \
       langchain langchain-ollama langchain-openai langchain-chroma \
       langchain-text-splitters langchain-mcp-adapters mcp chromadb \
       streamlit langfuse

uv add --dev pytest pytest-asyncio pytest-mock respx pytest-socket time-machine ruff mypy

uv add --group eval deepeval
