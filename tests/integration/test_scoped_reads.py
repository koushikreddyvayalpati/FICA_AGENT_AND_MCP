"""Supplied real CSDL + synthetic responses. Never contacts live SAP."""

import json
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

import httpx
import pytest

from sap_fica_mcp.clients.connection import connected
from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.clients.runner import Consumer
from sap_fica_mcp.domain.errors import (
    AccountAccessDenied,
    SAPDataValidationError,
    UnsupportedOperation,
)
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
from sap_fica_mcp.sap.odata import ODataV4
from sap_fica_mcp.sap.read_specs import FILES, SPECS
from sap_fica_mcp.sap.scoped_reads import ReadRequest, ScopedReadAdapters
from sap_fica_mcp.sap.urls import CONTRACT
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous
from tests.integration.test_live_balance import GRANT, XML

ROOTS = {
    service: f"/sap/opu/odata4/test/{service}/srvd_a2x/test/service/0001/" for service in FILES
}
CONTRACTS = json.loads(Path("src/sap_fica_mcp/sap/read_contracts.json").read_text())


def request():
    return ReadRequest(
        contract_account="20000140",
        business_partner="1000586",
        display_currency="USD",
        document_number="1000006",
        from_date=date(2026, 1, 1),
        to_date=date(2026, 12, 31),
    )


def row(name):
    result = {}
    for key, prop in CONTRACTS[name]["properties"].items():
        kind = prop["Type"]
        result[key] = {
            "Edm.String": "1",
            "Edm.Date": "2026-01-10",
            "Edm.Decimal": "-12.34",
            "Edm.Boolean": False,
            "Edm.Guid": "00000000-0000-0000-0000-000000000001",
        }[kind]
        if key in {"DisplayCurrency", "TransactionCurrency", "RefundCurrency", "PaymentCurrency"}:
            result[key] = "USD"
    result["BusinessPartner"] = "1000586"
    if "ContractAccount" in result:
        result["ContractAccount"] = "20000140"
    if "CompanyCode" in result:
        result["CompanyCode"] = "1000"
    if "CADocumentNumber" in result:
        result["CADocumentNumber"] = "1000006"
    return result


@asynccontextmanager
async def adapters(data=None, xml_mutation=None):
    seen = []

    def handler(req):
        seen.append(req)
        if req.url.path == CONTRACT + "$metadata":
            return httpx.Response(200, content=XML)
        service = next(s for s, root in ROOTS.items() if req.url.path.startswith(root))
        if req.url.path.endswith("$metadata"):
            xml = (Path("xmlmetadat") / FILES[service]).read_bytes()
            if xml_mutation:
                xml = xml_mutation(service, xml)
            return httpx.Response(200, content=xml)
        name = next(n for n, spec in SPECS.items() if spec.service == service)
        return httpx.Response(200, json=data(name, req) if data else {"value": [row(name)]})

    settings = Settings(
        _env_file=None,
        profile="local",
        sap_live_enabled=True,
        sap_client_cert_path="test",
        sap_client_key_path="test",
        sap_ca_bundle_path="test",
        sap_read_service_roots=ROOTS,
    )
    client = SAPClient(settings, httpx.MockTransport(handler))
    extension = ScopedReadAdapters(ODataV4(client))
    await extension.initialize()
    try:
        yield extension, seen, settings
    finally:
        await client.close()


@pytest.mark.parametrize("name", list(SPECS))
@asynchronous
async def test_exact_metadata_paths_filters_and_decimal_strings(name):
    grant = GRANT.model_copy(update={"account_wide_read": True, "business_partner_wide_read": True})
    async with adapters() as (extension, seen, _):
        assert set(extension.ready) == set(SPECS)
        result = await extension.read(name, request(), grant)
        assert result.record_status == "records" and result.amounts_aggregated is False
        assert result.records[0] == row(name)
        read = seen[-1]
        assert read.method == "GET"
        assert "BusinessPartner eq '1000586'" in read.url.params["$filter"]
        if SPECS[name].scope == "company":
            assert "CompanyCode eq '1000'" in read.url.params["$filter"]
        if SPECS[name].parameterized:
            assert read.url.path.endswith("(P_DisplayCurrency='USD')/Set")
        assert "SAP__Messages" not in read.url.params["$select"]
        for action in ("PayByPaymentCard", "WithdrawPayment", "Release", "Create", "Reverse"):
            with pytest.raises(UnsupportedOperation):
                await extension.odata.client.get(ROOTS[SPECS[name].service] + action, {})


@pytest.mark.parametrize("name", ["get_fica_creditworthiness", "get_fica_security_deposits"])
@asynchronous
async def test_broader_scope_needs_separate_trusted_grant(name):
    async with adapters() as (extension, seen, _):
        count = len(seen)
        with pytest.raises(AccountAccessDenied):
            await extension.read(name, request(), GRANT)
        assert len(seen) == count


