from sap_fica_mcp.domain.errors import UnsupportedOperation
from typing import Any
from sap_fica_mcp.sap.odata import ODataV2
from sap_fica_mcp.sap.urls import LINE_ITEMS
from sap_fica_mcp.security.authorization import Grant
from sap_fica_mcp.domain.errors import AccountAccessDenied


class LineItems:
    """Internal V2 read, not a balance replacement or MCP-exposed generic query."""

    def __init__(self, odata: ODataV2) -> None:
        if not odata.client.mock:
            raise UnsupportedOperation()
        self.odata = odata

    async def read(self, grant: Grant, cleared: bool = False) -> list[dict[str, Any]]:
        status = "9" if cleared else ""
        rows = await self.odata.collection(
            LINE_ITEMS + "C_CABusinessPartnerLineItem",
            {
                "$filter": f"ContractAccount eq '{grant.contract_account}' and CAClearingStatus eq '{status}'",
                "$format": "json",
            },
        )
        if any(
            r.get("ContractAccount") != grant.contract_account
            or r.get("BusinessPartner") not in grant.business_partners
            or r.get("CompanyCode") not in grant.company_codes
            for r in rows
        ):
            raise AccountAccessDenied()
        return rows
