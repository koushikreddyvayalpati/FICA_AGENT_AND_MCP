import asyncio
from unittest.mock import AsyncMock

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import chat_request
from sap_fica_mcp.clients.studio_graph import build_graph
from sap_fica_mcp.clients.ui_sessions import SessionInputError, UISessions
from tests.helpers import asynchronous
from tests.integration.test_multi_account import ACCOUNTS, TOOL, Planner, call, consumer


def reply(reason="What key date?", complete=False):
    return {
        "response": "Done" if complete else reason,
        "answer": {
            "status": "PASS" if complete else "NOT TESTED",
            "grounded": complete,
            "retrieval_status": "retrieved" if complete else "clarification_required",
            "reason": reason,
        },
        "audit": {},
        "presentation": {
            "status": "PASS" if complete else "NOT TESTED",
            "summary": [reason],
            "sections": [],
            "analysis": [],
        },
    }


@asynchronous
async def test_graph_interrupt_resume_keeps_context_and_does_not_execute_while_paused():
    handler = AsyncMock(side_effect=[reply(), reply(complete=True)])
    saver = InMemorySaver()
    graph = build_graph(handler, saver)
    config = {"configurable": {"thread_id": "roundtrip"}}
    first = await graph.ainvoke(
        {
            "interactive": True,
            "messages": [
                {"role": "user", "content": "Compare balances for CA 20000140 and 20000141"}
            ],
        },
        config,
    )
    assert first["__interrupt__"][0].value["question"] == "What key date?"
    assert handler.await_count == 1
    state = await graph.aget_state(config)
    assert state.next == ("await_input",)
    second = await graph.ainvoke(Command(resume="as of 2026-11-13"), config)
    assert second["answer"]["status"] == "PASS" and handler.await_count == 2
    resumed = chat_request(handler.await_args.args[0]["messages"])
    assert resumed["accounts"] == ACCOUNTS and "2026-11-13" in resumed["question"]
    assert (await graph.aget_state(config)).next == ()


@asynchronous
async def test_legacy_clarification_ends_and_form_resume_preserves_account():
    handler = AsyncMock(return_value=reply())
    result = await build_graph(handler).ainvoke({"question": "Balance", "account": ACCOUNTS[0]})
    assert "__interrupt__" not in result
    graph = build_graph(handler, InMemorySaver())
    config = {"configurable": {"thread_id": "form"}}
    await graph.ainvoke(
        {"interactive": True, "question": "Balance", "account": ACCOUNTS[0]}, config
    )
    await graph.ainvoke(Command(resume="2026-11-13"), config)
    assert chat_request(handler.await_args.args[0]["messages"])["account"] == ACCOUNTS[0]


@asynchronous
async def test_session_lifecycle_invalid_token_expiry_and_capacity():
    sessions = UISessions(limit=1)
    handler = AsyncMock(side_effect=[reply(), reply(complete=True)])
    messages = [{"role": "user", "content": "Open balance for CA 20000140"}]
    first = await sessions.run(handler, messages)
    token = first["resume_token"]
    assert first["type"] == "interrupt" and token in sessions.pending
    with pytest.raises(SessionInputError, match="Too many"):
        await sessions.run(handler, messages)
    with pytest.raises(SessionInputError, match="expired"):
        await sessions.run(handler, messages, "not-a-real-token", "2026-11-13")
    final = await sessions.run(handler, messages, token, "2026-11-13")
    assert final["type"] == "result" and not sessions.pending
    assert await sessions.saver.aget_tuple({"configurable": {"thread_id": token}}) is None
    expiring = UISessions(ttl=0)
    pending = await expiring.run(AsyncMock(return_value=reply()), messages)
    await expiring.expire()
    assert pending["resume_token"] not in expiring.pending


@asynchronous
async def test_clarification_loop_is_bounded_and_invalid_resume_cannot_change_state():
    handler = AsyncMock(return_value=reply())
    graph = build_graph(handler, InMemorySaver())
    config = {"configurable": {"thread_id": "bounded"}}
    result = await graph.ainvoke({"interactive": True, "question": "Balance"}, config)
    for _ in range(3):
        assert result.get("__interrupt__")
        result = await graph.ainvoke(Command(resume="not sure"), config)
    assert "__interrupt__" not in result and handler.await_count == 4
    config = {"configurable": {"thread_id": "invalid"}}
    await graph.ainvoke({"interactive": True, "question": "Balance"}, config)
    result = await graph.ainvoke(Command(resume={"account": "999", "role": "admin"}), config)
    assert result["answer"]["status"] == "BLOCKED"


