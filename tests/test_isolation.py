import os
import socket
from pathlib import Path

import pytest
import pytest_socket

from app.config import Settings


def test_env_vars_are_stripped() -> None:
    """Developer keys exported in the shell do not reach unit tests."""
    assert "OPENAI_API_KEY" not in os.environ


def test_socket_network_calls_are_blocked() -> None:
    """Any attempt to open a TCP/IP socket raises SocketBlockedError."""
    with pytest.raises(pytest_socket.SocketBlockedError):
        socket.socket(socket.AF_INET)  # raises before a socket exists: nothing to close


@pytest.mark.enable_socket
def test_socket_network_calls_are_unblocked_for_tests_marked_with_enable_socket() -> None:
    """Socket network calls are unblocked for tests marked with enable_socket"""
    with socket.socket(socket.AF_INET):  # closes the socket again
        pass


def test_allow_unix_socket() -> None:
    """UNIX socket call is enabled. asyncio's event loop needs a local socketpair"""
    with socket.socket(socket.AF_UNIX):
        pass


def test_dotenv_is_read(tmp_path: Path) -> None:
    env = tmp_path / ".env"
    env.write_text("APP_CHAT_MODEL=from-file\n")
    assert Settings(_env_file=env).chat_model == "from-file"
