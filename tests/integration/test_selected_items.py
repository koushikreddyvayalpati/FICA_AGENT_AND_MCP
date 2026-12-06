"""Real MCP and HTTP adapter contract with a simulated SAP selection response."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.connection import connected
from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.clients.live import LocalEntitlements
from sap_fica_mcp.clients.presentation import present_answer
from sap_fica_mcp.clients.response_view import fallback_columns
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.odata import ODataV4
from tests.helpers import asynchronous
from tests.integration.test_live_balance import GRANT, XML, local, rows
from tests.integration.test_multi_account import Planner, consumer

QUESTION = "can you fetch CA line items with only due date and due amount fields only for ca 20000140 as of 2026-11-11"


@pytest.mark.parametrize(
    "case", ["normal", "scope", "duplicate", "missing_due", "boolean_due", "reject_select"]
)
@asynchronous
async def test_selected_tool_pushes_select_to_sap_and_preserves_validation(case):
    requests = []

    def respond(request):
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        requests.append(request)
        if case == "reject_select":
            return httpx.Response(400, json={"error": {"code": "SELECT_NOT_SUPPORTED"}})
        assert "$select" in request.url.params
        selected = request.url.params["$select"].split(",")
        assert "CANetDueDate" in selected and "DueAmountInTransCrcy" in selected
        assert "OpenAmountInTransCrcy" not in selected
        assert {"ContractAccount", "BusinessPartner", "CompanyCode", "CADocumentNumber"} <= set(
            selected
        )
        payload = rows()
        payload["value"] = [
            {k: v for k, v in row.items() if k in selected} for row in payload["value"]
        ]
        if case == "scope":
            payload["value"][0]["CompanyCode"] = "2000"
        elif case == "duplicate":
            payload["value"] *= 2
        elif case == "missing_due":
            del payload["value"][0]["DueAmountInTransCrcy"]
        elif case == "boolean_due":
            payload["value"][0]["DueAmountInTransCrcy"] = True
        return httpx.Response(200, json=payload)

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        async with demo_app(adapter, local(), LocalEntitlements(GRANT)) as (app, token):  # noqa: SIM117
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    args = {
                        "contract_account": "20000140",
                        "key_date": "2026-11-11",
                        "include_statistical": True,
                        "fields": ["due_date", "due_amount"],
                    }
                    tools = (await session.list_tools()).tools
                    tool = next(t for t in tools if t.name == "get_fica_open_items")
                    assert "fields" in tool.inputSchema["properties"]
                    result = await session.call_tool(tool.name, args)
                    assert result.isError is (case != "normal")
                    if case == "normal":
                        output = result.structuredContent
                        assert len(output["items"]) == 2
                        assert set(output["items"][0]) == {"due_date", "due_amount", "currency"}
                        assert output["items"][0]["due_amount"] == "2"
                        # An actual discovered-tool consumer validates the projected output schema.
                        from sap_fica_mcp.clients.runner import Consumer

                        c = Consumer(session, SimpleNamespace(), "live-server")
                        c.tools = {tool.name: tool}
                        planner = SimpleNamespace(
                            bind_tools=AsyncMock(
                                side_effect=AssertionError("exact intent needs no model")
                            )
                        )
                        answer = await answer_question(
                            c, planner, QUESTION, "20000140", {tool.name}, use_graph=True
                        )
                        assert answer["status"] == "PASS"
                        assert answer["sources"][0]["selection"]["fields"] == [
                            "due_date",
                            "due_amount",
                        ]
                        table = present_answer(answer, answer["answer"])["sections"][0]["tables"][0]
                        assert table["columns"] == ["due_date", "due_amount", "currency"]
                    before = len(requests)
                    assert (
                        await session.call_tool(tool.name, {**args, "fields": ["$expand=*"]})
                    ).isError
                    assert (
                        await session.call_tool(tool.name, {**args, "contract_account": "999"})
                    ).isError
                    assert len(requests) == before
    finally:
        await sap.close()


@asynchronous
async def test_default_tool_keeps_full_response_and_no_select():
    def respond(request):
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        assert "$select" not in request.url.params
        return httpx.Response(200, json=rows())

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        async with demo_app(adapter, local(), LocalEntitlements(GRANT)) as (app, token):  # noqa: SIM117
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    result = await session.call_tool(
                        "get_fica_open_items",
                        {"contract_account": "20000140", "key_date": "2026-11-11"},
                    )
                    assert not result.isError
                    assert {"document", "due_amount", "open_amount", "due_date"} <= set(
                        result.structuredContent["items"][0]
                    )
    finally:
        await sap.close()


@asynchronous
async def test_empty_plan_gets_one_repair_not_immediate_repeated_clarification():
    client = consumer()
    planner = Planner(
        [[], [{"name": "get_contract_account", "args": {"contract_account": "20000140"}}]]
    )
    result = await answer_question(
        client,
        planner,
        "Show account details for CA 20000140",
        "20000140",
        set(client.tools),
        use_graph=True,
    )
    assert result["status"] == "PASS" and planner.count == 2


def test_exact_field_clause_and_nontrivial_queries_do_not_bypass_planner():
    from sap_fica_mcp.clients.item_intent import exact_item_calls

    tools = {"get_fica_open_items": SimpleNamespace(inputSchema={"properties": {"fields": {}}})}
    assert fallback_columns(QUESTION) == ["due_date", "due_amount"]
    assert exact_item_calls(QUESTION, ["20000140"], tools)[0]["args"]["fields"] == [
        "due_date",
        "due_amount",
    ]
    assert exact_item_calls(QUESTION + " where due amount > 100", ["20000140"], tools) is None
    assert exact_item_calls(QUESTION, ["999"], tools) is None
    assert exact_item_calls(QUESTION, ["20000140"], {}) is None


@asynchronous
async def test_omitted_fields_are_attached_to_actual_read_and_no_format_tool_is_offered():
    from sap_fica_mcp.clients.response_view import VIEW_TOOL

    client = consumer()
    client.tools["get_fica_open_items"] = SimpleNamespace(
        name="get_fica_open_items",
        description="LIVE SAP: items",
        inputSchema={"properties": {"fields": {}}},
    )
    client.approved = lambda name: name in client.tools
    planner = Planner(
        [
            [
                {
                    "name": "get_fica_open_items",
                    "args": {"contract_account": "20000140", "key_date": "2026-11-11"},
                }
            ]
        ]
    )
    original_bind = planner.bind_tools
    seen = []

    def bind(schemas):
        seen.extend(schemas)
        return original_bind(schemas)

    planner.bind_tools = bind
    result = await answer_question(
        client,
        planner,
        "Please investigate open items, showing only due date and due amount fields for CA 20000140 as of 2026-11-11",
        "20000140",
        set(client.tools),
        use_graph=True,
    )
    assert result["status"] == "PASS"
    assert client.call.await_args.args[1]["fields"] == ["due_date", "due_amount"]
    assert all(s["function"]["name"] != VIEW_TOOL for s in seen)


def test_repeated_scope_clarification_retains_original_item_request():
    from sap_fica_mcp.clients.chat import chat_request
    from sap_fica_mcp.clients.item_intent import exact_item_calls

    request = chat_request(
        [
            {"role": "user", "content": QUESTION},
            {"role": "user", "content": "for ca 20000140 as of 2026-11-11"},
        ]
    )
    tools = {"get_fica_open_items": SimpleNamespace(inputSchema={"properties": {"fields": {}}})}
    calls = exact_item_calls(request["question"], request["accounts"], tools)
    assert calls and calls[0]["args"]["fields"] == ["due_date", "due_amount"]
