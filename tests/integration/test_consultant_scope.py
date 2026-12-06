import argparse
import re

import httpx
import pytest

from sap_fica_mcp.clients.connection import connected
from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.clients.live import LocalConsultantPolicy, policy_for_args
from sap_fica_mcp.domain.errors import AccountAccessDenied
from sap_fica_mcp.security.authorization import Identity
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.odata import ODataV4
from tests.helpers import asynchronous
from tests.integration.test_live_balance import XML, local, rows


@pytest.mark.parametrize(
    "identity,account,bp",
    [
        (Identity(subject="other", tenant="demo"), "123", "456"),
        (Identity(subject="demo", tenant="other"), "123", "456"),
        (Identity(subject="demo", tenant="demo"), "123", None),
        (Identity(subject="demo", tenant="demo"), "123'", "456"),
        (Identity(subject="demo", tenant="demo"), "123", "12345678901"),
    ],
)
@asynchronous
async def test_consultant_identity_and_explicit_bp_required(identity, account, bp):
    with pytest.raises(AccountAccessDenied):
        await LocalConsultantPolicy("1000").require(identity, account, bp)


def test_customer_cannot_enable_all_accounts():
    with pytest.raises(ValueError):
        policy_for_args(
            argparse.Namespace(
                all_accounts=True,
                role="CUSTOMER",
                account=None,
                business_partner=None,
                company="1000",
            )
        )


@asynchronous
async def test_multiple_accounts_through_same_mcp_session_and_response_scope():
    calls = []
    wrong_company = False

    def respond(request):
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        calls.append(request)
        account = re.search(r"ContractAccount\('([0-9]+)'\)", request.url.path)[1]
        bp = re.search(r"BusinessPartner='([0-9]+)'", request.url.path)[1]
        payload = rows()
        for row in payload["value"]:
            row.update(
                ContractAccount=account,
                BusinessPartner=bp,
                CompanyCode="9999" if wrong_company else "1000",
            )
        return httpx.Response(200, json=payload)

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        async with demo_app(adapter, local(), policy=LocalConsultantPolicy("1000")) as (app, token):
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    for account, bp in [("20000140", "1000586"), ("20000141", "1000587")]:
                        args = dict(
                            contract_account=account, business_partner=bp, key_date="2026-11-11"
                        )
                        result = await session.call_tool("get_fica_open_balance", args)
                        assert not result.isError
                        assert result.structuredContent["contract_account"] == account
                        assert result.structuredContent["business_partner"] == bp
                    assert len(calls) == 2
                    assert (
                        await session.call_tool(
                            "get_fica_open_balance",
                            dict(contract_account="123", key_date="2026-11-11"),
                        )
                    ).isError
                    assert len(calls) == 2
                    wrong_company = True
                    assert (await session.call_tool("get_fica_open_balance", args)).isError
    finally:
        await sap.close()


@asynchronous
async def test_missing_bp_reports_safe_reason_before_sap(caplog):
    import logging
    from sap_fica_mcp.domain.models import BalanceRequest
    from sap_fica_mcp.domain.service import Service

    class NeverSAP:
        async def account_details(self, *args):
            pytest.fail("SAP accessed before required BP validation")

    caplog.set_level(logging.INFO, logger="fica.audit")
    service = Service(NeverSAP(), LocalConsultantPolicy("1000"))
    with pytest.raises(AccountAccessDenied) as error:
        await service.live_account(
            Identity(subject="demo", tenant="demo"), BalanceRequest(contract_account="20000140")
        )
    assert error.value.diagnostics == {"reason": "partner_resolution_unavailable"}
    assert '"reason": "partner_resolution_unavailable"' in caplog.text
    assert "20000140" not in caplog.text


def test_audit_never_logs_arbitrary_reason(caplog):
    import logging
    from sap_fica_mcp.security.audit import audit

    caplog.set_level(logging.INFO, logger="fica.audit")
    audit(
        Identity(subject="demo", tenant="demo"),
        "20000140",
        "test",
        "error",
        "test-id",
        "private backend content",
    )
    assert "private backend content" not in caplog.text


@pytest.mark.parametrize("partner_count", [0, 1, 2])
@asynchronous
async def test_account_only_requests_resolve_sap_partners(partner_count):
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        if request.url.path.endswith("ContractAccountPartner"):
            assert "ContractAccount eq '20000140'" in request.url.params["$filter"]
            assert "CAStandardCompanyCode eq '1000'" in request.url.params["$filter"]
            return httpx.Response(
                200,
                json={
                    "value": [
                        dict(
                            ContractAccount="20000140",
                            BusinessPartner=str(1000586 + i),
                            CAStandardCompanyCode="1000",
                            ContractAccountName="Test",
                        )
                        for i in range(partner_count)
                    ]
                },
            )
        if request.url.path.endswith("ContractAccount"):
            return httpx.Response(
                200,
                json={"value": [dict(ContractAccount="20000140", ContractAccountCategory="01")]},
            )
        assert "BusinessPartner='1000586'" in request.url.path
        return httpx.Response(200, json=rows())

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        policy = LocalConsultantPolicy("1000", adapter.resolve_business_partners)
        async with demo_app(adapter, local(), policy=policy) as (app, token):
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    account = await session.call_tool(
                        "get_contract_account", {"contract_account": "20000140"}
                    )
                    if partner_count == 0:
                        assert account.isError
                        assert "no_visible_account_relationship" in str(account.content)
                    else:
                        assert not account.isError
                        assert len(account.structuredContent["partners"]) == partner_count
                    balance = await session.call_tool(
                        "get_fica_open_balance",
                        {"contract_account": "20000140", "key_date": "2026-11-11"},
                    )
                    if partner_count == 1:
                        assert not balance.isError
                        assert balance.structuredContent["balances"][0]["amount"] == "10"
                    else:
                        assert balance.isError
                        reason = (
                            "multiple_business_partners_select_one"
                            if partner_count == 2
                            else "no_visible_account_relationship"
                        )
                        assert reason in str(balance.content)
                        assert not any("RetrieveAccountBalance" in r.url.path for r in calls)
    finally:
        await sap.close()


@asynchronous
async def test_partner_resolution_scope_and_rate_limit():
    from sap_fica_mcp.domain.models import BalanceRequest
    from sap_fica_mcp.domain.service import Service
    from sap_fica_mcp.domain.errors import SAPRateLimited

    requests = []

    async def resolve(account, company):
        requests.append((account, company))
        return frozenset({"1000586"})

    policy = LocalConsultantPolicy("1000", resolve)
    with pytest.raises(AccountAccessDenied):
        await policy.require(Identity(subject="other", tenant="demo"), "20000140")
    assert not requests
    service = Service(None, policy, rate=0)
    with pytest.raises(SAPRateLimited):
        await service.live_account(
            Identity(subject="demo", tenant="demo"), BalanceRequest(contract_account="20000140")
        )
    assert not requests