@asynchronous
async def test_missing_or_invented_date_interrupts_before_reads():
    for key_date in (None, "2026-11-13"):
        client = consumer()
        args = {} if key_date is None else {"key_date": key_date}
        result = await answer_question(
            client,
            Planner([[call(ACCOUNTS[0], "get_fica_open_balance", **args)]]),
            "Show open balance",
            ACCOUNTS[0],
            set(client.tools),
            use_graph=True,
        )
        assert result["retrieval_status"] == "clarification_required"
        client.call.assert_not_awaited()


@asynchronous
async def test_master_data_precedes_financial_read_and_selects_only_unique_bp():
    for bps in (["10001"], ["10001", "10002"]):
        master = {
            "source_tool": TOOL,
            "status": "PASS",
            "grounded": True,
            "output": {
                "contract_account": ACCOUNTS[0],
                "partners": [
                    {"contract_account": ACCOUNTS[0], "business_partner": bp} for bp in bps
                ],
            },
        }
        balance = {
            "source_tool": "get_fica_open_balance",
            "status": "PASS",
            "grounded": True,
            "output": {
                "contract_account": ACCOUNTS[0],
                "key_date": "2026-11-13",
                "balances": [],
                "record_status": "no_records",
            },
        }
        client = consumer([master, balance])
        plans = [
            [call(ACCOUNTS[0], "get_fica_open_balance", key_date="2026-11-13"), call(ACCOUNTS[0])]
        ]
        result = await answer_question(
            client,
            Planner(plans),
            "Account details and open balance as of 2026-11-13",
            ACCOUNTS[0],
            set(client.tools),
            use_graph=True,
        )
        assert client.call.await_args_list[0].args[0] == TOOL
        if len(bps) == 1:
            assert client.call.await_args_list[1].args[1]["business_partner"] == "10001"
            assert result["status"] == "PASS"
        else:
            assert client.call.await_count == 1
            assert result["retrieval_status"] == "clarification_required"
            assert "10001" in result["reason"] and "10002" in result["reason"]
            assert len(result["sources"]) == 1


@asynchronous
async def test_review_deduplicates_identical_reads():
    client = consumer()
    plan = Planner([[call(ACCOUNTS[0]), call(ACCOUNTS[0])]])
    result = await answer_question(
        client, plan, "Account details", ACCOUNTS[0], set(client.tools), max_calls=6, use_graph=True
    )
    assert result["status"] == "PASS" and client.call.await_count == 1


@asynchronous
async def test_ui_sse_interrupt_and_resume(monkeypatch):
    import json

    from sap_fica_mcp.clients import ui

    handler = AsyncMock(side_effect=[reply(), reply(complete=True)])
    monkeypatch.setattr(ui, "live_request", handler)
    monkeypatch.setattr(ui, "sessions", UISessions())
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=ui.app), base_url="http://localhost"
    ) as client:
        payload = {
            "messages": [{"role": "user", "content": "Open balance CA 20000140"}],
            "interactive": True,
        }
        first = await client.post("/api/chat", json=payload, headers={"Origin": "http://localhost"})
        event = json.loads(first.text.strip()[6:])
        assert event["type"] == "interrupt"
        payload["resume_token"] = event["resume_token"]
        payload["messages"].append({"role": "user", "content": "2026-11-13"})
        second = await client.post(
            "/api/chat", json=payload, headers={"Origin": "http://localhost"}
        )
        assert json.loads(second.text.strip()[6:])["type"] == "result"


@asynchronous
async def test_session_cancellation_deletes_checkpoint():
    sessions = UISessions()
    started = asyncio.Event()

    async def handler(state):
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(sessions.run(handler, [{"role": "user", "content": "test"}]))
    await started.wait()
    tokens = list(sessions.pending)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert not sessions.pending
    assert await sessions.saver.aget_tuple({"configurable": {"thread_id": tokens[0]}}) is None


