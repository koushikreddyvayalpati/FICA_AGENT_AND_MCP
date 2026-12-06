from datetime import date
from decimal import Decimal
import pytest
from pydantic import ValidationError
from sap_fica_mcp.domain.balances import calculate
from sap_fica_mcp.domain.models import BalanceRequest, Item
from sap_fica_mcp.domain.errors import SAPDataValidationError, UnsupportedOperation
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
from tests.helpers import asynchronous, GRANT

REQUEST = BalanceRequest(contract_account="20000140", key_date=date(2026, 1, 31))


def item(**changes):
    data = dict(
        contract_account="20000140",
        business_partner="1000586",
        company_code="1000",
        document="0001000006",
        bp_item="001",
        sub_item="000",
        repetition_item="000",
        open_amount="10.01",
        due_amount="2.50",
        currency="USD",
        due_date="2026-01-01",
        statistical=False,
        clearing_status="",
    )
    return Item(**{**data, **changes})


@asynchronous
async def test_known_six_item_regression():
    rows = await MockContractAccounts().balance_items(REQUEST, GRANT)
    result = calculate(REQUEST, rows, "synthetic")
    assert result.item_count == 6
    assert result.balances[0].amount == Decimal("226.00")
    assert result.model_dump(mode="json")["balances"][0]["amount"] == "226.00"


@pytest.mark.parametrize("amount", ["0", "-4.02", "100.11", "0.00000001"])
def test_signed_decimal(amount):
    assert calculate(REQUEST, [item(open_amount=amount)], "test").balances[0].amount == Decimal(
        amount
    )


def test_empty_not_zero():
    result = calculate(REQUEST, [], "test")
    assert result.record_status == "no_records" and result.balances == []
    assert calculate(REQUEST, [item(open_amount="0")], "test").record_status == "records"


def test_currencies_never_combined():
    result = calculate(REQUEST, [item(), item(document="2", currency="EUR")], "test")
    assert {b.currency for b in result.balances} == {"USD", "EUR"}


def test_statistical_and_cleared_selection():
    rows = [item(), item(document="2", statistical=True), item(document="3", clearing_status="9")]
    assert calculate(REQUEST, rows, "test").item_count == 1
    assert (
        calculate(REQUEST.model_copy(update={"include_statistical": True}), rows, "test").item_count
        == 2
    )


def test_due_amount_is_distinct_and_partial_clearing_uses_open():
    assert calculate(REQUEST, [item()], "test", due=True).balances[0].amount == Decimal("2.50")
    assert calculate(REQUEST, [item()], "test").balances[0].amount == Decimal("10.01")


def test_duplicate_rejected():
    with pytest.raises(SAPDataValidationError):
        calculate(REQUEST, [item(), item()], "test")


@pytest.mark.parametrize("value", ["NaN", "Infinity", "-Infinity", "1.123456789"])
def test_invalid_money(value):
    with pytest.raises(ValidationError):
        item(open_amount=value)


@pytest.mark.parametrize("value", ["20000140' or 1 eq 1", "../100", "http://127.0.0.1", "1/2", ""])
def test_invalid_identifier(value):
    with pytest.raises(ValidationError):
        BalanceRequest(contract_account=value)


@asynchronous
async def test_different_date_never_reuses_current_fixture():
    with pytest.raises(UnsupportedOperation):
        await MockContractAccounts().balance_items(
            REQUEST.model_copy(update={"key_date": date(2025, 1, 1)}), GRANT
        )
