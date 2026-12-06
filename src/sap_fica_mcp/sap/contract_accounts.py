from typing import Protocol
from datetime import date
import json
from importlib.resources import files
from sap_fica_mcp.sap.normalization import balance_item
from sap_fica_mcp.domain.models import Account, BalanceRequest, Item
from sap_fica_mcp.domain.errors import UnsupportedOperation
from sap_fica_mcp.security.authorization import Grant


class ContractAccounts(Protocol):
    source: str

    async def account(self, grant: Grant) -> Account: ...
    async def balance_items(self, request: BalanceRequest, grant: Grant) -> list[Item]: ...


class UnverifiedContractAccounts:
    source = "SAP integration disabled: metadata validation required"

    async def account(self, grant: Grant) -> Account:
        raise UnsupportedOperation()

    async def balance_items(self, request: BalanceRequest, grant: Grant) -> list[Item]:
        # Do not invent the bound entity key, complete parameter list, or date literals.
        raise UnsupportedOperation()


class MockContractAccounts:
    """Synthetic regression case, never a live fallback. No production wiring."""

    source = "SYNTHETIC RetrieveAccountBalance regression fixture"

    async def account(self, grant: Grant) -> Account:
        if grant.contract_account != "20000140":
            raise UnsupportedOperation()
        return Account(
            contract_account=grant.contract_account,
            business_partners=["1000586"],
        )

    async def balance_items(self, request: BalanceRequest, grant: Grant) -> list[Item]:
        if request.contract_account != "20000140" or request.key_date not in (
            None,
            date(2026, 1, 31),
        ):
            raise UnsupportedOperation()
        payload = json.loads(
            files("sap_fica_mcp.sap").joinpath("fixtures/balance.json").read_text()
        )
        return [balance_item(row, company_code="1000") for row in payload["value"]]
