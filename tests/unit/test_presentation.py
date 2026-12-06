from sap_fica_mcp.clients.presentation import render_results


def balance_result():
    return {
        "source_tool": "get_fica_open_balance",
        "status": "PASS",
        "output": {
            "contract_account": "20000140",
            "key_date": "2026-11-12",
            "business_partner": "1000586",
            "balances": [
                {"currency": "USD", "amount": "12.3400"},
                {"currency": "EUR", "amount": "-5.00"},
            ],
            "include_statistical": False,
            "record_status": "records",
            "calculation_source": "test fixture",
        },
    }


def test_visible_balance_preserves_precision_currency_and_scope():
    text = render_results([balance_result()], "live-server")
    for expected in (
        "USD 12.3400",
        "EUR -5.00",
        "20000140",
        "1000586",
        "2026-11-12",
        "get_fica_open_balance",
        "PASS",
        "excluded",
    ):
        assert expected in text
    assert "synthetic" not in text
    assert "synthetic" in render_results([balance_result()], "mock")


def test_empty_and_denied_are_distinct_and_never_zero():
    result = balance_result()
    result["output"].update(balances=[], record_status="no_records")
    assert "No matching records" in render_results([result], "live-server")
    result.update(status="FAIL", classification="AccountAccessDenied", output=None)
    text = render_results([result], "live-server")
    assert "AccountAccessDenied" in text
    assert "No matching records" not in text
    assert "0.00" not in text