@pytest.mark.parametrize(
    "key,value", [("ContractAccount", "999"), ("BusinessPartner", "999"), ("CompanyCode", "2000")]
)
@asynchronous
async def test_scope_response_mismatch_is_denied(key, value):
    def data(name, req):
        record = row(name)
        record[key] = value
        return {"value": [record]}

    async with adapters(data) as (extension, _, _):
        with pytest.raises(AccountAccessDenied):
            await extension.read("get_fica_payment_history", request(), GRANT)


@asynchronous
async def test_metadata_drift_disables_only_affected_service():
    def drift(service, xml):
        return (
            xml.replace(b'Name="AmountInDisplayCurrency"', b'Name="WrongAmount"')
            if service == "payments"
            else xml
        )

    async with adapters(xml_mutation=drift) as (extension, _seen, _):
        assert "get_fica_payment_history" not in extension.ready
        assert "get_dunning_history" in extension.ready
        assert extension.unavailable == {"payments": "UnsupportedOperation"}
        with pytest.raises(UnsupportedOperation):
            await extension.read("get_fica_payment_history", request(), GRANT)


@asynchronous
async def test_empty_is_not_zero_and_duplicate_keys_fail():
    async with adapters(lambda name, req: {"value": []}) as (extension, _, _):
        result = await extension.read("get_dunning_history", request(), GRANT)
        assert result.record_status == "no_records" and result.records == []
    async with adapters(lambda name, req: {"value": [row(name), row(name)]}) as (extension, _, _):
        with pytest.raises(SAPDataValidationError):
            await extension.read("get_dunning_history", request(), GRANT)


@asynchronous
async def test_bad_selection_and_unauthorized_scope_do_not_read():
    async with adapters() as (extension, seen, _):
        before = len(seen)
        for changes in ({"display_currency": None}, {"from_date": date(2027, 1, 1)}):
            with pytest.raises(SAPDataValidationError):
                await extension.read(
                    "get_fica_payment_history", request().model_copy(update=changes), GRANT
                )
        with pytest.raises(AccountAccessDenied):
            await extension.read(
                "get_fica_payment_history",
                request().model_copy(update={"contract_account": "999"}),
                GRANT,
            )
        assert len(seen) == before


@asynchronous
async def test_signed_mcp_discovery_and_read_registration():
    async with adapters() as (extension, _, settings):
        adapter = LiveBalanceAdapter(extension.odata)
        await adapter.initialize()
        async with demo_app(adapter=adapter, settings=settings) as (app, token):  # noqa: SIM117 -- dependent lifecycle contexts
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 10, transport=httpx.ASGITransport(app=app)
                ) as (session, init):
                    consumer = Consumer(session, init, "test-simulated-live")
                    await consumer.discover()
                    assert set(SPECS) <= consumer.tools.keys()
                    for name in SPECS:
                        assert consumer.approved(name)
                        assert consumer.tools[name].description.startswith("LIVE SAP:")
                    for name in (
                        "get_fica_payment_history",
                        "get_fica_invoice_items",
                        "get_fica_document_items",
                        "list_fica_documents",
                        "get_dunning_history",
                    ):
                        args = {"contract_account": "20000140"}
                        if SPECS[name].date_field:
                            args.update(from_date="2026-01-01", to_date="2026-12-31")
                        if SPECS[name].parameterized:
                            args["display_currency"] = "USD"
                        if name == "get_fica_document_items":
                            args["document_number"] = "1000006"
                        result = await consumer.call(name, args)
                        assert result["status"] == "PASS", result
                    deposit_denied = await consumer.call(
                        "get_fica_security_deposits",
                        {
                            "contract_account": "20000140",
                            "from_date": "2026-01-01",
                            "to_date": "2026-11-15",
                        },
                    )
                    assert deposit_denied["classification"] == "AccountAccessDenied"
                    assert deposit_denied["safe_reason"] == "account_wide_read_required"
                    denied = await consumer.call(
                        "get_fica_payment_history",
                        {
                            "contract_account": "999",
                            "display_currency": "USD",
                            "from_date": "2026-01-01",
                            "to_date": "2026-12-31",
                        },
                    )
                    assert denied["classification"] == "AccountAccessDenied"


def test_untrusted_root_rejected_and_no_default_extensions():
    assert Settings(_env_file=None).sap_read_service_roots == {}
    for root in ("https://evil.test/", "/sap/../admin/", ROOTS["payments"] + "?x=1"):
        with pytest.raises(ValueError):
            Settings(_env_file=None, sap_read_service_roots={"payments": root})


@asynchronous
async def test_pagination_and_truncation_are_explicit():
    def data(name, req):
        record = row(name)
        if "$skiptoken" in req.url.params:
            record["CADocumentContainerSqncNumber"] = "2"
            return {"value": [record]}
        return {
            "value": [record],
            "@odata.nextLink": str(req.url.copy_add_param("$skiptoken", "next")),
        }

    async with adapters(data) as (extension, _, _):
        result = await extension.read(
            "get_fica_payment_history", request().model_copy(update={"limit": 1}), GRANT
        )
        assert result.truncated and result.total_record_count == 2 and len(result.records) == 1
        assert result.amounts_aggregated is False


