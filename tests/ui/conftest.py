import json
from collections.abc import Iterator
from pathlib import Path

import pytest
import respx
import streamlit as st

API = "http://api.test"
CUST_A = "CUST-aaaaaaaa-0000-4000-8000-000000000001"
CUST_B = "CUST-bbbbbbbb-0000-4000-8000-000000000002"
TOKENS = {CUST_A: "token-a", CUST_B: "token-b"}  # fake tokens, test only

REPLY = {
    "session_id": "x",
    "answer": "You have **30 days** to return an item [return_policy.md].",
    "sources": [{"source": "return_policy.md", "section": "Return window"}],
    "tools_used": [{"name": "search_policies", "is_error": False}],
    "prompt_version": "support_system@v1#abc/def",
}


@pytest.fixture(autouse=True)
def ui_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    # pydantic-settings *merges* dict values from env vars and .env, so overriding the
    # variable is not enough: run in an empty dir so the developer's .env isn't read.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("UI_API_URL", API)
    monkeypatch.setenv("APP_API_TOKENS", json.dumps(TOKENS))
    st.cache_resource.clear()  # http_client() is cached per server, i.e. across tests
    yield
    st.cache_resource.clear()


@pytest.fixture
def api() -> Iterator[respx.MockRouter]:
    # assert_all_mocked: any unmocked request fails instead of reaching the network.
    with respx.mock(base_url=API, assert_all_called=False) as router:
        yield router
