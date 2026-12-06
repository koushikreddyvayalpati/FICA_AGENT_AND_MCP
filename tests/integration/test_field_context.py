from types import SimpleNamespace

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import chat_request
from sap_fica_mcp.clients.item_intent import attach_item_fields
from sap_fica_mcp.clients.response_view import fallback_columns, split_view
from tests.helpers import asynchronous
from tests.integration.test_multi_account import consumer

SELECTED = "can you fetch CA line items with only due date and due amount fields only for ca 20000140 as of 2026-11-11"
DEFAULT = "can you fetch CA line items for ca 20000140 as of 2026-11-11"


def context(*turns):
    return chat_request([{"role": "user", "content": t} for t in turns])["question"]


def test_new_request_resets_old_columns_but_clarification_keeps_current_selection():
    assert fallback_columns(context(SELECTED, DEFAULT)) == []
    assert fallback_columns(context(SELECTED, DEFAULT, DEFAULT)) == []
    assert fallback_columns(context(SELECTED, "as of 2026-11-12")) == ["due_date", "due_amount"]
    assert fallback_columns(context(SELECTED, DEFAULT, "as of 2026-11-12")) == []
    assert fallback_columns(context(SELECTED, "show all fields", "as of 2026-11-12")) == []


def test_model_cannot_reintroduce_stale_fields_on_default_request():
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
        context(SELECTED, DEFAULT),
    )
    tool = SimpleNamespace(inputSchema={"properties": {"fields": {}}})
    attached = attach_item_fields(plan, {"get_fica_open_items": tool})
    assert "fields" not in attached["calls"][0]["args"]
    assert attached["display_columns"] == []


@asynchronous
async def test_same_conversation_selected_then_default_then_default_calls():
    client = consumer()
    client.tools["get_fica_open_items"] = SimpleNamespace(
        name="get_fica_open_items",
        description="LIVE SAP: open items",
        inputSchema={"properties": {"fields": {}}},
    )
    client.approved = lambda name: name in client.tools
    turns = []
    for question in [SELECTED, DEFAULT, DEFAULT]:
        turns.append(question)
        result = await answer_question(
            client, None, context(*turns), "20000140", set(client.tools), use_graph=True
        )
        assert result["status"] == "PASS"
    arguments = [call.args[1] for call in client.call.await_args_list]
    assert arguments[0]["fields"] == ["due_date", "due_amount"]
    assert "fields" not in arguments[1] and "fields" not in arguments[2]
    assert result["display_columns"] == []
