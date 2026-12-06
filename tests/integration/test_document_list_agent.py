from types import SimpleNamespace

import pytest

from sap_fica_mcp.clients.agent import answer_question
from tests.helpers import asynchronous
from tests.integration.test_multi_account import Planner, call, consumer

TOOL = "list_fica_documents"


@pytest.mark.parametrize("with_dates", [True, False])
@asynchronous
async def test_document_list_agent_executes_or_clarifies_missing_dates(with_dates):
    client = consumer()
    client.tools[TOOL] = SimpleNamespace(
        name=TOOL, description="LIVE SAP: documents", inputSchema={}
    )
    client.call.return_value = {
        "status": "PASS",
        "grounded": True,
        "source_tool": TOOL,
        "output": {"records": [], "truncated": False},
    }
    planner = Planner([[call("20000140", TOOL, from_date="2026-01-01", to_date="2026-11-11")]])
    question = "Show all documents for CA 20000140"
    if with_dates:
        question += " from 2026-01-01 to 2026-11-11"
    result = await answer_question(client, planner, question, ["20000140"], set(client.tools))
    if with_dates:
        assert result["status"] == "PASS"
        client.call.assert_awaited_once_with(
            TOOL,
            {
                "contract_account": "20000140",
                "from_date": "2026-01-01",
                "to_date": "2026-11-11",
            },
        )
    else:
        assert result["retrieval_status"] == "clarification_required"
        assert "posting-date range" in result["reason"]
        client.call.assert_not_awaited()


@pytest.mark.parametrize("followup", [False, True])
@pytest.mark.parametrize("planned_end", ["2026-11-1", "2026-11-01"])
@asynchronous
async def test_unpadded_date_and_clarification_execute_normalized(followup, planned_end):
    client = consumer()
    client.tools[TOOL] = SimpleNamespace(
        name=TOOL, description="LIVE SAP: documents", inputSchema={}
    )
    planner = Planner([[call("20000140", TOOL, from_date="2026-01-01", to_date=planned_end)]])
    question = "Show all documents for CA 20000140 from 2026-01-01 to 2026-11-1"
    if followup:
        question = (
            "Previous user messages (context only):\n"
            + question
            + "\nLatest user request:\n2026-01-01 to 2026-11-1"
        )
    await answer_question(client, planner, question, ["20000140"], set(client.tools))
    client.call.assert_awaited_once_with(
        TOOL,
        {
            "contract_account": "20000140",
            "from_date": "2026-01-01",
            "to_date": "2026-11-01",
        },
    )


@asynchronous
async def test_invalid_user_date_does_not_authorize_model_repair():
    client = consumer()
    client.tools[TOOL] = SimpleNamespace(
        name=TOOL, description="LIVE SAP: documents", inputSchema={}
    )
    planner = Planner([[call("20000140", TOOL, from_date="2026-01-01", to_date="2026-02-28")]])
    result = await answer_question(
        client,
        planner,
        "Show documents for CA 20000140 from 2026-01-01 to 2026-2-30",
        ["20000140"],
        set(client.tools),
    )
    assert result["retrieval_status"] == "clarification_required"
    client.call.assert_not_awaited()


@pytest.mark.parametrize(
    "text,expected",
    [
        ("2026-11-1", "2026-11-01"),
        ("2026-1-1", "2026-01-01"),
        ("2024-2-29", "2024-02-29"),
        ("2026-2-29", "2026-2-29"),
        ("11/1/2026", "11/1/2026"),
        ("2026-11-100", "2026-11-100"),
        ("ID2026-1-1", "ID2026-1-1"),
    ],
)
def test_date_normalization_is_unambiguous(text, expected):
    from sap_fica_mcp.clients.dates import normalize_dates

    assert normalize_dates(text) == expected
