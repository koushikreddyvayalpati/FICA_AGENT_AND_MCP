import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from sap_fica_mcp.settings import Settings
from sap_fica_mcp.mcp.server import create_server
from sap_fica_mcp.security.authentication import JWTVerifier
from sap_fica_mcp.security.authorization import Policy
from sap_fica_mcp.domain.service import Service
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
from tests.helpers import asynchronous, Entitlements
from tests.security.test_auth import token, JWK


@asynchronous
async def test_real_streamable_http_client():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [JWK]}))
    ) as jwks:
        server = create_server(
            Settings(),
            Service(MockContractAccounts(), Policy(Entitlements())),
            JWTVerifier(Settings(), jwks),
        )
        app = server.streamable_http_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://localhost:8000",
                headers={"Authorization": "Bearer " + token()},
            ) as client:
                async with streamable_http_client(
                    "http://localhost:8000/mcp", http_client=client
                ) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        result = await session.list_tools()
                        assert len(result.tools) == 6
                        assert all(t.annotations.readOnlyHint for t in result.tools)
                        call = await session.call_tool(
                            "get_fica_open_balance", {"contract_account": "20000140"}
                        )
                        assert not call.isError
                        assert call.structuredContent["balances"][0]["amount"] == "226.00"
                        for name, arguments in [
                            ("get_contract_account", {"contract_account": "20000140"}),
                            (
                                "get_fica_due_balance",
                                {"contract_account": "20000140", "key_date": "2026-01-31"},
                            ),
                            (
                                "get_fica_balance_breakdown",
                                {"contract_account": "20000140", "limit": 2},
                            ),
                            (
                                "get_dunning_history",
                                {
                                    "contract_account": "20000140",
                                    "from_date": "2026-01-01",
                                    "to_date": "2026-02-01",
                                    "limit": 2,
                                },
                            ),
                            ("get_dunning_items", {"contract_account": "20000140", "limit": 2}),
                        ]:
                            assert not (await session.call_tool(name, arguments)).isError
                        denied = await session.call_tool(
                            "get_fica_open_balance", {"contract_account": "999"}
                        )
                        assert denied.isError
                        invalid = await session.call_tool(
                            "get_fica_open_balance", {"contract_account": "1' or 1 eq 1"}
                        )
                        assert invalid.isError
                        assert (await session.call_tool("PayByPaymentCard", {})).isError


@asynchronous
async def test_network_auth_and_production_registration():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"keys": [JWK]}))
    ) as jwks:
        settings = Settings(
            profile="production",
            oauth_audience="https://fica.example/mcp",
            allowed_origins=["https://fica.example"],
        )
        server = create_server(
            settings,
            Service(MockContractAccounts(), Policy(Entitlements())),
            JWTVerifier(settings, jwks),
        )
        assert await server.list_tools() == []
        app = server.streamable_http_app()
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://localhost:8000"
            ) as client:
                for headers in [{}, {"Authorization": "Bearer invalid"}]:
                    response = await client.post("/mcp", headers=headers, json={})
                    assert response.status_code == 401
