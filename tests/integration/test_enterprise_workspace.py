"""Synthetic SSO and SAP transport checks for the production workspace entry point."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest

from sap_fica_mcp.clients import ui
from sap_fica_mcp.domain.errors import IncompleteResultError
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceBinding
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.security.authentication import JWTVerifier
from tests.helpers import asynchronous
from tests.integration.test_live_balance import GRANT, REQUEST, XML, local
from tests.security.test_auth import JWK, token

AUDIENCE = "https://mcp.staging.example/mcp"
ORIGIN = "https://assistant.staging.example"
BODY = {"messages": [{"role": "user", "content": "Show balances for CA 20000140"}]}


@asynchronous
async def test_workspace_identity_and_admission_under_burst(monkeypatch):
    for key, value in {
        "PROFILE": "production",
        "OAUTH_AUDIENCE": AUDIENCE,
        "ALLOWED_HOSTS": '["assistant.staging.example"]',
        "ALLOWED_ORIGINS": json.dumps([ORIGIN]),
        "MCP_URL": AUDIENCE,
        "MCP_MODEL": "staging-model",
        "MCP_APPROVED_TOOLS": "get_fica_open_balance",
    }.items():
        monkeypatch.setenv(key, value)
    app = ui.create_production_app()
    active = peak = 0
    started = asyncio.Event()
    release = asyncio.Event()

    @asynccontextmanager
    async def mock_session(url, delegated_token):
        assert url == AUDIENCE
        yield delegated_token

    async def mock_request(state, *, open_session):
        nonlocal active, peak
        assert set(state) == {"messages"}
        async with open_session() as delegated_token:
            active += 1
            peak = max(peak, active)
            if active == 12:
                started.set()
            try:
                await release.wait()
                identity = await app.state.verifier.verify_token(delegated_token)
                return {"response": identity.identity.subject, "presentation": {}}
            finally:
                active -= 1

    monkeypatch.setattr(ui, "live_request", mock_request)
    monkeypatch.setattr(ui, "user_session", mock_session)
    async with (
        httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"keys": [JWK]}))
        ) as jwks,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client,
    ):
        app.state.verifier = JWTVerifier(app.state.production_settings, jwks)

        async def ask(subject, **claims):
            auth = token(aud=claims.pop("aud", AUDIENCE), sub=subject, **claims)
            return await client.post(
                "/api/chat",
                json=BODY,
                headers={"Origin": ORIGIN, "Authorization": "Bearer " + auth},
            )

        assert (
            await client.post("/api/chat", json=BODY, headers={"Origin": ORIGIN})
        ).status_code == 401
        assert (await ask("wrong-audience", aud="https://other.example/mcp")).status_code == 401
        assert (await ask("no-scope", scope="other.read")).status_code == 401
        assert (
            await client.post("/api/chat", json=BODY, headers={"Origin": "https://other.example"})
        ).status_code == 403
        assert (await client.post("/api/cancel", json={})).status_code == 404

        # Two requests for one identity exhaust its share without taking every slot.
        workers = [asyncio.create_task(ask("employee-a")) for _ in range(2)]
        for _ in range(100):
            if active == 2:
                break
            await asyncio.sleep(0.001)
        assert active == 2
        assert "assistant is busy" in (await ask("employee-a")).text
        subjects = [f"employee-{i}" for i in range(10)]
        workers.extend(asyncio.create_task(ask(subject)) for subject in subjects)
        try:
            await asyncio.wait_for(started.wait(), timeout=5)
            overflow = await asyncio.gather(*(ask(f"burst-{i}") for i in range(90)))
            assert all("assistant is busy" in response.text for response in overflow)
        finally:
            release.set()
            responses = await asyncio.gather(*workers)

        assert peak == 12
        assert app.state.admission.active == 0 and not app.state.admission.users
        for response, subject in zip(responses, ["employee-a"] * 2 + subjects, strict=True):
            event = json.loads(response.text.removeprefix("data: "))
            assert event["response"] == subject


@asynchronous
async def test_sap_collection_byte_limit_fails_closed_across_pages():
    calls = 0

    def respond(_request):
        nonlocal calls
        calls += 1
        data = {"value": [{"description": "x" * 650}]}
        if calls == 1:
            data["@odata.nextLink"] = "?sap-client=100&%24skiptoken=next"
        return httpx.Response(200, json=data)

    settings = local().model_copy(update={"max_collection_bytes": 1024})
    client = SAPClient(settings, httpx.MockTransport(respond))
    try:
        path = LiveBalanceBinding(XML).path(REQUEST, GRANT)
        with pytest.raises(IncompleteResultError):
            await ODataV4(client).collection(path, {})
        assert calls == 2
    finally:
        await client.close()


@pytest.mark.parametrize("question", ["Reverse the payment", "Export all contract accounts"])
@asynchronous
async def test_workspace_write_and_bulk_intents_stop_before_mcp(question):
    from sap_fica_mcp.clients.studio import live_request

    def unexpected_connection():
        pytest.fail("Unsupported request reached MCP")

    result = await live_request(
        {"messages": [{"role": "user", "content": question}]},
        open_session=unexpected_connection,
    )
    assert result["answer"]["classification"] == "unsupported_operation"


@asynchronous
async def test_workspace_standard_balance_review_skips_the_model():
    from sap_fica_mcp.clients.agent import answer_question
    from tests.integration.test_multi_account import ACCOUNTS, consumer

    client = consumer()
    client.tools["get_fica_due_balance"] = SimpleNamespace(
        name="get_fica_due_balance", description="LIVE SAP: test", inputSchema={}
    )
    observed = []

    class NoModel:
        def bind_tools(self, schemas):
            pytest.fail("Exact workspace starter used the model")

    async def call(name, arguments):
        observed.append((name, arguments["contract_account"]))
        return {
            "source_tool": name,
            "status": "PASS",
            "grounded": True,
            "output": {
                "contract_account": arguments["contract_account"],
                "key_date": arguments["key_date"],
                "balances": [{"currency": "USD", "amount": "12.30"}],
            },
        }

    client.call = call
    await answer_question(
        client,
        NoModel(),
        f"Compare open and due balances for CA {ACCOUNTS[0]} as of 2026-11-13, excluding statistical items.",
        ACCOUNTS[0],
        set(client.tools),
        workspace_starters=True,
    )
    assert observed == [
        ("get_fica_open_balance", ACCOUNTS[0]),
        ("get_fica_due_balance", ACCOUNTS[0]),
    ]


@asynchronous
async def test_repair_planner_is_only_used_after_an_incomplete_plan():
    from sap_fica_mcp.clients.agent import answer_question
    from tests.integration.test_multi_account import ACCOUNTS, TOOL, Planner, call, consumer

    primary = Planner([[call(ACCOUNTS[0])]])
    repair = Planner([[call(ACCOUNTS[0]), call(ACCOUNTS[1])]])

    class RoutedModel:
        def bind_tools(self, schemas):
            return primary.bind_tools(schemas)

        def bind_repair_tools(self, schemas):
            return repair.bind_tools(schemas)

    client = consumer()
    result = await answer_question(
        client,
        RoutedModel(),
        "Compare account details for CA 20000140 and CA 20000141",
        ACCOUNTS,
        {TOOL},
    )
    assert result["status"] == "PASS"
    assert primary.count == repair.count == 1
    assert client.call.await_count == 2


@asynchronous
async def test_mcp_rate_limit_isolated_by_tenant_and_subject():
    from sap_fica_mcp.domain.errors import SAPRateLimited
    from sap_fica_mcp.domain.service import Service
    from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
    from sap_fica_mcp.security.authorization import FileEntitlements, Identity, Policy

    class RoleGrants(FileEntitlements):
        async def resolve(self, identity, account):
            return GRANT.model_copy(update={"tenant": identity.tenant, "subject": identity.subject})

    service = Service(MockContractAccounts(), Policy(RoleGrants(None)), rate=3, user_rate=1)
    request = REQUEST
    first = Identity(subject="employee", tenant="company-a")
    second = Identity(subject="employee", tenant="company-b")
    await service.account(first, request)
    with pytest.raises(SAPRateLimited):
        await service.account(first, request)
    await service.account(second, request)
