from types import SimpleNamespace

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.analysis_intent import analysis_plan
from sap_fica_mcp.clients.customer_behavior import behavior_summary
from sap_fica_mcp.clients.presentation import present_answer
from tests.helpers import asynchronous
from tests.integration.test_multi_account import consumer

NAMES = ("get_fica_payment_history", "list_fica_documents", "get_fica_invoice_items")
QUESTION = (
    "Previous user messages (context only):\nCA 20000140 BP 1000586 from 2025-11-11 to 2026-11-11 in USD\n"
    "Latest user request:\nAnalyze the customer behavior"
)


def sources():
    payments = [
        {
            "CAPaymentDocument": "910000000027" if i < 3 else "910000000063",
            "CreationDate": "2026-03-22" if i < 3 else "2026-03-28",
            "DisplayCurrency": "USD",
            "AmountInDisplayCurrency": amount,
        }
        for i, amount in enumerate(("3.27", "3.46", "3.27", "9.00"))
    ]
    docs = [{"CAClearingStatus": ""}, {"CAClearingStatus": "9"}]
    return [
        {
            "source_tool": name,
            "status": "PASS",
            "grounded": True,
            "output": {"contract_account": "20000140", "records": rows, "truncated": False},
        }
        for name, rows in zip(NAMES, (payments, docs, []))
    ]


@pytest.mark.parametrize(
    "phrase",
    ["Analyze the customer behavior", "Analyze this profile", "Review customer payment behaviour"],
)
@pytest.mark.parametrize("budget", [2, 6])
def test_customer_plan_selects_evidence_and_reuses_explicit_context(phrase, budget):
    question = QUESTION.rsplit("Latest user request:", 1)[0] + "Latest user request:\n" + phrase
    plan = analysis_plan(question, ["20000140"], dict.fromkeys(NAMES), budget)
    calls = plan["calls"]
    assert [c["name"] for c in calls] == list(NAMES[:2] if budget == 2 else NAMES)
    for call in calls:
        assert call["args"]["business_partner"] == "1000586"
        assert call["args"]["from_date"] == "2025-11-11"
        if call["name"] != "list_fica_documents":
            assert call["args"]["display_currency"] == "USD"


@pytest.mark.parametrize(
    "question",
    ["Analyze this profile", "Analyze customer behavior from 2026-02-30 to 2026-03-01 in USD"],
)
def test_missing_or_invalid_inputs_clarify(question):
    assert "reason" in analysis_plan(question, ["20000140"], dict.fromkeys(NAMES))


def test_missing_tools_still_plan_available_payment_evidence():
    plan = analysis_plan(QUESTION, ["20000140"], {"get_fica_payment_history": None})
    assert [c["name"] for c in plan["calls"]] == ["get_fica_payment_history"]
    assert plan["unavailable_sources"] == ["list_fica_documents", "get_fica_invoice_items"]


def test_summary_for_user_sample_is_bounded_and_distinguishes_items_documents():
    result = behavior_summary(sources())
    assert len(result.split()) <= 100
    assert "4 payment items reference 2 distinct payment documents" in result
    assert "USD 19.00" in result
    assert "1 cleared and 1 open" in result
    assert "not confirmed payment dates" in result
    assert "not a payment-header total" in result
    assert "2026-03-22 to 2026-03-28" in result


def test_partial_failed_and_mixed_currencies_preserve_limits():
    data = sources()
    data[0]["output"]["truncated"] = True
    data[0]["output"]["records"][0]["DisplayCurrency"] = "EUR"
    data[1].update(status="FAIL", output=None)
    text = behavior_summary(data)
    assert len(text.split()) <= 100
    assert "Some reads failed" in text and "truncated" in text
    assert "USD 19.00" not in text
    assert "reliability cannot be established" in text


@asynchronous
async def test_agent_and_ui_produce_analysis_not_just_tables():
    client = consumer(sources())
    client.tools.update(
        {
            name: SimpleNamespace(name=name, description="LIVE SAP: test", inputSchema={})
            for name in NAMES
        }
    )
    result = await answer_question(
        client, None, QUESTION, ["20000140"], set(client.tools), max_calls=6
    )
    assert result["status"] == "PASS"
    assert [c.args[0] for c in client.call.await_args_list] == list(NAMES)
    view = present_answer(result, result["answer"])
    assert view["brief"] == result["analysis_summary"]
    assert view["summary"] == [result["analysis_summary"]]
    assert view["analysis_word_limit"] == 100
    assert "2 distinct payment documents" in view["brief"]
    assert len(view["brief"].split()) <= 100


@pytest.mark.parametrize("missing", ["failed", "empty", "unavailable"])
@asynchronous
async def test_partial_sources_still_produce_successful_bounded_analysis(missing):
    data = sources()
    if missing == "failed":
        data[1].update(
            status="FAIL", grounded=False, output=None, classification="AccountAccessDenied"
        )
    elif missing == "empty":
        data[1]["output"]["records"] = []
    else:
        data = data[:1]
    client = consumer(data)
    names = NAMES[:1] if missing == "unavailable" else NAMES
    client.tools.update(
        {
            name: SimpleNamespace(name=name, description="LIVE SAP: test", inputSchema={})
            for name in names
        }
    )
    result = await answer_question(
        client, None, QUESTION, ["20000140"], set(client.tools), max_calls=6
    )
    assert result["status"] == "PASS"
    assert result["retrieval_status"] == "partial_data"
    assert result["analysis_complete"] is False
    assert "4 payment items" in result["analysis_summary"]
    assert len(result["analysis_summary"].split()) <= 100
    assert not result["analysis_summary"].startswith(
        ("Some reads failed", "Invoice", "Creation dates")
    )
    assert len(client.call.await_args_list) == len(names)


def test_no_records_does_not_invent_findings_or_behavior():
    data = sources()
    for source in data:
        source["output"]["records"] = []
    text = behavior_summary(data)
    assert "no matching records" in text
    assert "0 open" not in text and "cannot be assessed" in text


def test_documents_can_be_used_without_unneeded_currency():
    question = "Analyze customer behavior from 2026-01-01 to 2026-02-01"
    plan = analysis_plan(question, ["20000140"], dict.fromkeys(NAMES))
    assert [c["name"] for c in plan["calls"]] == ["list_fica_documents"]
