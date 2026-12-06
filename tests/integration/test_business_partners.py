"""Offline transport tests; no calls to SAP. Fixture is a supplied metadata excerpt."""

from datetime import UTC
from pathlib import Path

import httpx
import pytest

from sap_fica_mcp.domain.errors import (
    AccountAccessDenied,
    SAPDataValidationError,
    UnsupportedOperation,
)
from sap_fica_mcp.domain.models import BalanceRequest
from sap_fica_mcp.sap.business_partners import (
    ENTITY,
    FIELDS,
    BusinessPartnerAdapter,
    validate_metadata,
)
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous
from tests.integration.test_live_balance import GRANT

XML = Path("tests/fixtures/business_partner.excerpt.xml").read_bytes()
REQUEST = BalanceRequest(contract_account="20000140", business_partner="1000586")
WIDE = GRANT.model_copy(update={"business_partner_wide_read": True})


def row():
    return {
        k: False if v is None else "1000586" if k == "BusinessPartner" else ""
        for k, v in FIELDS.items()
    }


def client_for(payload, xml=XML, enabled=True):
    seen = []

    def handler(req):
        seen.append(req)
        return (
            httpx.Response(200, content=xml)
            if req.url.path.endswith("$metadata")
            else httpx.Response(200, json=payload)
        )

    client = SAPClient(
        Settings(_env_file=None, sap_business_partner_enabled=enabled), httpx.MockTransport(handler)
    )
    return client, seen


@pytest.mark.parametrize("single", [True, False])
@asynchronous
async def test_paths_v2_envelope_projection_and_scope(single):
    record = row() | {"__metadata": {"uri": "secret"}, "BirthDate": "not selected"}
    client, seen = client_for({"d": record if single else {"results": [record]}})
    try:
        adapter = BusinessPartnerAdapter(client)
        await adapter.initialize()
        result = await adapter.read(REQUEST, WIDE, single=single)
        assert result.records == [row()]
        req = seen[-1]
        assert req.method == "GET"
        assert req.url.path == ENTITY + ("('1000586')" if single else "")
        assert req.url.params["sap-client"] == "100"
        assert req.url.params["$format"] == "json"
        assert set(req.url.params["$select"].split(",")) == set(FIELDS)
        if not single:
            assert req.url.params["$top"] == "10"
            assert req.url.params["$filter"] == "(BusinessPartner eq '1000586')"
        for path in (ENTITY + "/to_BusinessPartnerBank", ENTITY + "('bad')", ENTITY + "/Create"):
            with pytest.raises(UnsupportedOperation):
                await client.get(path, {})
    finally:
        await client.close()


@asynchronous
async def test_denied_before_read_and_metadata_fail_closed():
    client, seen = client_for({"d": {"results": []}})
    try:
        adapter = BusinessPartnerAdapter(client)
        await adapter.initialize()
        for grant, request in (
            (GRANT, REQUEST),
            (WIDE, REQUEST.model_copy(update={"business_partner": "999"})),
        ):
            with pytest.raises(AccountAccessDenied):
                await adapter.read(request, grant)
        assert len(seen) == 1
        client.settings.sap_business_partner_enabled = False
        await adapter.initialize()
        assert not adapter.ready
    finally:
        await client.close()
    for xml in (b"<bad", XML.replace(b'MaxLength="81"', b'MaxLength="80"')):
        client, _ = client_for({}, xml)
        try:
            adapter = BusinessPartnerAdapter(client)
            await adapter.initialize()
            assert not adapter.ready and adapter.unavailable
        finally:
            await client.close()


@pytest.mark.parametrize(
    "payload,error",
    [
        ({"value": []}, SAPDataValidationError),
        ({"d": {"results": [row() | {"BusinessPartner": "999"}]}}, AccountAccessDenied),
        ({"d": {"results": [row(), row()]}}, SAPDataValidationError),
        (
            {"d": {"results": [row() | {"BusinessPartnerIsBlocked": "false"}]}},
            SAPDataValidationError,
        ),
        ({"d": {"results": [{}]}}, AccountAccessDenied),
    ],
)
@asynchronous
async def test_invalid_data(payload, error):
    client, _ = client_for(payload)
    try:
        adapter = BusinessPartnerAdapter(client)
        await adapter.initialize()
        with pytest.raises(error):
            await adapter.read(REQUEST, WIDE)
    finally:
        await client.close()


@asynchronous
async def test_pagination_is_reported_without_following_link():
    client, seen = client_for({"d": {"results": [row()], "__next": "https://untrusted.invalid/"}})
    try:
        adapter = BusinessPartnerAdapter(client)
        await adapter.initialize()
        result = await adapter.read(REQUEST, WIDE)
        assert result.truncated and result.returned_record_count == 1
        assert len(seen) == 2
    finally:
        await client.close()


def test_supplied_metadata_excerpt_and_malformed_original():
    validate_metadata(XML)
    with pytest.raises(SAPDataValidationError):
        validate_metadata(Path("xmlmetadat/api_business_partner.xml").read_bytes())


