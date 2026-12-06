from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import pytest
from mcp import ClientSession
from mcp.shared.memory import create_connected_server_and_client_session

from app.domain.repository import JsonSupportRepository
from app.domain.service import SupportService
from app.mcp.server import build_server
from tests.data import DOMAIN_DATA_DIR


@pytest.fixture
def service() -> SupportService:
    return SupportService(JsonSupportRepository(DOMAIN_DATA_DIR))


Connect = Callable[[], AbstractAsyncContextManager[ClientSession]]


@pytest.fixture
def connect(service: SupportService) -> Connect:
    """Open the session INSIDE the test: `async with connect() as session:`.

    Not an async yield-fixture: pytest-asyncio runs fixture setup and teardown in
    different tasks, and the MCP session's anyio cancel scope must exit in the task
    that entered it ("Attempted to exit cancel scope in a different task").
    Real MCP protocol, in memory: no subprocess, no network.
    """
    return lambda: create_connected_server_and_client_session(build_server(service))
