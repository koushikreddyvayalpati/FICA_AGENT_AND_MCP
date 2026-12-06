from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sap_fica_mcp.clients import studio
from tests.helpers import asynchronous


@asynchronous
async def test_studio_requires_network_live_tools_and_redacts_trace(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MCP_APPROVED_TOOLS", "get_contract_account")
    seen = []

    @asynccontextmanager
    async def session_context(mock):
        seen.append(mock)
        yield None, None

    class Consumer:
        description = "SYNTHETIC data"

        def __init__(self, *args):
            self.tools = {"get_contract_account": SimpleNamespace(description=self.description)}
            self.events = []

        async def discover(self):
            return list(self.tools.values())

        def approved(self, name):
            return True

    monkeypatch.setattr(studio, "session_context", session_context)
    monkeypatch.setattr(studio, "Consumer", Consumer)
    answer = AsyncMock(
        return_value={"status": "PASS", "grounded": True, "output": "sensitive-result"}
    )
    monkeypatch.setattr(studio, "answer_question", answer)
    request = {"question": "private-question", "account": "20000140", "provider": "openai"}
    result = await studio.live_request(request)
    assert result["answer"]["classification"] == "live_tools_required"
    answer.assert_not_awaited()
    Consumer.description = "LIVE SAP: account read"
    result = await studio.live_request(request)
    assert result["answer"]["status"] == "PASS"
    assert answer.await_args.args[3] == "20000140"
    assert answer.await_args.kwargs == {"use_graph": True, "max_calls": 6}
    assert seen == [False, False]
    for path in (tmp_path / "artifacts/studio").glob("*.json"):
        assert "private-question" not in path.read_text()
        assert "sensitive-result" not in path.read_text()
        assert path.stat().st_mode & 0o777 == 0o600


@asynchronous
async def test_studio_safe_connection_failure_and_missing_account(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    @asynccontextmanager
    async def broken(mock):
        raise ValueError("SECRET_TOKEN")
        yield

    monkeypatch.setattr(studio, "session_context", broken)
    result = await studio.live_request({"question": "Get account", "account": "20000140"})
    assert result["answer"]["stage"] == "mcp_connection"
    assert "SECRET_TOKEN" not in str(result)
    result = await studio.live_request({"question": "Get account"})
    assert result["answer"]["stage"] == "mcp_connection"


@asynchronous
async def test_compiled_studio_graph_without_sap(monkeypatch):
    pytest.importorskip("langgraph.graph", exc_type=ImportError)
    from sap_fica_mcp.clients import studio_graph

    handler = AsyncMock(return_value={"answer": {"status": "PASS"}, "audit": {}})
    monkeypatch.setattr(studio_graph, "live_request", handler)
    result = await studio_graph.graph.ainvoke(
        {"question": "Get account", "account": "20000140", "provider": "anthropic"}
    )
    assert result["answer"]["status"] == "PASS"
    assert handler.await_args.args[0]["provider"] == "anthropic"


@pytest.mark.parametrize(
    "payload,field",
    [
        ({"question": "balance?", "account": 20000140}, "account"),
        ({"question": "", "account": "20000140"}, "question"),
        ({"question": "balance?", "account": "20000140", "provider": "SECRET"}, "provider"),
    ],
)
@asynchronous
async def test_studio_validation_identifies_field_without_leaking_input(
    monkeypatch, tmp_path, payload, field
):
    monkeypatch.chdir(tmp_path)
    connect = AsyncMock(side_effect=AssertionError("Must not contact MCP"))
    monkeypatch.setattr(studio, "session_context", connect)
    result = await studio.live_request(payload)
    assert result["answer"]["classification"] == "invalid_studio_input"
    assert field in result["answer"]["invalid_fields"]
    assert field in result["response"]
    assert "SECRET" not in str(result)
    assert "token expiry" not in result["response"]
    connect.assert_not_called()