@pytest.mark.parametrize("change", ["currency", "amount", "missing", "changed_scope_link"])
@asynchronous
async def test_invalid_response_and_pagination_fail_closed(change):
    from sap_fica_mcp.domain.errors import IncompleteResultError

    def data(name, req):
        record = row(name)
        if change == "currency":
            record["DisplayCurrency"] = "EUR"
        if change == "amount":
            record["AmountInDisplayCurrency"] = "NaN"
        if change == "missing":
            record.pop("AmountInDisplayCurrency")
        if change == "changed_scope_link":
            return {
                "value": [record],
                "@odata.nextLink": str(
                    req.url.copy_set_param("$filter", "ContractAccount eq '999'")
                ),
            }
        return {"value": [record]}

    async with adapters(data) as (extension, _, _):
        with pytest.raises((SAPDataValidationError, IncompleteResultError)):
            await extension.read("get_fica_payment_history", request(), GRANT)


def test_broader_launcher_grants_require_explicit_consultant_flags():
    from argparse import Namespace

    from sap_fica_mcp.clients.live import policy_for_args

    args = Namespace(
        role="CUSTOMER",
        all_accounts=False,
        account="20000140",
        business_partner="1000586",
        company="1000",
        allow_bp_wide_reads=True,
    )
    with pytest.raises(ValueError):
        policy_for_args(args)
    args.role = "FICA_CONSULTANT"
    policy = policy_for_args(args)
    assert policy.entitlements.grant.business_partner_wide_read is True
    assert policy.entitlements.grant.account_wide_read is False


@asynchronous
async def test_account_documents_follow_pages_and_return_all_items_without_document_filter():
    def data(name, req):
        records = []
        start = 101 if "$skiptoken" in req.url.params else 1
        for number in range(start, start + 100):
            record = row("get_fica_document_items")
            record["CADocumentNumber"] = str(number)
            record["CAClearingStatus"] = "9" if number % 2 else ""
            records.append(record)
        result = {"value": records}
        if start == 1:
            result["@odata.nextLink"] = str(req.url.copy_add_param("$skiptoken", "next"))
        return result

    async with adapters(data) as (extension, seen, _):
        result = await extension.read(
            "list_fica_documents", request().model_copy(update={"document_number": None}), GRANT
        )
        assert len(result.records) == result.total_record_count == 200
        assert not result.truncated
        assert {r["CAClearingStatus"] for r in result.records} == {"", "9"}
        reads = [r for r in seen if r.url.path.endswith("BPItem")]
        assert len(reads) == 2
        selection = reads[0].url.params["$filter"]
        assert "ContractAccount eq '20000140'" in selection
        assert "BusinessPartner eq '1000586'" in selection
        assert "CompanyCode eq '1000'" in selection
        assert "CAPostingDate ge 2026-01-01" in selection
        assert "CAPostingDate le 2026-12-31" in selection
        assert "CADocumentNumber eq" not in selection
        assert "CAClearingStatus eq" not in selection


@pytest.mark.parametrize(
    "changes",
    [
        {"from_date": None},
        {"to_date": None},
        {"to_date": date(2028, 1, 1)},
        {"to_date": date(2025, 1, 1)},
    ],
)
@asynchronous
async def test_document_list_requires_bounded_date_range_before_read(changes):
    async with adapters() as (extension, seen, _):
        before = len(seen)
        with pytest.raises(SAPDataValidationError):
            await extension.read("list_fica_documents", request().model_copy(update=changes), GRANT)
        assert len(seen) == before


@pytest.mark.parametrize(
    "changes,error",
    [
        ({"ContractAccount": "999"}, AccountAccessDenied),
        ({"BusinessPartner": "999"}, AccountAccessDenied),
        ({"CompanyCode": "9999"}, AccountAccessDenied),
        ({"CAPostingDate": "2027-01-01"}, SAPDataValidationError),
    ],
)
@asynchronous
async def test_document_list_validates_each_returned_selection(changes, error):
    async with adapters(lambda name, req: {"value": [row(name) | changes]}) as (extension, _, _):
        with pytest.raises(error):
            await extension.read("list_fica_documents", request(), GRANT)


@asynchronous
async def test_single_document_still_requires_number_and_checks_result():
    async with adapters() as (extension, _, _):
        with pytest.raises(SAPDataValidationError):
            await extension.read(
                "get_fica_document_items",
                request().model_copy(update={"document_number": None}),
                GRANT,
            )
        with pytest.raises(SAPDataValidationError):
            await extension.read(
                "get_fica_document_items",
                request().model_copy(update={"document_number": "123"}),
                GRANT,
            )


@asynchronous
async def test_document_list_never_reports_bounded_partial_results_as_complete():
    from sap_fica_mcp.domain.errors import IncompleteResultError

    async with adapters(
        lambda name, req: {
            "value": [row(name)],
            "@odata.nextLink": str(req.url.copy_add_param("$skiptoken", "next")),
        }
    ) as (extension, _, settings):
        settings.max_pages = 1
        with pytest.raises(IncompleteResultError):
            await extension.read("list_fica_documents", request(), GRANT)
