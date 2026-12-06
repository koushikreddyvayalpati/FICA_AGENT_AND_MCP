"""MCP entry points for metadata-validated Business Partner reads."""

from datetime import date

from mcp.types import ToolAnnotations

from sap_fica_mcp.domain.errors import SAPDataValidationError
from sap_fica_mcp.domain.models import Limit
from sap_fica_mcp.sap.business_partners import BusinessPartners
from sap_fica_mcp.sap.scoped_reads import AccountID, PartnerID


def register_business_partner_tools(server, service, identity):
    adapter = service.adapter.business_partners
    if not adapter.ready or adapter.registered:
        return

    async def get_business_partner(
        business_partner: PartnerID | None = None, contract_account: AccountID | None = None
    ) -> BusinessPartners:
        """LIVE SAP: get a BP by business_partner alone, or find authorized partners using contract_account. Supply at least one. Both selectors together must be authorized. A CA-only lookup may return multiple partners. Requires BP master-data permission."""
        if business_partner is None and contract_account is None:
            raise SAPDataValidationError({"reason": "business_partner_or_account_required"})
        return await service.run_business_partners(
            identity(),
            "get_business_partner",
            lambda access: adapter.query(access, business_partner, top=100),
            bp=business_partner,
            account=contract_account,
        )

    async def list_business_partners(
        top: Limit = 10, created_from: date | None = None, created_to: date | None = None
    ) -> BusinessPartners:
        """LIVE SAP: list up to top (1-100, default 10) BPs without a CA. Optional created_from/created_to YYYY-MM-DD filter CreationDate, both inclusive; provide both dates. Limited to authorized BPs unless trusted directory access is granted. Reports potential truncation, not a total count."""
        return await service.run_business_partners(
            identity(),
            "list_business_partners",
            lambda access: adapter.query(
                access, top=top, created_from=created_from, created_to=created_to
            ),
        )

    for function in (get_business_partner, list_business_partners):
        server.add_tool(
            function,
            annotations=ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, openWorldHint=False, idempotentHint=True
            ),
        )
    adapter.registered = True