@pytest.mark.parametrize("directory", [False, True])
@asynchronous
async def test_authenticated_mcp_discovery_and_calls(directory):
    from sap_fica_mcp.clients.connection import connected
    from sap_fica_mcp.clients.demo import demo_app
    from sap_fica_mcp.clients.live import LocalConsultantPolicy
    from sap_fica_mcp.clients.runner import Consumer
    from sap_fica_mcp.sap.live_balance import LiveBalanceAdapter
    from sap_fica_mcp.sap.odata import ODataV4
    from sap_fica_mcp.sap.urls import CONTRACT
    from tests.integration.test_live_balance import XML as CONTRACT_XML

    def handler(req):
        if req.url.path == CONTRACT + "$metadata":
            return httpx.Response(200, content=CONTRACT_XML)
        if req.url.path.endswith("$metadata"):
            return httpx.Response(200, content=XML)
        return httpx.Response(
            200, json={"d": row() if "(" in req.url.path else {"results": [row()]}}
        )

    settings = Settings(
        _env_file=None,
        profile="local",
        sap_live_enabled=True,
        sap_business_partner_enabled=True,
        sap_client_cert_path="test",
        sap_client_key_path="test",
        sap_ca_bundle_path="test",
    )
    client = SAPClient(settings, httpx.MockTransport(handler))
    try:
        adapter = LiveBalanceAdapter(ODataV4(client))
        await adapter.initialize()
        async with demo_app(
            adapter=adapter,
            settings=settings,
            policy=LocalConsultantPolicy("1000", business_partner_directory_read=True)
            if directory
            else None,
        ) as (app, token):  # noqa: SIM117 -- dependent lifecycles
            async with app.router.lifespan_context(app):
                async with connected(
                    "http://localhost:8000/mcp", token, 10, transport=httpx.ASGITransport(app=app)
                ) as (session, init):
                    consumer = Consumer(session, init, "test-simulated-live")
                    await consumer.discover()
                    for name in ("get_business_partner", "list_business_partners"):
                        assert name in consumer.tools and consumer.approved(name)
                        args = {}
                        if name == "get_business_partner":
                            args["business_partner"] = "1000586"
                        result = await consumer.call(name, args)
                        assert not consumer.tools[name].inputSchema.get("required")
                        if directory:
                            assert result["status"] == "PASS", result
                        else:
                            assert result["classification"] == "AccountAccessDenied"
                            assert result["safe_reason"] == "business_partner_wide_read_required"
    finally:
        await client.close()


@asynchronous
async def test_bp_only_and_directory_authorization():
    from sap_fica_mcp.clients.live import LocalConsultantPolicy, LocalEntitlements
    from sap_fica_mcp.security.authorization import Identity, Policy

    caller = Identity(subject=WIDE.subject, tenant=WIDE.tenant)
    policy = Policy(LocalEntitlements(WIDE))
    assert (await policy.require_business_partners(caller, "1000586")).business_partners == {
        "1000586"
    }
    assert (await policy.require_business_partners(caller)).business_partners == {"1000586"}
    for identity, bp in (
        (caller, "999"),
        (Identity(subject="other", tenant=caller.tenant), "1000586"),
    ):
        with pytest.raises(AccountAccessDenied):
            await policy.require_business_partners(identity, bp)
    directory = LocalConsultantPolicy("1000", business_partner_directory_read=True)
    demo = Identity(subject="demo", tenant="demo")
    assert (await directory.require_business_partners(demo)).business_partners is None
    assert (await directory.require_business_partners(demo, "999")).business_partners == {"999"}
    with pytest.raises(AccountAccessDenied):
        await LocalConsultantPolicy(
            "1000", business_partner_wide_read=True
        ).require_business_partners(demo)
    with pytest.raises(AccountAccessDenied):
        await directory.require_business_partners(Identity(subject="other", tenant="demo"))


@asynchronous
async def test_top_and_inclusive_creation_dates_without_account():
    from datetime import date, datetime

    from sap_fica_mcp.security.authorization import BusinessPartnerAccess

    milliseconds = int(datetime(2026, 11, 16, 23, 59, tzinfo=UTC).timestamp() * 1000)
    record = row() | {"CreationDate": f"/Date({milliseconds})/"}
    client, seen = client_for({"d": {"results": [record]}})
    try:
        adapter = BusinessPartnerAdapter(client)
        await adapter.initialize()
        access = BusinessPartnerAccess(business_partners=None)
        result = await adapter.query(
            access, top=10, created_from=date(2026, 11, 1), created_to=date(2026, 11, 16)
        )
        assert result.records == [record]
        params = seen[-1].url.params
        assert params["$top"] == "10"
        assert (
            params["$filter"]
            == "CreationDate ge datetime'2026-11-01T00:00:00' and CreationDate lt datetime'2026-11-17T00:00:00'"
        )
        await adapter.query(access, top=10)
        assert "$filter" not in seen[-1].url.params
        before = len(seen)
        for start, end in (
            (date(2026, 11, 1), None),
            (None, date(2026, 11, 1)),
            (date(2026, 11, 2), date(2026, 11, 1)),
        ):
            with pytest.raises(SAPDataValidationError):
                await adapter.query(access, created_from=start, created_to=end)
        assert len(seen) == before
        with pytest.raises(SAPDataValidationError):
            await adapter.query(
                access, created_from=date(2026, 10, 1), created_to=date(2026, 10, 31)
            )
    finally:
        await client.close()
