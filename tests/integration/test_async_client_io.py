"""Detect blocking local I/O on the request loop, without a live SAP connection."""

import asyncio
import ssl
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from sap_fica_mcp.clients import connection, studio
from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.runner import APPROVED, Consumer
from tests.helpers import asynchronous


def require_worker():
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    raise AssertionError("Blocking operation executed on the event loop")


@asynchronous
async def test_audit_io_uses_worker_even_after_connection_failure(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    original = studio.private_json
    calls = []

    def guarded(*args):
        require_worker()
        calls.append(True)
        return original(*args)

    @asynccontextmanager
    async def unavailable(**kwargs):
        raise ValueError("connection failed")
        yield

    monkeypatch.setattr(studio, "private_json", guarded)
    monkeypatch.setattr(studio, "session_context", unavailable)
    result = await studio.live_request({"question": "Get account", "account": "20000140"})
    assert calls == [True]
    assert result["answer"]["stage"] == "mcp_connection"


@asynchronous
async def test_token_read_uses_worker(monkeypatch, tmp_path):
    token_file = tmp_path / "token"
    # Set up outside guarded read; only a synthetic token is used.
    token_file.write_text("synthetic-token\n")
    original = Path.read_text

    def guarded(path, *args, **kwargs):
        require_worker()
        return original(path, *args, **kwargs)

    @asynccontextmanager
    async def connected(url, token, timeout):
        assert token == "synthetic-token"
        yield "session", "initialized"

    monkeypatch.delenv("MCP_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("MCP_TOKEN_FILE", str(token_file))
    monkeypatch.setattr(Path, "read_text", guarded)
    monkeypatch.setattr(connection, "connected", connected)
    async with connection.session_context() as value:
        assert value == ("session", "initialized")


@asynchronous
async def test_tls_and_planner_initialization_use_worker(monkeypatch):
    original = ssl.create_default_context
    calls = []

    def guarded(*args, **kwargs):
        require_worker()
        calls.append("tls")
        context = original(*args, **kwargs)
        assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
        return context

    class Planner:
        def bind_tools(self, schemas):
            require_worker()
            calls.append("planner")
            return self

        async def ainvoke(self, messages):
            return SimpleNamespace(tool_calls=[])

    monkeypatch.setattr(ssl, "create_default_context", guarded)
    async with connection.session_context(mock=True) as (session, init):
        result = await answer_question(
            Consumer(session, init, "mock"), Planner(), "Get account", "20000140", APPROVED
        )
        assert result["status"] == "NOT TESTED"
    assert "tls" in calls and "planner" in calls
