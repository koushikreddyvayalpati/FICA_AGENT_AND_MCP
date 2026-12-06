"""Full offline OAuth/MCP demonstration. Ephemeral key; no listening socket or SAP calls."""

import asyncio
import json
import time
from decimal import Decimal
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sap_fica_mcp.settings import Settings
from sap_fica_mcp.observability.telemetry import configure
from sap_fica_mcp.security.authentication import JWTVerifier
from sap_fica_mcp.security.authorization import Grant, Identity, Policy
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
from sap_fica_mcp.domain.service import Service
from sap_fica_mcp.mcp.server import create_server


class DemoEntitlements:
    async def resolve(self, identity: Identity, account: str) -> Grant | None:
        if identity != Identity(subject="demo", tenant="demo") or account != "20000140":
            return None
        return Grant(
            subject="demo",
            tenant="demo",
            role="CUSTOMER",
            contract_account=account,
            business_partners=frozenset({"1000586"}),
            company_codes=frozenset({"1000"}),
        )


async def main() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    jwk = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())), "kid": "ephemeral"}
    settings = Settings(_env_file=None, profile="mock", sap_live_enabled=False)
    now = int(time.time())
    token = jwt.encode(
        dict(
            iss=settings.oauth_issuer,
            aud=settings.oauth_audience,
            sub="demo",
            tenant_id="demo",
            scope="fica.read",
            exp=now + 300,
            nbf=now,
            iat=now,
        ),
        key,
        algorithm="RS256",
        headers={"kid": "ephemeral"},
    )
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={"keys": [jwk]}))
    ) as jwks:
        service = Service(MockContractAccounts(), Policy(DemoEntitlements()))
        server = create_server(settings, service, JWTVerifier(settings, jwks))
        configure()
        app = server.streamable_http_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), headers={"Authorization": "Bearer " + token}
            ) as client:
                async with streamable_http_client(
                    "http://localhost:8000/mcp", http_client=client
                ) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        print(
                            "Tools:", ", ".join(t.name for t in (await session.list_tools()).tools)
                        )
                        result = await session.call_tool(
                            "get_fica_open_balance", {"contract_account": "20000140"}
                        )
                        if result.isError or result.structuredContent is None:
                            raise RuntimeError("Demo failed")
                        assert Decimal(
                            result.structuredContent["balances"][0]["amount"]
                        ) == Decimal("226.00")
                        print(json.dumps(result.structuredContent, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
