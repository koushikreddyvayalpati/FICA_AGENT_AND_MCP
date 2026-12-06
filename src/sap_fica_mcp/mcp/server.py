from datetime import date
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse

from sap_fica_mcp.domain.errors import AccountAccessDenied
from sap_fica_mcp.domain.models import (
    Account,
    AccountDetails,
    Aging,
    Balance,
    BalanceRequest,
    Breakdown,
    DunningItem,
    DunningNotice,
    Identifier,
    ItemFields,
    Limit,
    OpenItems,
)
from sap_fica_mcp.domain.service import Service
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.mock_dunning import MockDunning
from sap_fica_mcp.security.authentication import VerifiedToken
from sap_fica_mcp.security.authorization import Identity
from sap_fica_mcp.settings import Settings


def identity() -> Identity:
    token = get_access_token()
    if not isinstance(token, VerifiedToken):
        raise AccountAccessDenied()
    return token.identity


def create_server(settings: Settings, service: Service, verifier: TokenVerifier) -> FastMCP[Any]:
    server = FastMCP(
        "SAP FI-CA read-only",
        stateless_http=True,
        json_response=True,
        streamable_http_path="/mcp",
        token_verifier=verifier,
        auth=AuthSettings(
            issuer_url=AnyHttpUrl(settings.oauth_issuer),
            resource_server_url=AnyHttpUrl(settings.oauth_audience),
            required_scopes=["fica.read"],
            validate_token_resource=False,  # JWTVerifier checks the configured audience.
        ),
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=[h + ":*" for h in settings.allowed_hosts] + settings.allowed_hosts,
            allowed_origins=settings.allowed_origins,
        ),
    )
    annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    live_balances = settings.sap_live_enabled and isinstance(service.adapter, LiveBalanceAdapter)
    if settings.profile == "mock":

        @server.tool(annotations=annotations)
        async def get_contract_account(contract_account: Identifier) -> Account:
            """Read the authorized account's minimal attributes. SYNTHETIC development data."""
            return await service.account(
                identity(), BalanceRequest(contract_account=contract_account)
            )

        @server.tool(annotations=annotations)
        async def get_fica_open_balance(
            contract_account: Identifier,
            business_partner: Identifier | None = None,
            key_date: date | None = None,
            include_statistical: bool = False,
        ) -> Balance:
            """Sum signed open amounts per currency after authorization; synthetic as-of 2026-01-31 only."""
            return await service.balance(
                identity(),
                BalanceRequest(
                    contract_account=contract_account,
                    business_partner=business_partner,
                    key_date=key_date,
                    include_statistical=include_statistical,
                ),
            )

        @server.tool(annotations=annotations)
        async def get_fica_due_balance(contract_account: Identifier, key_date: date) -> Balance:
            """Return SAP due amounts separately from open amounts; synthetic fixture only."""
            return await service.balance(
                identity(),
                BalanceRequest(contract_account=contract_account, key_date=key_date),
                due=True,
            )

        @server.tool(annotations=annotations)
        async def get_fica_balance_breakdown(
            contract_account: Identifier, limit: Limit = 20
        ) -> Breakdown:
            """Read a bounded item summary; reports truncation. Synthetic fixture only."""
            return await service.breakdown(
                identity(), BalanceRequest(contract_account=contract_account), limit
            )

        dunning = MockDunning()

        @server.tool(annotations=annotations)
        async def get_dunning_history(
            contract_account: Identifier, from_date: date, to_date: date, limit: Limit = 20
        ) -> list[DunningNotice]:
            """SYNTHETIC dunning history, maximum 366-day range. Live integration unverified."""
            request = BalanceRequest(contract_account=contract_account)
            return await service.run(
                identity(),
                request,
                "get_dunning_history",
                lambda grant: dunning.history(grant, from_date, to_date, limit),
            )

        @server.tool(annotations=annotations)
        async def get_dunning_items(
            contract_account: Identifier, limit: Limit = 20
        ) -> list[DunningItem]:
            """SYNTHETIC dunning item summaries. Live integration unverified."""
            request = BalanceRequest(contract_account=contract_account)
            return await service.run(
                identity(), request, "get_dunning_items", lambda grant: dunning.items(grant, limit)
            )

    elif live_balances:

        @server.tool(name="get_contract_account", annotations=annotations)
        async def live_account(
            contract_account: Identifier, business_partner: Identifier | None = None
        ) -> AccountDetails:
            """LIVE SAP: read account category and authorized BP/company relationships. BP is optional; consultant account-only calls resolve visible BPs within the configured company. Empty means no visible matching relationship, not proof the account does not exist. SAP master-data provider errors are preserved."""
            return await service.live_account(
                identity(),
                BalanceRequest(
                    contract_account=contract_account, business_partner=business_partner
                ),
            )

        @server.tool(name="get_fica_open_items", annotations=annotations)
        async def live_open_items(
            contract_account: Identifier,
            key_date: date,
            business_partner: Identifier | None = None,
            include_statistical: bool = False,
            limit: Limit = 20,
            fields: ItemFields | None = None,
        ) -> OpenItems:
            """LIVE SAP: read bounded open document items for an authorized account at YYYY-MM-DD. Optional fields selects returned item columns and requests SAP $select with mandatory validation keys. Use fields=["due_date","due_amount"] for due dates/amounts only. Omit fields for all default fields. Currency accompanies amounts. Signed credits retained. Reports truncation. Not payment history."""
            return await service.open_items(
                identity(),
                BalanceRequest(
                    contract_account=contract_account,
                    business_partner=business_partner,
                    key_date=key_date,
                    include_statistical=include_statistical,
                ),
                limit,
                fields,
            )

        @server.tool(name="get_fica_aging", annotations=annotations)
        async def live_aging(
            contract_account: Identifier,
            key_date: date,
            business_partner: Identifier | None = None,
            include_statistical: bool = False,
        ) -> Aging:
            """LIVE SAP: group signed open amounts by currency and days after net due date at YYYY-MM-DD: not overdue, 1-30, 31-60, 61-90, over 90. Due today is not overdue. This is calculated aging, not SAP due balance or payment history."""
            return await service.aging(
                identity(),
                BalanceRequest(
                    contract_account=contract_account,
                    business_partner=business_partner,
                    key_date=key_date,
                    include_statistical=include_statistical,
                ),
            )

        @server.tool(name="get_fica_open_balance", annotations=annotations)
        async def live_open_balance(
            contract_account: Identifier,
            key_date: date,
            business_partner: Identifier | None = None,
            include_statistical: bool = False,
        ) -> Balance:
            """LIVE SAP: sum signed open amounts by currency for an authorized account and explicit key date. Statistical items excluded by default; no fixture fallback."""
            return await service.balance(
                identity(),
                BalanceRequest(
                    contract_account=contract_account,
                    business_partner=business_partner,
                    key_date=key_date,
                    include_statistical=include_statistical,
                ),
            )

        @server.tool(name="get_fica_due_balance", annotations=annotations)
        async def live_due_balance(
            contract_account: Identifier,
            key_date: date,
            business_partner: Identifier | None = None,
            include_statistical: bool = False,
        ) -> Balance:
            """LIVE SAP: sum SAP due amounts by currency, distinct from open amounts, after account authorization. Explicit key date required; statistical items excluded by default."""
            return await service.balance(
                identity(),
                BalanceRequest(
                    contract_account=contract_account,
                    business_partner=business_partner,
                    key_date=key_date,
                    include_statistical=include_statistical,
                ),
                due=True,
            )

        @server.tool(name="get_fica_balance_breakdown", annotations=annotations)
        async def live_balance_breakdown(
            contract_account: Identifier,
            key_date: date,
            limit: Limit = 20,
            business_partner: Identifier | None = None,
            include_statistical: bool = False,
        ) -> Breakdown:
            """LIVE SAP: bounded document-item breakdown from RetrieveAccountBalance. Reports truncation; explicit date and account authorization required. Statistical items excluded by default."""
            return await service.breakdown(
                identity(),
                BalanceRequest(
                    contract_account=contract_account,
                    business_partner=business_partner,
                    key_date=key_date,
                    include_statistical=include_statistical,
                ),
                limit,
            )

    async def live(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "status": "alive",
                "data_source": "live_sap"
                if live_balances
                else "synthetic"
                if settings.profile == "mock"
                else "disabled",
            }
        )

    async def ready(request: Request) -> JSONResponse:
        ready = (settings.profile == "mock" and settings.entitlement_file is not None) or (
            live_balances
            and isinstance(service.adapter, LiveBalanceAdapter)
            and service.adapter.binding is not None
        )
        return JSONResponse(
            {"status": "ready" if ready else "capabilities_disabled"},
            status_code=200 if ready else 503,
        )

    server.custom_route("/health/live", methods=["GET"])(live)
    server.custom_route("/health/ready", methods=["GET"])(ready)
    if live_balances:
        from sap_fica_mcp.mcp.read_tools import register_read_tools

        register_read_tools(server, service, identity)
        from sap_fica_mcp.mcp.business_partner_tools import register_business_partner_tools

        register_business_partner_tools(server, service, identity)
    return server
