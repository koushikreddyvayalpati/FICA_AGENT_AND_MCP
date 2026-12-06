from copy import deepcopy

import pytest

from sap_fica_mcp.clients.evidence import reconcile_sources
from sap_fica_mcp.clients.presentation import present_answer


def sources():
    selection = {
        "contract_account": "001",
        "business_partner": "002",
        "key_date": "2026-11-13",
        "include_statistical": False,
    }
    item = {
        "contract_account": "001",
        "business_partner": "002",
        "company_code": "1000",
        "document": "0001",
        "bp_item": "001",
        "sub_item": "000",
        "repetition_item": "000",
        "currency": "USD",
        "open_amount": "1234567890123456.12345678",
        "due_amount": "0.01",
        "statistical": False,
        "clearing_status": "",
    }
    return [
        {
            "source_tool": "get_fica_open_items",
            "status": "PASS",
            "selection": selection,
            "output": {
                "contract_account": "001",
                "key_date": "2026-11-13",
                "truncated": False,
                "total_item_count": 1,
                "items": [item],
            },
        },
        {
            "source_tool": "get_fica_open_balance",
            "status": "PASS",
            "selection": selection,
            "output": {
                **selection,
                "completeness": "complete",
                "record_status": "records",
                "balances": [{"currency": "USD", "amount": item["open_amount"]}],
            },
        },
    ]


def test_precise_reconciliation_and_signed_difference():
    data = sources()
    check = reconcile_sources(data)[0]
    assert check["status"] == "MATCH" and check["difference"] == "0.00000000"
    data[1]["output"]["balances"][0]["amount"] = "1234567890123456.12345679"
    check = reconcile_sources(data)[0]
    assert check["status"] == "DIFFERENCE" and check["difference"] == "-0.00000001"
    assert "cause is not established" in check["explanation"]
    presentation = present_answer({"status": "PASS", "sources": data}, "Results")
    assert presentation["sections"][-1]["title"] == "Cross-source reconciliation"


@pytest.mark.parametrize(
    "variant",
    [
        "partial",
        "duplicate",
        "date",
        "bp",
        "statistics",
        "missing_scope",
        "empty",
        "missing_identity",
        "currency",
    ],
)
def test_incompatible_sources_are_not_compared(variant):
    data = deepcopy(sources())
    if variant == "partial":
        data[0]["output"]["truncated"] = True
    elif variant == "duplicate":
        data[0]["output"]["items"] *= 2
        data[0]["output"]["total_item_count"] = 2
    elif variant == "date":
        data[0]["output"]["key_date"] = "2026-11-12"
    elif variant == "bp":
        data[0]["output"]["items"][0]["business_partner"] = "003"
    elif variant == "statistics":
        data[0]["output"]["items"][0]["statistical"] = True
    elif variant == "missing_scope":
        del data[0]["selection"]
    elif variant == "empty":
        data[0]["output"]["items"] = []
        data[0]["output"]["total_item_count"] = 0
    elif variant == "missing_identity":
        del data[0]["output"]["items"][0]["sub_item"]
    else:
        data[1]["output"]["balances"][0]["currency"] = "EUR"
    checks = reconcile_sources(data)
    assert checks and all(c["status"] == "NOT_COMPARABLE" for c in checks)
    assert all("difference" not in c for c in checks)


def test_failed_source_or_different_account_is_never_joined():
    data = sources()
    data[0]["status"] = "FAIL"
    assert reconcile_sources(data) == []
    data = sources()
    data[0]["output"]["contract_account"] = "other"
    assert reconcile_sources(data) == []
