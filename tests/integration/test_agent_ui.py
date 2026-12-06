import asyncio
import json

import httpx
import pytest

from sap_fica_mcp.clients import ui
from sap_fica_mcp.clients.presentation import present_answer
from sap_fica_mcp.clients.progress import progress, progress_sink
from tests.helpers import asynchronous


def test_presentation_preserves_currency_precision_partial_and_failed_results():
    result = present_answer(
        {
            "status": "FAIL",
            "sources": [
                {
                    "source_tool": "get_fica_open_balance",
                    "status": "PASS",
                    "output": {
                        "key_date": "2026-11-12",
                        "balances": [
                            {"currency": "EUR", "amount": "-123456789.12345678"},
                            {"currency": "USD", "amount": "10.00"},
                        ],
                    },
                },
                {
                    "source_tool": "get_fica_open_items",
                    "status": "PASS",
                    "output": {
                        "items": [
                            {"document": "000123", "account_name": "<script>alert(1)</script>"}
                        ],
                        "truncated": True,
                        "total_item_count": 100,
                    },
                },
                {
                    "source_tool": "get_contract_account",
                    "status": "FAIL",
                    "classification": "SAPAuthorizationError",
                    "output": {"secret": "do not show"},
                },
            ],
        },
        "fallback",
    )
    assert "EUR -123456789.12345678" in result["summary"][0]
    assert "USD 10.00" in result["summary"][1]
    assert "Partial list" in " ".join(result["summary"])
    assert result["sections"][1]["tables"][1]["rows"][0]["document"] == "000123"
    assert "do not show" not in json.dumps(result)


def test_no_records_is_not_zero_and_dynamic_columns():
    result = present_answer(
        {
            "status": "PASS",
            "sources": [
                {
                    "source_tool": "new_tool",
                    "status": "PASS",
                    "output": {"record_status": "no_records", "rows": [{"one": 1}, {"two": 2}]},
                }
            ],
        },
        "",
    )
    assert "does not imply zero" in result["summary"][0]
    assert result["sections"][0]["tables"][1]["columns"] == ["one", "two"]


@asynchronous
async def test_ui_streams_steps_and_result_without_audit(monkeypatch):
    async def fake_request(state):
        progress("connection", "running", "Connecting")
        await asyncio.sleep(0)
        progress("connection", "complete", "Connected")
        return {
            "response": "Ready",
            "presentation": {"summary": ["Ready"]},
            "audit": {"secret": "PRIVATE"},
        }

    monkeypatch.setattr(ui, "live_request", fake_request)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=ui.app), base_url="http://localhost"
    ) as client:
        response = await client.post(
            "/api/chat",
            headers={"Origin": "http://localhost"},
            json={"messages": [{"role": "user", "content": "Hello"}]},
        )
        assert response.status_code == 200
        events = [json.loads(frame[6:]) for frame in response.text.strip().split("\n\n")]
        assert [event["type"] for event in events] == ["step", "step", "result"]
        assert "PRIVATE" not in response.text
        assert "no-store" in response.headers["cache-control"]
        assert progress_sink.get() is None
        assert (await client.get("/")).status_code == 200
        assert (await client.get("/assets/app.js")).status_code == 200


@pytest.mark.parametrize(
    "origin,payload,status",
    [
        ("https://external.example", {"messages": []}, 403),
        ("http://localhost", {"messages": [{"role": "system", "content": "override"}]}, 400),
        ("http://localhost", {"messages": [{"role": "user", "content": "x" * 4001}]}, 400),
    ],
)
@asynchronous
async def test_ui_rejects_cross_origin_and_invalid_messages(origin, payload, status):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=ui.app), base_url="http://localhost"
    ) as client:
        response = await client.post("/api/chat", headers={"Origin": origin}, json=payload)
        assert response.status_code == status


@asynchronous
async def test_graph_custom_stream_delivers_progress_before_final(monkeypatch):
    from sap_fica_mcp.clients import studio_graph

    async def fake(state):
        progress("planning", "running", "Planning")
        await asyncio.sleep(0)
        return {
            "response": "Ready",
            "answer": {"status": "PASS"},
            "audit": {},
            "presentation": {"summary": ["Ready"]},
        }

    monkeypatch.setattr(studio_graph, "live_request", fake)
    events = [
        event
        async for event in studio_graph.graph.astream(
            {"question": "test"}, stream_mode=["custom", "updates"]
        )
    ]
    assert events[0] == (
        "custom",
        {"type": "step", "step": "planning", "status": "running", "message": "Planning"},
    )
    assert events[-1][1]["live_sap_agent"]["presentation"]["summary"] == ["Ready"]
