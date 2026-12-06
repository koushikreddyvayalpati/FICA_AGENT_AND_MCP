import pytest
from sap_fica_mcp.domain.service import Service
from sap_fica_mcp.domain.models import BalanceRequest
from sap_fica_mcp.domain.errors import AccountAccessDenied, SAPRateLimited
from sap_fica_mcp.security.authorization import Policy, Identity, FileEntitlements
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
from tests.helpers import asynchronous, Entitlements, IDENTITY, GRANT
from tests.unit.test_balances import item


@pytest.mark.parametrize(
    "identity,account",
    [
        (IDENTITY, "999"),
        (Identity(subject="test-user", tenant="other"), "20000140"),
        (Identity(subject="admin", tenant="test-tenant"), "20000140"),
    ],
)
@asynchronous
async def test_denied_before_sap(identity, account):
    class NeverSAP(MockContractAccounts):
        async def balance_items(self, *args):
            pytest.fail("SAP touched before authorization")

    service = Service(NeverSAP(), Policy(Entitlements()))
    with pytest.raises(AccountAccessDenied):
        await service.balance(identity, BalanceRequest(contract_account=account))


@asynchronous
async def test_unconfigured_entitlements_deny():
    with pytest.raises(AccountAccessDenied):
        await Policy(FileEntitlements(None)).require(IDENTITY, "20000140")


@pytest.mark.parametrize(
    "changes", [{"contract_account": "2"}, {"business_partner": "3"}, {"company_code": "9999"}]
)
def test_response_scope_validation(changes):
    with pytest.raises(AccountAccessDenied):
        Policy(Entitlements()).validate_rows(GRANT, [item(**changes)])


@asynchronous
async def test_rate_limit_and_audit(caplog):
    import logging

    caplog.set_level(logging.INFO, logger="fica.audit")
    service = Service(MockContractAccounts(), Policy(Entitlements()), rate=1)
    await service.balance(IDENTITY, BalanceRequest(contract_account="20000140"))
    with pytest.raises(SAPRateLimited):
        await service.balance(IDENTITY, BalanceRequest(contract_account="20000140"))
    assert "correlation_id" in caplog.text
    assert "226.00" not in caplog.text and "20000140" not in caplog.text


@asynchronous
async def test_breakdown_truncation():
    service = Service(MockContractAccounts(), Policy(Entitlements()))
    result = await service.breakdown(IDENTITY, BalanceRequest(contract_account="20000140"), 2)
    assert result.truncated and result.total_item_count == 6 and len(result.items) == 2
