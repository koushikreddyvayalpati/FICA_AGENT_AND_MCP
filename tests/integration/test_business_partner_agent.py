from types import SimpleNamespace

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import chat_request
from sap_fica_mcp.clients.workflow import execute_workflow
from tests.helpers import asynchronous
from tests.integration.test_multi_account import consumer


def bp_consumer():
    client = consumer()
    for name in ("get_business_partner", "list_business_partners"):
        client.tools[name] = SimpleNamespace(name=name, description="LIVE SAP: BP", inputSchema={})
    client.call.return_value = {
        "status": "PASS",
        "grounded": True,
        "source_tool": "get_business_partner",
        "output": {"records": [{"BusinessPartner": "1000586"}], "truncated": False},
    }
    return client


@pytest.mark.parametrize("history", [False, True])
@pytest.mark.parametrize("graph", [False, True])
@asynchronous
async def test_exact_user_request_never_requires_or_inherits_ca(history, graph):
    messages = (
        [{"role": "user", "content": "Show account details for CA 20000140"}] if history else []
    )
    messages.append({"role": "user", "content": "Get Bp 1000586 info"})
    request = chat_request(messages)
    client = bp_consumer()
    result = await answer_question(
        client, None, request["question"], request["accounts"], set(client.tools), use_graph=graph
    )
    assert result["status"] == "PASS"
    assert result["requested_accounts"] == []
    client.call.assert_awaited_once_with("get_business_partner", {"business_partner": "1000586"})


@pytest.mark.parametrize(
    "question,args",
    [
        ("List top 10 BPs", {"top": 10}),
        (
            "List business partners created between 2026-11-01 and 2026-11-16",
            {"top": 10, "created_from": "2026-11-01", "created_to": "2026-11-16"},
        ),
    ],
)
@asynchronous
async def test_bp_lists_without_ca(question, args):
    client = bp_consumer()
    result = await answer_question(client, None, question, [], set(client.tools))
    assert result["status"] == "PASS"
    client.call.assert_awaited_once_with("list_business_partners", args)


@asynchronous
async def test_missing_tool_explains_availability_not_account():
    client = bp_consumer()
    result = await answer_question(
        client, None, "Get BP 1000586 info", None, {"get_contract_account"}
    )
    assert result["retrieval_status"] == "unsupported_operation"
    client.call.assert_not_awaited()


@asynchronous
async def test_financial_reads_still_require_ca():
    client = bp_consumer()
    result = await answer_question(
        client, None, "Get BP 1000586 open balance", None, set(client.tools)
    )
    assert result["retrieval_status"] == "clarification_required"
    assert "Contract Account" in result["reason"]
    client.call.assert_not_awaited()


@asynchronous
async def test_bp_workflow_cannot_run_account_tool_without_ca():
    client = bp_consumer()

    async def plan(state):
        return {"calls": [{"name": "get_contract_account", "args": {}}]}

    result = await execute_workflow(
        plan,
        client,
        "Get BP 1000586 info",
        [],
        set(client.tools),
        2,
        False,
        expected_bp_calls=[
            {"name": "get_business_partner", "args": {"business_partner": "1000586"}}
        ],
    )
    assert result["status"] == "BLOCKED"
    client.call.assert_not_awaited()


def test_bare_bp_clarification_preserves_financial_request():
    from sap_fica_mcp.clients.business_partner_intent import business_partner_plan

    question = "Previous user messages (context only):\nShow open balance for CA 20000140\nLatest user request:\nBP 1000586"
    assert business_partner_plan(question) is None


@asynchronous
async def test_line_items_date_reply_acknowledges_bp_and_date():
    request = chat_request(
        [
            {"role": "user", "content": "Line items for the BP 1000586"},
            {"role": "user", "content": "2026-11-11"},
        ]
    )
    client = bp_consumer()
    result = await answer_question(
        client, None, request["question"], request["accounts"], set(client.tools)
    )
    assert result["retrieval_status"] == "clarification_required"
    assert "BP 1000586" in result["reason"]
    assert "date 2026-11-11" in result["reason"]
    assert "also require a Contract Account" in result["reason"]
    assert "do not need to repeat" in result["reason"]
    client.call.assert_not_awaited()
