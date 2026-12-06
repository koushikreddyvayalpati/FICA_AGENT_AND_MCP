from sap_fica_mcp.clients.interpretation import interpret_results


def balance(tool, amount, currency="USD", **scope):
    return {
        "source_tool": tool,
        "status": "PASS",
        "output": {
            "contract_account": "000123",
            "business_partner": "001",
            "key_date": "2026-11-12",
            "include_statistical": False,
            "record_status": "records",
            "balances": [{"amount": amount, "currency": currency}],
            **scope,
        },
    }


def test_comparison_preserves_precision_and_requires_matching_scope_currency():
    opened = balance("get_fica_open_balance", "1234567890123456.12345678")
    due = balance("get_fica_due_balance", "1.00000001")
    insights = interpret_results([opened, due])
    assert "1234567890123455.12345677" in insights[-1]["explanation"]
    for change in (
        {"key_date": "2026-11-13"},
        {"business_partner": "002"},
        {"include_statistical": True},
        {"contract_account": "000124"},
    ):
        other = balance("get_fica_due_balance", "1.00", **change)
        assert len(interpret_results([opened, other])) == 2
    assert len(interpret_results([opened, balance("get_fica_due_balance", "1", "EUR")])) == 2


def test_credit_zero_and_failed_reads_have_distinct_meaning():
    insights = interpret_results(
        [
            balance("get_fica_open_balance", "-10.00"),
            balance("get_fica_due_balance", "0.00"),
            {"source_tool": "get_contract_account", "status": "FAIL", "output": {"fake": 10}},
        ]
    )
    text = str(insights)
    assert "net credit" in text
    assert "Offsetting items may still exist" in text
    assert "cannot establish a balance" in text
    assert "fake" not in text


def test_no_records_partial_items_and_aging_limits():
    insights = interpret_results(
        [
            balance("get_fica_open_balance", "0", record_status="no_records"),
            {
                "source_tool": "get_fica_open_items",
                "status": "PASS",
                "output": {"items": [{"document": "001"}], "truncated": True},
            },
            {
                "source_tool": "get_fica_aging",
                "status": "PASS",
                "output": {
                    "buckets": [{"bucket": "over_90", "currency": "USD", "amount": "50.00"}]
                },
            },
        ]
    )
    assert "not evidence of a zero balance" in insights[0]["explanation"]
    assert "truncated" in insights[1]["explanation"]
    assert "more than 90 days overdue" in insights[2]["explanation"]
    assert "does not replace SAP's due balance" in insights[2]["explanation"]
