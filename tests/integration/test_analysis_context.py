from datetime import date
from types import SimpleNamespace

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.analysis_intent import analysis_plan
from sap_fica_mcp.clients.chat import chat_request
from sap_fica_mcp.clients.dates import resolve_dates
from sap_fica_mcp.clients.presentation import present_answer
from tests.helpers import asynchronous
from tests.integration.test_multi_account import consumer

TOOLS = dict.fromkeys(
    [
        "get_contract_account",
        "get_fica_open_balance",
        "get_fica_due_balance",
        "get_fica_open_items",
        "get_fica_aging",
        "list_fica_documents",
    ]
)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("from jan 2026 to present date", "from 2026-01-01 to 2026-11-15"),
        ("from February 2024 through February 2024", "from 2024-02-01 through 2024-02-29"),
        ("as of today", "as of 2026-11-15"),
        ("to current date", "to 2026-11-15"),
        ("01/02/2026", "01/02/2026"),
    ],
)
def test_explicit_relative_and_month_dates(text, expected):
    assert resolve_dates(text, date(2026, 11, 15)) == expected


def test_account_survives_more_than_six_turns_and_explicit_switch_wins():
    messages = [{"role": "user", "content": "CA 20000140"}]
    messages += [{"role": "user", "content": "all document items"}] * 8
    assert chat_request(messages)["accounts"] == ["20000140"]
    messages += [{"role": "user", "content": "CA 20000141"}]
    assert chat_request(messages)["accounts"] == ["20000141"]
    assert chat_request([{"role": "user", "content": "all documents"}])["accounts"] == []


def test_account_analysis_has_financial_evidence_not_only_master():
    plan = analysis_plan("analayze the CA as of 2026-11-15", ["20000140"], TOOLS)
    assert {c["name"] for c in plan["calls"]} == set(TOOLS) - {"list_fica_documents"}
    assert "date" in analysis_plan("analyze the CA", ["20000140"], TOOLS)["reason"]


def test_document_analysis_account_reply_preserves_pending_intent():
    question = "Previous user messages (context only):\ndoc items pattern and behavuiour\nLatest user request:\n20000140"
    plan = analysis_plan(question, ["20000140"], TOOLS)
    assert "posting-date range" in plan["reason"]
    question = "Previous user messages (context only):\ndoc items pattern and behavuiour\n20000140\nLatest user request:\nfrom jan 2026 to present date"
    plan = analysis_plan(resolve_dates(question, date(2026, 11, 15)), ["20000140"], TOOLS)
    assert plan["calls"] == [
        {
            "name": "list_fica_documents",
            "args": {
                "contract_account": "20000140",
                "from_date": "2026-01-01",
                "to_date": "2026-11-15",
            },
        }
    ]


@asynchronous
async def test_all_documents_natural_range_executes_without_model_or_clarification():
    client = consumer()
    client.tools["list_fica_documents"] = SimpleNamespace(
        name="list_fica_documents", description="LIVE SAP: documents", inputSchema={}
    )
    question = resolve_dates(
        "Previous user messages (context only):\nall document items\nLatest user request:\nfrom jan 2026 to present date",
        date(2026, 11, 15),
    )
    await answer_question(client, None, question, ["20000140"], set(client.tools), max_calls=6)
    client.call.assert_awaited_once_with(
        "list_fica_documents",
        {"contract_account": "20000140", "from_date": "2026-01-01", "to_date": "2026-11-15"},
    )


def test_security_deposit_denial_has_actionable_reason_without_grant_change():
    data = {
        "status": "FAIL",
        "sources": [
            {
                "source_tool": "get_fica_security_deposits",
                "status": "FAIL",
                "classification": "AccountAccessDenied",
                "safe_reason": "account_wide_read_required",
            }
        ],
    }
    result = present_answer(data, "")
    assert "account-wide read permission" in result["brief"]
    assert "administrator" in result["brief"]
    assert len(result["brief"].split()) <= 40


@asynchronous
async def test_account_analysis_executes_financial_workflow():
    client = consumer()
    client.tools.update(
        {
            name: SimpleNamespace(name=name, description="LIVE SAP: test", inputSchema={})
            for name in TOOLS
        }
    )
    await answer_question(
        client,
        None,
        "analayze the CA as of 2026-11-15",
        ["20000140"],
        set(client.tools),
        max_calls=6,
    )
    names = [call.args[0] for call in client.call.await_args_list]
    assert names[0] == "get_contract_account"
    assert set(names) == set(TOOLS) - {"list_fica_documents"}
    assert all(
        call.args[1].get("key_date") == "2026-11-15" for call in client.call.await_args_list[1:]
    )


@pytest.mark.parametrize(
    "question",
    [
        "show document 1000006 for CA 20000140",
        "show all documents only cleared for CA 20000140",
        "review payment history for CA 20000140",
    ],
)
def test_specialized_requests_stay_with_schema_planner(question):
    assert analysis_plan(question, ["20000140"], TOOLS) is None
