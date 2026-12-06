"""12c fixtures: real API (scripted agent) + real Streamlit UI as subprocesses.

Free ports, health-check polling (no fixed sleeps), logs captured to files, processes
always stopped. The developer's .env is never read by the UI (cwd = tmp dir) and the API
gets explicit fake tokens.
"""

import json
import os
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
CUSTOMER = "CUST-3f2b8c1e-5d4a-4b7e-9c21-8a6f0e1d2b3b"
TOKENS = {CUSTOMER: "e2e-token-not-a-secret"}
E2E_DIR = Path(__file__).parent


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if E2E_DIR in item.path.parents:
            item.add_marker(pytest.mark.e2e)
            item.add_marker(pytest.mark.enable_socket)  # real HTTP to the subprocesses


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port: int = s.getsockname()[1]
        return port


def wait_healthy(url: str, proc: subprocess.Popen[bytes], log: Path, timeout_s: float = 60) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"{url} exited early:\n{log.read_text()[-2000:]}")
        try:
            if httpx.get(url, timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.2)  # polling interval, not a fixed wait for the app
    raise TimeoutError(f"{url} not healthy after {timeout_s}s:\n{log.read_text()[-2000:]}")


def start(cmd: list[str], *, env: dict[str, str], cwd: Path, log: Path) -> subprocess.Popen[bytes]:
    with log.open("wb") as out:
        return subprocess.Popen(cmd, cwd=cwd, env=env, stdout=out, stderr=subprocess.STDOUT)  # noqa: S603


def stop(proc: subprocess.Popen[bytes]) -> None:
    proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()


@pytest.fixture(scope="session")
def api_url(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = free_port()
    logs = tmp_path_factory.mktemp("api")
    env = {
        **os.environ,
        "APP_API_TOKENS": json.dumps(TOKENS),
        "APP_TRACING_ENABLED": "false",
        "APP_PROMPT_SOURCE": "local",
    }
    cmd = [sys.executable, "-m", "uvicorn", "tests.e2e.fake_api:app", "--port", str(port)]
    proc = start(cmd, env=env, cwd=ROOT, log=logs / "api.log")
    url = f"http://127.0.0.1:{port}"
    try:
        wait_healthy(f"{url}/v1/health", proc, logs / "api.log")
        yield url
    finally:
        stop(proc)


@pytest.fixture(scope="session")
def ui_url(api_url: str, tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    port = free_port()
    workdir = tmp_path_factory.mktemp("ui")  # no .env here: only the env below is used
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),  # `import ui...` from the script
        "UI_API_URL": api_url,
        "UI_TIMEOUT_S": "10",
        "APP_API_TOKENS": json.dumps(TOKENS),
    }
    cmd = [
        sys.executable, "-m", "streamlit", "run", str(ROOT / "ui" / "streamlit_app.py"),
        "--server.port", str(port), "--server.headless", "true",
        "--browser.gatherUsageStats", "false",
    ]  # fmt: skip
    proc = start(cmd, env=env, cwd=workdir, log=workdir / "ui.log")
    url = f"http://127.0.0.1:{port}"
    try:
        wait_healthy(f"{url}/_stcore/health", proc, workdir / "ui.log")
        yield url
    finally:
        stop(proc)
