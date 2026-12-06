"""Explicit MCP schemas for reviewed read-only SAP contracts. Never expose actions."""

from datetime import date

from mcp.types import ToolAnnotations

from sap_fica_mcp.domain.models import Currency, Limit
from sap_fica_mcp.sap.read_specs import SPECS
from sap_fica_mcp.sap.scoped_reads import AccountID, PartnerID, ReadRequest, ScopedRecords


def register_read_tools(server, service, identity):
    adapters = getattr(service.adapter, "read_services", None)
    if adapters is None:
        return

    async def execute(name, **kwargs):
        request = ReadRequest(**kwargs)
        return await service.run(
            identity(), request, name, lambda grant: adapters.read(name, request, grant)
        )

    async def get_fica_payment_history(
        contract_account: AccountID,
        display_currency: Currency,
        from_date: date,
        to_date: date,
        business_partner: PartnerID | None = None,
        limit: Limit = 20,
    ) -> ScopedRecords:
        return await execute(
            "get_fica_payment_history",
            contract_account=contract_account,
            display_currency=display_currency,
            from_date=from_date,
            to_date=to_date,
            business_partner=business_partner,
            limit=limit,
        )

    async def get_fica_invoice_items(
        contract_account: AccountID,
        display_currency: Currency,
        from_date: date,
        to_date: date,
        business_partner: PartnerID | None = None,
        limit: Limit = 20,
    ) -> ScopedRecords:
        return await execute(
            "get_fica_invoice_items",
            contract_account=contract_account,
            display_currency=display_currency,
            from_date=from_date,
            to_date=to_date,
            business_partner=business_partner,
            limit=limit,
        )

    async def get_fica_document_items(
        contract_account: AccountID,
        document_number: AccountID,
        business_partner: PartnerID | None = None,
        limit: Limit = 20,
    ) -> ScopedRecords:
        return await execute(
            "get_fica_document_items",
            contract_account=contract_account,
            document_number=document_number,
            business_partner=business_partner,
            limit=limit,
        )

    async def list_fica_documents(
        contract_account: AccountID,
        from_date: date,
        to_date: date,
        business_partner: PartnerID | None = None,
    ) -> ScopedRecords:
        return await execute(
            "list_fica_documents",
            contract_account=contract_account,
            from_date=from_date,
            to_date=to_date,
            business_partner=business_partner,
        )

    async def get_dunning_history(
        contract_account: AccountID,
        from_date: date,
        to_date: date,
        business_partner: PartnerID | None = None,
        limit: Limit = 20,
    ) -> ScopedRecords:
        return await execute(
            "get_dunning_history",
            contract_account=contract_account,
            from_date=from_date,
            to_date=to_date,
            business_partner=business_partner,
            limit=limit,
        )

    async def get_fica_creditworthiness(
        contract_account: AccountID,
        business_partner: PartnerID,
    ) -> ScopedRecords:
        return await execute(
            "get_fica_creditworthiness",
            contract_account=contract_account,
            business_partner=business_partner,
        )

    async def get_fica_security_deposits(
        contract_account: AccountID,
        from_date: date,
        to_date: date,
        business_partner: PartnerID | None = None,
        limit: Limit = 20,
    ) -> ScopedRecords:
        return await execute(
            "get_fica_security_deposits",
            contract_account=contract_account,
            from_date=from_date,
            to_date=to_date,
            business_partner=business_partner,
            limit=limit,
        )

    functions = (
        get_fica_payment_history,
        get_fica_invoice_items,
        get_fica_document_items,
        list_fica_documents,
        get_dunning_history,
        get_fica_creditworthiness,
        get_fica_security_deposits,
    )
    for function in functions:
        name = function.__name__
        if name not in adapters.ready or name in adapters.registered:
            continue
        server.add_tool(
            function,
            name=name,
            description="LIVE SAP: " + SPECS[name].description,
            annotations=ToolAnnotations(
                readOnlyHint=True, destructiveHint=False, openWorldHint=False, idempotentHint=True
            ),
        )
        adapters.registered.add(name)
