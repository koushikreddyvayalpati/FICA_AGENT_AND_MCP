from copy import deepcopy

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.presentation import present_answer
from sap_fica_mcp.clients.response_view import VIEW_TOOL, fallback_columns, split_view
from tests.helpers import asynchronous
from tests.integration.test_multi_account import ACCOUNTS, Planner, call, consumer

QUESTION = "can you fetch CA line items with only due data and amount fields for ca 20000140 as of 2026-11-11"


def evidence():
    return {
        "source_tool": "get_fica_open_items",
        "status": "PASS",
        "grounded": True,
        "requested_account": "20000140",
        "output": {
            "contract_account": "20000140",
            "key_date": "2026-11-11",
            "truncated": False,
            "total_item_count": 2,
            "items": [
                {
                    "document": "1000006",
                    "due_date": "2026-03-06",
                    "due_amount": "76.73",
                    "open_amount": "76.73",
                    "currency": "USD",
                    "business_partner": "1000586",
                },
                {
                    "document": "1000007",
                    "due_date": "2026-03-06",
                    "due_amount": "81.54",
                    "open_amount": "81.54",
                    "currency": "USD",
                    "business_partner": "1000586",
                },
            ],
        },
    }


def test_exact_request_projects_only_requested_columns_without_mutating_evidence():
    source = evidence()
    before = deepcopy(source)
    answer = {"status": "PASS", "sources": [source], "display_columns": fallback_columns(QUESTION)}
    assert answer["display_columns"] == ["due_date", "due_amount"]
    view = present_answer(answer, "Full response")
    section = view["sections"][0]
    assert len(section["tables"]) == 1
    table = section["tables"][0]
    assert table["columns"] == ["due_date", "due_amount", "currency"]
    assert len(table["rows"]) == 2
    assert table["rows"][0] == {"due_date": "2026-03-06", "due_amount": "76.73", "currency": "USD"}
    assert source == before
    assert section["details"][0]["title"] == "Scope and details"
    assert section["scope"] == {"contract_account": "20000140", "key_date": "2026-11-11"}


@pytest.mark.parametrize(
    "question,columns",
    [
        ("Show only due date and due amount", ["due_date", "due_amount"]),
        ("Show only document and currency columns for CA 20000140", ["document", "currency"]),
        ("Show open items for CA 20000140", []),
        ("Show only due items for CA 20000140", []),
        (
            "Previous user messages (context only):\nonly due date and amount fields\nLatest user request:\nshow all fields",
            [],
        ),
    ],
)
def test_fallback_distinguishes_fields_from_row_filters_and_reset(question, columns):
    assert fallback_columns(question) == columns


def test_model_view_action_does_not_enter_read_plan_and_missing_fields_are_explicit():
    plan = split_view(
        [
            call(ACCOUNTS[0]),
            {"name": VIEW_TOOL, "args": {"columns": ["document", "unavailable_field"]}},
        ],
        "Show specific columns",
    )
    assert len(plan["calls"]) == 1 and plan["display_columns"] == ["document", "unavailable_field"]
    view = present_answer({"status": "PASS", "sources": [evidence()], **plan}, "Full")
    assert view["sections"][0]["tables"][0]["rows"][0]["unavailable_field"] is None
    assert "Not returned" in view["sections"][0]["notes"][0]


def test_no_projection_keeps_existing_tables_and_date_only_does_not_add_currency():
    answer = {"status": "PASS", "sources": [evidence()]}
    assert "open_amount" in present_answer(answer, "Full")["sections"][0]["tables"][1]["columns"]
    answer["display_columns"] = ["due_date"]
    assert present_answer(answer, "Full")["sections"][0]["tables"][0]["columns"] == ["due_date"]


@asynchronous
async def test_display_action_is_local_and_does_not_consume_read_budget():
    client = consumer()
    planner = Planner([[call(ACCOUNTS[0]), {"name": VIEW_TOOL, "args": {"columns": ["category"]}}]])
    result = await answer_question(
        client,
        planner,
        "Show only category for CA 20000140",
        ACCOUNTS[0],
        set(client.tools),
        max_calls=1,
        use_graph=True,
    )
    assert result["status"] == "PASS" and result["display_columns"] == ["category"]
    assert client.call.await_count == 1
    assert client.call.await_args.args[0] != VIEW_TOOL


def test_invalid_formatting_metadata_never_becomes_execution():
    plan = split_view(
        [{"name": VIEW_TOOL, "args": {"columns": ["<script>"]}}, call(ACCOUNTS[0])], QUESTION
    )
    assert plan["display_columns"] == ["due_date", "due_amount"] and len(plan["calls"]) == 1


def test_scalar_projection_does_not_disappear_or_repeat_per_partner():
    answer = {
        "status": "PASS",
        "display_columns": ["category"],
        "sources": [
            {
                "source_tool": "get_contract_account",
                "status": "PASS",
                "output": {
                    "contract_account": "001",
                    "category": "01",
                    "partners": [{"business_partner": "002"}, {"business_partner": "003"}],
                },
            }
        ],
    }
    table = present_answer(answer, "Full")["sections"][0]["tables"][0]
    assert table["columns"] == ["category"] and table["rows"] == [{"category": "01"}]
