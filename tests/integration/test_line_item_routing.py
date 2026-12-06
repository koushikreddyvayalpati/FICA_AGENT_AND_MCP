from types import SimpleNamespace

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import chat_request
from sap_fica_mcp.clients.item_intent import exact_item_calls
from sap_fica_mcp.clients.workflow import execute_workflow
from tests.helpers import asynchronous
from tests.integration.test_multi_account import consumer


@pytest.mark.parametrize(
    "messages",
    [
        ["Show open line items for CA 20000140, BP 1000586, as of 2026-11-11."],
        ["Line items for the BP 1000586", "2026-11-11", "CA 20000140"],
    ],
)
@pytest.mark.parametrize("graph", [False, True])
@asynchronous
async def test_explicit_line_item_selection_needs_no_model(messages, graph):
    request = chat_request([{"role": "user", "content": m} for m in messages])
    client = consumer()
    client.tools["get_fica_open_items"] = SimpleNamespace(
        name="get_fica_open_items", description="LIVE SAP: items", inputSchema={}
    )
    client.call.return_value = {
        "source_tool": "get_fica_open_items",
        "status": "PASS",
        "grounded": True,
        "output": {"items": []},
    }
    result = await answer_question(
        client, None, request["question"], request["accounts"], set(client.tools), use_graph=graph
    )
    assert result["status"] == "PASS"
    client.call.assert_awaited_once_with(
        "get_fica_open_items",
        {"contract_account": "20000140", "business_partner": "1000586", "key_date": "2026-11-11"},
    )


@pytest.mark.parametrize(
    "call,classification",
    [
        ({"name": "missing", "args": {}}, "tool_not_discovered"),
        (
            {"name": "get_fica_open_balance", "args": {"contract_account": "20000140"}},
            "tool_not_approved",
        ),
        ({"name": "get_contract_account", "args": {}}, "account_scope_mismatch"),
        (
            {"name": "get_contract_account", "args": {"contract_account": "999"}},
            "account_scope_mismatch",
        ),
        ({"name": "get_contract_account", "args": []}, "invalid_tool_arguments"),
    ],
)
@asynchronous
async def test_plan_errors_are_specific_and_do_not_read(call, classification):
    client = consumer()

    async def plan(state):
        return {"calls": [call]}

    result = await execute_workflow(
        plan, client, "Account details", ["20000140"], {"get_contract_account"}, 2, False
    )
    assert result["classification"] == classification
    assert result["status"] == "BLOCKED"
    client.call.assert_not_awaited()


def test_filtered_item_request_is_not_silently_simplified():
    tools = {"get_fica_open_items": SimpleNamespace(inputSchema={})}
    assert (
        exact_item_calls(
            "Show only overdue line items for CA 20000140 BP 1000586 as of 2026-11-11",
            ["20000140"],
            tools,
        )
        is None
    )
