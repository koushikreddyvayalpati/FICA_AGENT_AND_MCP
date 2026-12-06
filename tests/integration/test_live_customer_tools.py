"""Mock SAP HTTP responses exercise new live tools; not live business validation."""

import httpx
import pytest

from sap_fica_mcp.clients.connection import connected
from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.clients.live import LocalEntitlements
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.odata import ODataV4
from tests.helpers import asynchronous
from tests.integration.test_live_balance import GRANT, XML, local, rows


@pytest.mark.parametrize("role", ["CUSTOMER", "FICA_CONSULTANT"])
@asynchronous
async def test_scoped_master_open_items_and_aging_through_mcp(role):
    calls = []

    def respond(request):
        calls.append(request)
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        if request.url.path.endswith("ContractAccountPartner"):
            assert "CAStandardCompanyCode eq '1000'" in request.url.params["$filter"]
            assert "BusinessPartner eq '1000586'" in request.url.params["$filter"]
            return httpx.Response(
                200,
                json={
                    "value": [
                        {
                            "ContractAccount": "20000140",
                            "BusinessPartner": "1000586",
                            "CAStandardCompanyCode": "1000",
                            "ContractAccountName": "Test account",
                        }
                    ]
                },
            )
        if request.url.path.endswith("ContractAccount"):
            return httpx.Response(
                200,
                json={"value": [{"ContractAccount": "20000140", "ContractAccountCategory": "01"}]},
            )
        payload = rows()
        payload["value"][0]["CANetDueDate"] = "2026-11-11"
        payload["value"][1]["CANetDueDate"] = "2026-10-12"
        return httpx.Response(200, json=payload)

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        async with demo_app(
            adapter, local(), LocalEntitlements(GRANT.model_copy(update={"role": role}))
        ) as (app, token):
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 5, transport=httpx.ASGITransport(app=app)
                ) as (session, _):
                    account = await session.call_tool(
                        "get_contract_account", {"contract_account": "20000140"}
                    )
                    assert not account.isError
                    assert account.structuredContent["category"] == "01"
                    args = {
                        "contract_account": "20000140",
                        "key_date": "2026-11-11",
                        "include_statistical": True,
                    }
                    items = await session.call_tool("get_fica_open_items", {**args, "limit": 1})
                    assert not items.isError
                    assert items.structuredContent["truncated"] is True
                    assert items.structuredContent["total_item_count"] == 2
                    aged = await session.call_tool("get_fica_aging", args)
                    assert not aged.isError
                    assert [
                        (b["bucket"], b["amount"]) for b in aged.structuredContent["buckets"]
                    ] == [("not_overdue", "10"), ("1_30", "11")]
                    ordinary = await session.call_tool(
                        "get_fica_aging", {**args, "include_statistical": False}
                    )
                    assert len(ordinary.structuredContent["buckets"]) == 1
                    before = len(calls)
                    for tool in ("get_contract_account", "get_fica_open_items", "get_fica_aging"):
                        denied = (
                            {"contract_account": "999"}
                            if tool == "get_contract_account"
                            else {**args, "contract_account": "999"}
                        )
                        assert (await session.call_tool(tool, denied)).isError
                    assert len(calls) == before
    finally:
        await sap.close()


@pytest.mark.parametrize("case", ["empty", "scope", "duplicate", "provider"])
@asynchronous
async def test_master_data_does_not_fabricate_or_leak(case):
    from sap_fica_mcp.domain.models import BalanceRequest
    from sap_fica_mcp.domain.errors import (
        AccountAccessDenied,
        SAPDataValidationError,
        SAPBusinessError,
    )

    def respond(request):
        if request.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        if case == "provider":
            return httpx.Response(404, json={"error": {"code": "/IWBEP/CM_V4S_RUN/000"}})
        row = {
            "ContractAccount": "20000140",
            "BusinessPartner": "999" if case == "scope" else "1000586",
            "CAStandardCompanyCode": "1000",
            "ContractAccountName": "Test",
        }
        return httpx.Response(
            200,
            json={"value": [] if case == "empty" else [row, row] if case == "duplicate" else [row]},
        )

    sap = SAPClient(local(), httpx.MockTransport(respond))
    try:
        adapter = LiveBalanceAdapter(ODataV4(sap))
        await adapter.initialize()
        request = BalanceRequest(contract_account="20000140")
        if case == "empty":
            result = await adapter.account_details(request, GRANT)
            assert result.record_status == "no_records"
            assert result.partners == []
        else:
            with pytest.raises(
                {
                    "scope": AccountAccessDenied,
                    "duplicate": SAPDataValidationError,
                    "provider": SAPBusinessError,
                }[case]
            ):
                await adapter.account_details(request, GRANT)
    finally:
        await sap.close()


@asynchronous
async def test_aging_boundaries_signed_credit_and_currency_separation():
    from datetime import date, timedelta
    from decimal import Decimal
    from sap_fica_mcp.domain.models import BalanceRequest
    from sap_fica_mcp.domain.service import Service
    from sap_fica_mcp.sap.normalization import balance_item
    from sap_fica_mcp.security.authorization import Identity, Policy

    key_date = date(2026, 11, 11)
    items = []
    for i, days in enumerate([-1, 0, 1, 30, 31, 60, 61, 90, 91]):
        row = rows()["value"][0].copy()
        row.update(
            CADocumentNumber=str(i + 1),
            CANetDueDate=(key_date - timedelta(days=days)).isoformat(),
            OpenAmountInTransCrcy=Decimal("-1") if days == 91 else Decimal("1"),
            TransactionCurrency="EUR" if days == 91 else "USD",
        )
        items.append(balance_item(row, company_code="1000"))

    class Adapter:
        source = "Synthetic boundary test"

        async def balance_items(self, request, grant):
            return items

    service = Service(Adapter(), Policy(LocalEntitlements(GRANT)))
    result = await service.aging(
        Identity(subject="demo", tenant="demo"),
        BalanceRequest(contract_account="20000140", key_date=key_date),
    )
    assert [(b.bucket, b.currency, b.amount, b.item_count) for b in result.buckets] == [
        ("not_overdue", "USD", Decimal(2), 2),
        ("1_30", "USD", Decimal(2), 2),
        ("31_60", "USD", Decimal(2), 2),
        ("61_90", "USD", Decimal(2), 2),
        ("over_90", "EUR", Decimal(-1), 1),
    ]