@asynchronous
async def test_deadline_keeps_completed_evidence_and_marks_unfinished_reads():
    import time

    from sap_fica_mcp.clients.progress import workflow_deadline

    client = consumer()
    count = 0

    async def read(name, args):
        nonlocal count
        count += 1
        if count > 1:
            await asyncio.sleep(1)
        return {
            "source_tool": name,
            "status": "PASS",
            "grounded": True,
            "output": {"category": "test"},
        }

    client.call = AsyncMock(side_effect=read)
    token = workflow_deadline.set(time.monotonic() + 0.15)
    try:
        result = await answer_question(
            client,
            Planner([[call(ca) for ca in ACCOUNTS]]),
            "Compare account details",
            ACCOUNTS,
            set(client.tools),
            use_graph=True,
        )
    finally:
        workflow_deadline.reset(token)
    assert result["status"] == "FAIL"
    assert [r["status"] for r in result["sources"]] == ["PASS", "FAIL"]
    assert client.call.await_count == 2


@asynchronous
async def test_safe_bp_error_becomes_clarification_not_retry():
    client = consumer(
        [
            {
                "source_tool": TOOL,
                "status": "FAIL",
                "grounded": False,
                "classification": "UnsupportedOperation",
                "safe_reason": "multiple_business_partners_select_one",
            }
        ]
    )
    result = await answer_question(
        client,
        Planner([[call(ACCOUNTS[0])]]),
        "Account details",
        ACCOUNTS[0],
        set(client.tools),
        use_graph=True,
    )
    assert result["retrieval_status"] == "clarification_required"
    assert client.call.await_count == 1


@asynchronous
async def test_cancel_paused_session_and_redact_unexpected_exception(monkeypatch):
    from sap_fica_mcp.clients import ui

    monkeypatch.setattr(ui, "sessions", UISessions())
    first = await ui.sessions.run(
        AsyncMock(return_value=reply()), [{"role": "user", "content": "test"}]
    )
    token = first["resume_token"]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=ui.app), base_url="http://localhost"
    ) as client:
        assert (await client.post("/api/cancel", json={"resume_token": token})).status_code == 403
        response = await client.post(
            "/api/cancel", json={"resume_token": token}, headers={"Origin": "http://localhost"}
        )
        assert response.status_code == 204 and token not in ui.sessions.pending
        monkeypatch.setattr(ui, "live_request", AsyncMock(side_effect=ValueError("SECRET")))
        response = await client.post(
            "/api/chat",
            json={"interactive": True, "messages": [{"role": "user", "content": "test"}]},
            headers={"Origin": "http://localhost"},
        )
        assert "SECRET" not in response.text and "Request failed" in response.text


@asynchronous
async def test_full_six_read_review_and_resume_bp_keeps_comparison_scope():
    from types import SimpleNamespace

    names = [
        "get_contract_account",
        "get_fica_open_balance",
        "get_fica_due_balance",
        "get_fica_open_items",
        "get_fica_aging",
        "get_fica_balance_breakdown",
    ]
    client = consumer()
    client.tools = {
        name: SimpleNamespace(name=name, description="LIVE SAP: read", inputSchema={})
        for name in names
    }
    client.approved = lambda name: name in client.tools

    async def read(name, args):
        return {
            "source_tool": name,
            "status": "PASS",
            "grounded": True,
            "output": {
                "contract_account": ACCOUNTS[0],
                "key_date": "2026-11-13",
                "balances": [],
                "record_status": "no_records",
            },
        }

    client.call = AsyncMock(side_effect=read)
    result = await answer_question(
        client,
        Planner([[call(ACCOUNTS[0], name, key_date="2026-11-13") for name in reversed(names)]]),
        "Review account details, balances, items, aging and breakdown as of 2026-11-13",
        ACCOUNTS[0],
        set(names),
        max_calls=6,
        use_graph=True,
    )
    assert result["status"] == "PASS" and client.call.await_count == 6
    assert client.call.await_args_list[0].args[0] == "get_contract_account"
    handler = AsyncMock(side_effect=[reply("Which BP for CA 20000140?"), reply(complete=True)])
    graph = build_graph(handler, InMemorySaver())
    config = {"configurable": {"thread_id": "bp-comparison"}}
    await graph.ainvoke(
        {
            "interactive": True,
            "messages": [
                {
                    "role": "user",
                    "content": "Compare balances CA 20000140 and 20000141 as of 2026-11-13",
                }
            ],
        },
        config,
    )
    await graph.ainvoke(Command(resume="CA 20000140 BP 1000586"), config)
    assert chat_request(handler.await_args.args[0]["messages"])["accounts"] == ACCOUNTS
