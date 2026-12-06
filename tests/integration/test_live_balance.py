"""Real MCP pipeline with simulated SAP transport; these are not live SAP results."""

import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from sap_fica_mcp.clients.connection import connected
from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.clients.live import LocalEntitlements
from sap_fica_mcp.domain.errors import UnsupportedOperation
from sap_fica_mcp.domain.models import BalanceRequest
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter, LiveBalanceBinding
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.sap.urls import CONTRACT, validate_path
from sap_fica_mcp.security.authorization import Grant
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous

XML = Path("tests/fixtures/contract.confirmed-signature.xml").read_bytes()
GRANT = Grant(
    subject="demo",
    tenant="demo",
    role="CUSTOMER",
    contract_account="20000140",
    business_partners={"1000586"},
    company_codes={"1000"},
)
REQUEST = BalanceRequest(
    contract_account="20000140",
    business_partner="1000586",
    key_date=date(2026, 11, 11),
    include_statistical=True,
)


def local():
    return Settings(
        _env_file=None,
        profile="local",
        sap_live_enabled=True,
        sap_client_cert_path="test-only-client.crt",
        sap_client_key_path="test-only-client.key",
        sap_ca_bundle_path="test-only-ca.pem",
    )


def rows():
    # Synthetic data deliberately differs from the historical 226 live response.
    result = json.loads(Path("tests/fixtures/balance.json").read_text())
    result["value"] = result["value"][:2]
    for i, row in enumerate(result["value"]):
        row.update(
            CompanyCode="1000",
            OpenAmountInTransCrcy=str(10 + i),
            DueAmountInTransCrcy=str(2 + i),
            CAStatisticalItemCode="R" if i else "",
        )
    return result


def test_confirmed_signature_and_complete_path():
    binding = LiveBalanceBinding(XML)
    path = binding.path(REQUEST, GRANT)
    validate_path(path)
    assert path.startswith(CONTRACT + "ContractAccount('20000140')/")
    assert "DocOpenItemReconstructionDate=2026-11-11" in path
    assert "CAContract=''" in path
    assert "StatisticalDocItemsAreSelected=true" in path
    assert "FromClearingDate=0001-01-01,ToClearingDate=9999-12-31" in path
    for bad in (
        path.replace("ClearedDocItemsAreSelected=false", "ClearedDocItemsAreSelected=true"),
        path.replace("CompanyCode='1000'", "CompanyCode='x'"),
        path + "/Pay",
    ):
        with pytest.raises(UnsupportedOperation):
            validate_path(bad)


@pytest.mark.parametrize(
    "old,new",
    [
        (b'Name="CAContract"', b'Name="Unknown"'),
        (b'Alias="SAP__self"', b'Alias="Other"'),
        (b'IsBound="true"', b'IsBound="false"'),
        (b"Edm.Date", b"Edm.DateTimeOffset"),
        (
            b"Collection(com.sap.gateway.srvd_a2x.api_contractaccount.v0001.ContractAccountRetrieveAccountBalanceResult_Type)",
            b"Edm.String",
        ),
    ],
)
def test_drift_rejected(old, new):
    with pytest.raises(UnsupportedOperation):
        LiveBalanceBinding(XML.replace(old, new))


@asynchronous
async def test_three_tools_use_sap_transport_authorization_and_selections():
    calls = []

    def respond(request):
        calls.append(request)
        assert request.method == "GET"
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        assert "BusinessPartner='1000586'" in request.url.path
        assert "CompanyCode='1000'" in request.url.path
        assert request.url.params["sap-client"] == "100"
        assert request.headers["X-Correlation-ID"]
        return httpx.Response(200, json=rows())

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        async with demo_app(adapter, local(), LocalEntitlements(GRANT)) as (app, token):
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    tools = (await session.list_tools()).tools
                    assert {t.name for t in tools} == {
                        "get_contract_account",
                        "get_fica_open_items",
                        "get_fica_aging",
                        "get_fica_open_balance",
                        "get_fica_due_balance",
                        "get_fica_balance_breakdown",
                    }
                    assert all("LIVE SAP" in t.description for t in tools)
                    args = {
                        "contract_account": "20000140",
                        "key_date": "2026-11-11",
                        "include_statistical": True,
                    }
                    opened = await session.call_tool("get_fica_open_balance", args)
                    assert not opened.isError
                    assert opened.structuredContent["balances"][0]["amount"] == "21"
                    assert "SYNTHETIC" not in opened.structuredContent["calculation_source"]
                    due = await session.call_tool("get_fica_due_balance", args)
                    assert due.structuredContent["balances"][0]["amount"] == "5"
                    breakdown = await session.call_tool(
                        "get_fica_balance_breakdown", {**args, "limit": 1}
                    )
                    assert breakdown.structuredContent["truncated"]
                    assert breakdown.structuredContent["total_item_count"] == 2
                    ordinary = await session.call_tool(
                        "get_fica_open_balance", {**args, "include_statistical": False}
                    )
                    assert ordinary.structuredContent["balances"][0]["amount"] == "10"
                    assert "StatisticalDocItemsAreSelected=false" in calls[-1].url.path
                    count = len(calls)
                    assert (
                        await session.call_tool(
                            "get_fica_open_balance", {**args, "contract_account": "999"}
                        )
                    ).isError
                    assert len(calls) == count
                    assert (
                        await session.call_tool(
                            "get_fica_open_balance", {"contract_account": "20000140"}
                        )
                    ).isError
                    assert len(calls) == count
                    assert (await session.call_tool("get_dunning_history", args)).isError
    finally:
        await sap.close()


