from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import chat_request
from sap_fica_mcp.clients.interpretation import interpret_results
from sap_fica_mcp.clients.item_intent import attach_item_fields
from sap_fica_mcp.clients.presentation import present_answer
from sap_fica_mcp.clients.response_view import default_item_fields, fallback_columns, split_view
from tests.helpers import asynchronous
from tests.integration.test_multi_account import consumer

QUESTION = "can you fetch CA line items  with amount and document number only\n for ca 20000140 as of 2026-11-11"


@pytest.mark.parametrize(
    "phrase,expected",
    [
        ("with amount and document number only", ["open_amount", "document"]),
        ("with only amount and document number", ["open_amount", "document"]),
        ("with document number and due amount only", ["document", "due_amount"]),
        ("with due amount and document number fields", ["due_amount", "document"]),
        ("with amounts and document numbers only", ["open_amount", "document"]),
        ("with only due date and due amount fields only", ["due_date", "due_amount"]),
        ("with due amounts and document number only", ["due_amount", "document"]),
    ],
)
def test_field_word_order_and_amount_semantics(phrase, expected):
    question = f"fetch CA line items {phrase}\n for CA 20000140 as of 2026-11-11"
    assert not default_item_fields(question)
    assert fallback_columns(question) == expected


def test_default_restored_without_erasing_suffix_field_requests():
    tool = SimpleNamespace(inputSchema={"properties": {"fields": {}}})
    for question, expected in [
        (QUESTION, ["open_amount", "document"]),
        ("fetch CA line items for CA 20000140 as of 2026-11-11", None),
    ]:
        plan = split_view(
            [
                {
                    "name": "get_fica_open_items",
                    "args": {
                        "contract_account": "20000140",
                        "key_date": "2026-11-11",
                        "fields": ["due_date", "due_amount"],
                    },
                }
            ],
            question,
        )
        plan = attach_item_fields(plan, {"get_fica_open_items": tool})
        assert plan["calls"][0]["args"].get("fields") == expected


@asynchronous
async def test_exact_multiline_query_through_graph_and_display_in_conversation():
    client = consumer()
    client.tools["get_fica_open_items"] = SimpleNamespace(
        name="get_fica_open_items",
        description="LIVE SAP: items",
        inputSchema={"properties": {"fields": {}}},
    )
    client.approved = lambda name: name in client.tools
    client.call = AsyncMock(
        return_value={
            "status": "PASS",
            "grounded": True,
            "source_tool": "get_fica_open_items",
            "output": {
                "contract_account": "20000140",
                "key_date": "2026-11-11",
                "truncated": False,
                "total_item_count": 2,
                "items": [
                    {"document": "1000006", "open_amount": "76.73", "currency": "USD"},
                    {"document": "1000007", "open_amount": "81.54", "currency": "USD"},
                ],
            },
        }
    )
    history = [
        {
            "role": "user",
            "content": "fetch CA line items with only due date and due amount fields for ca 20000140 as of 2026-11-11",
        },
        {"role": "user", "content": "fetch CA line items for ca 20000140 as of 2026-11-11"},
        {"role": "user", "content": QUESTION},
    ]
    request = chat_request(history)
    result = await answer_question(
        client, None, request["question"], request["account"], set(client.tools), use_graph=True
    )
    assert result["status"] == "PASS"
    assert client.call.await_args.args[1]["fields"] == ["open_amount", "document"]
    section = present_answer(result, result["answer"])["sections"][0]
    assert section["tables"][0]["columns"] == ["open_amount", "document", "currency"]
    assert "interpreted as open amount" in section["notes"][0]
    assert len(section["tables"][0]["rows"]) == 2


def test_analysis_does_not_claim_absent_document_ids_or_interpret_empty_rows_as_zero():
    for rows, phrase in [
        ([], "No matching line items"),
        ([{"due_amount": "76.73"}], "document identifiers were not requested"),
    ]:
        insights = interpret_results(
            [
                {
                    "source_tool": "get_fica_open_items",
                    "status": "PASS",
                    "output": {"items": rows, "truncated": False},
                }
            ]
        )
        assert phrase in insights[0]["explanation"]
