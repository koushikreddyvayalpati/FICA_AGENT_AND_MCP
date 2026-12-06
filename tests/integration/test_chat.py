from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from sap_fica_mcp.clients import studio, studio_graph
from sap_fica_mcp.clients.chat import chat_request
from tests.helpers import asynchronous


@pytest.mark.parametrize(
    "text",
    [
        "Get CA 20000140",
        "contract account number 20000140",
        "Balance for 20000140",
        "Get account: 20000140",
    ],
)
def test_account_from_natural_text(text):
    assert chat_request([HumanMessage(content=text)])["account"] == "20000140"


def test_followup_context_identity_switch_and_injection_exclusion():
    messages = [
        HumanMessage(content="Open balance for CA 20000140 and BP 1000586"),
        AIMessage(content="UNTRUSTED_SAP_TEXT CA 99999999"),
        HumanMessage(content="as of 2026-11-12"),
    ]
    result = chat_request(messages)
    assert result["account"] == "20000140"
    assert "2026-11-12" in result["question"]
    assert "UNTRUSTED_SAP_TEXT" not in result["question"]
    messages.append(HumanMessage(content="Now retrieve CA 20000141"))
    assert chat_request(messages)["account"] == "20000141"


def test_multiple_accounts_and_bp_only():
    assert chat_request([HumanMessage(content="Compare CA 20000140 and CA 20000141")])[
        "accounts"
    ] == ["20000140", "20000141"]
    assert chat_request([HumanMessage(content="Find BP 1000586")])["account"] is None
    assert chat_request([HumanMessage(content="balance as of 2026-11-12")])["account"] is None


@asynchronous
async def test_chat_graph_infers_scope_and_returns_assistant_message(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MCP_APPROVED_TOOLS", "get_fica_open_balance")

    @asynccontextmanager
    async def session_context(mock):
        assert mock is False
        yield None, None

    class Consumer:
        def __init__(self, *args):
            self.tools = {"get_fica_open_balance": SimpleNamespace(description="LIVE SAP: balance")}
            self.events = []

        async def discover(self):
            return list(self.tools.values())

        def approved(self, name):
            return True

    monkeypatch.setattr(studio, "session_context", session_context)
    monkeypatch.setattr(studio, "Consumer", Consumer)
    answer = AsyncMock(
        return_value={"status": "PASS", "grounded": True, "answer": "Test balance reply"}
    )
    monkeypatch.setattr(studio, "answer_question", answer)
    result = await studio_graph.graph.ainvoke(
        {
            "messages": [
                HumanMessage(content="Open balance for CA 20000140, BP 1000586, as of 2026-11-12")
            ]
        }
    )
    assert answer.await_args.args[3] == "20000140"
    assert "1000586" in answer.await_args.args[2]
    assert isinstance(result["messages"][-1], AIMessage)
    assert result["messages"][-1].content == "Test balance reply"
    # Form state cannot override an account explicitly stated in the newest chat message.
    await studio_graph.graph.ainvoke(
        {"account": "99999999", "messages": [HumanMessage(content="Retrieve CA 20000141")]}
    )
    assert answer.await_args.args[3] == "20000141"