@pytest.mark.parametrize(
    "kind",
    [
        "unauthorized_company",
        "unauthorized_bp",
        "missing_company",
        "403",
        "404",
        "timeout",
        "empty",
    ],
)
@asynchronous
async def test_live_failures_never_fallback(kind):
    def respond(request):
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        if kind == "timeout":
            raise httpx.ReadTimeout("secret")
        if kind in ("403", "404"):
            return httpx.Response(
                int(kind),
                json={
                    "error": {
                        "code": ">3/059",
                        "message": "DO_NOT_LEAK",
                        "innererror": {"ErrorDetails": {"@SAP__common.TransactionId": "A" * 32}},
                    }
                },
            )
        payload = rows()
        if kind == "empty":
            payload["value"] = []
        elif kind == "missing_company":
            del payload["value"][0]["CompanyCode"]
        elif kind == "unauthorized_company":
            payload["value"][0]["CompanyCode"] = "9999"
        else:
            payload["value"][0]["BusinessPartner"] = "999"
        return httpx.Response(200, json=payload)

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        async with demo_app(adapter, local(), LocalEntitlements(GRANT)) as (app, token):
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    result = await session.call_tool(
                        "get_fica_open_balance",
                        {"contract_account": "20000140", "key_date": "2026-11-11"},
                    )
                    if kind == "empty":
                        assert not result.isError
                        assert result.structuredContent["record_status"] == "no_records"
                        assert result.structuredContent["balances"] == []
                    else:
                        assert result.isError
                        text = str(result.content)
                        assert "226" not in text and "DO_NOT_LEAK" not in text
                        if kind in ("403", "404"):
                            assert ">3/059" in text and "A" * 32 in text
    finally:
        await sap.close()


@pytest.mark.parametrize(
    "changes",
    [
        {"oauth_audience": "http://example.com:8000/mcp"},
        {"allowed_hosts": ["example.com"]},
        {"allowed_origins": ["http://example.com"]},
        {"oauth_audience": "http://localhost:9999/mcp"},
    ],
)
def test_local_profile_remains_loopback(changes):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        Settings(_env_file=None, profile="local", **changes)


@asynchronous
async def test_local_startup_failure_closes_client_and_removes_token(monkeypatch, tmp_path):
    import argparse
    from sap_fica_mcp.clients import live

    monkeypatch.chdir(tmp_path)
    token = tmp_path / ".local/mcp-live.token"
    token.parent.mkdir()
    token.write_text("stale")
    sap = SAPClient(
        local(), httpx.MockTransport(lambda r: httpx.Response(200, content=b"<invalid/>"))
    )
    monkeypatch.setattr(live, "local_settings", local)
    monkeypatch.setattr(live, "SAPClient", lambda settings: sap)
    from sap_fica_mcp.domain.errors import SAPDataValidationError

    with pytest.raises(SAPDataValidationError):
        await live.serve(
            argparse.Namespace(account="20000140", business_partner="1000586", company="1000")
        )
    assert sap.client.is_closed
    assert not token.exists()


@asynchronous
async def test_existing_server_lifespan_closes_clients_on_bad_metadata(monkeypatch):
    from sap_fica_mcp import main
    from sap_fica_mcp.domain.errors import SAPDataValidationError

    sap = SAPClient(
        local(), httpx.MockTransport(lambda r: httpx.Response(200, content=b"<invalid/>"))
    )
    monkeypatch.setattr(main, "Settings", local)
    monkeypatch.setattr(main, "SAPClient", lambda settings: sap)
    clients = []
    original = httpx.AsyncClient

    def capture(**kwargs):
        client = original(**kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(main.httpx, "AsyncClient", capture)
    app = main.create_app()
    with pytest.raises(SAPDataValidationError):
        async with app.router.lifespan_context(app):
            pytest.fail("Invalid metadata must prevent startup")
    assert sap.client.is_closed
    assert clients and all(client.is_closed for client in clients)
