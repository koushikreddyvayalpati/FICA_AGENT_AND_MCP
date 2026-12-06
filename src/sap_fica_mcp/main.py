from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
import uvicorn
from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware

from sap_fica_mcp.domain.service import Service
from sap_fica_mcp.mcp.server import create_server
from sap_fica_mcp.observability.telemetry import configure
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts, UnverifiedContractAccounts
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.security.authentication import JWTVerifier
from sap_fica_mcp.security.authorization import FileEntitlements, Policy
from sap_fica_mcp.security.transport import RequestLimits
from sap_fica_mcp.settings import Settings


def create_app() -> Starlette:
    settings = Settings()
    client = httpx.AsyncClient(timeout=5, trust_env=False, follow_redirects=False)
    verifier = JWTVerifier(settings, client)
    sap = SAPClient(settings) if settings.sap_live_enabled else None
    adapter = (
        LiveBalanceAdapter(ODataV4(sap))
        if sap is not None
        else MockContractAccounts()
        if settings.profile == "mock"
        else UnverifiedContractAccounts()
    )
    service = Service(
        adapter,
        Policy(FileEntitlements(settings.entitlement_file)),
        settings.requests_per_minute,
        settings.user_reads_per_minute if settings.profile == "production" else None,
    )
    server = create_server(settings, service, verifier)
    app = server.streamable_http_app()
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        try:
            if isinstance(adapter, LiveBalanceAdapter):
                await adapter.initialize()
                from sap_fica_mcp.mcp.read_tools import register_read_tools
                from sap_fica_mcp.mcp.server import identity

                register_read_tools(server, service, identity)
                from sap_fica_mcp.mcp.business_partner_tools import register_business_partner_tools

                register_business_partner_tools(server, service, identity)
            async with original(app):
                yield
        finally:
            await client.aclose()
            if sap is not None:
                await sap.close()

    app.router.lifespan_context = lifespan
    app.add_middleware(RequestLimits)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
    configure()
    return app


def main() -> None:
    uvicorn.run(
        "sap_fica_mcp.main:create_app",
        factory=True,
        host="127.0.0.1",
        port=8000,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
