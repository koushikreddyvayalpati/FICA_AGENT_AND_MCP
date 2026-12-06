import httpx
import pytest
from sap_fica_mcp.settings import Settings
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.odata import ODataV4, ODataV2
from sap_fica_mcp.sap.urls import CONTRACT, continuation
from sap_fica_mcp.domain import errors
from tests.helpers import asynchronous

PATH = CONTRACT + "ContractAccount"


@pytest.mark.parametrize(
    "status,error",
    [
        (401, errors.SAPAuthenticationError),
        (403, errors.SAPAuthorizationError),
        (404, errors.SAPBusinessError),
        (429, errors.SAPRateLimited),
        (500, errors.SAPServiceUnavailable),
        (503, errors.SAPServiceUnavailable),
        (302, errors.SAPBusinessError),
    ],
)
@asynchronous
async def test_status_translation(status, error):
    count = 0

    def respond(request):
        nonlocal count
        count += 1
        assert request.method == "GET"
        return httpx.Response(
            status, headers={"location": "https://evil.example"}, json={"error": "SECRET"}
        )

    client = SAPClient(Settings(), httpx.MockTransport(respond))
    try:
        with pytest.raises(error, match=error.__name__):
            await client.get(PATH, {})
        assert count == (3 if status >= 500 else 1)
    finally:
        await client.close()


@pytest.mark.parametrize(
    "kind,error", [("timeout", errors.SAPTimeoutError), ("reset", errors.SAPConnectionError)]
)
@asynchronous
async def test_transport_failures(kind, error):
    def respond(request):
        if kind == "timeout":
            raise httpx.ReadTimeout("secret", request=request)
        raise httpx.ReadError("secret", request=request)

    client = SAPClient(Settings(), httpx.MockTransport(respond))
    try:
        with pytest.raises(error):
            await client.get(PATH, {})
    finally:
        await client.close()


@asynchronous
async def test_circuit_opens():
    client = SAPClient(Settings(), httpx.MockTransport(lambda r: httpx.Response(503)))
    try:
        for _ in range(2):
            with pytest.raises(errors.SAPServiceUnavailable):
                await client.get(PATH, {})
        assert client.open_until > 0
        with pytest.raises(errors.SAPServiceUnavailable):
            await client.get(PATH, {})
    finally:
        await client.close()


@pytest.mark.parametrize("content", [b"{", b"[]", b'{"error":"secret"}', b"x" * 2048])
@asynchronous
async def test_bad_payload(content):
    client = SAPClient(
        Settings(max_response_bytes=1024),
        httpx.MockTransport(lambda r: httpx.Response(200, content=content)),
    )
    try:
        with pytest.raises(errors.SAPDataValidationError):
            await client.get(PATH, {})
    finally:
        await client.close()


@asynchronous
async def test_pagination_complete():
    def respond(r):
        if "$skiptoken" not in r.url.params:
            return httpx.Response(
                200,
                json={"value": [{"id": "1"}], "@odata.nextLink": str(r.url) + "&%24skiptoken=abc"},
            )
        return httpx.Response(200, json={"value": [{"id": "2"}]})

    client = SAPClient(Settings(), httpx.MockTransport(respond))
    try:
        assert (
            len(
                await ODataV4(client).collection(PATH, {"$filter": "ContractAccount eq '20000140'"})
            )
            == 2
        )
    finally:
        await client.close()


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.example/x",
        "https://ibap.sapvista.com:44300/admin",
        "https://ibap.sapvista.com:44300/x?$filter=other&$skiptoken=x",
        "http://127.0.0.1/x",
    ],
)
def test_nextlink_scope_rejected(link):
    with pytest.raises(errors.IncompleteResultError):
        continuation(link, "https://ibap.sapvista.com:44300/x?$filter=approved")


@asynchronous
async def test_partial_page_fails():
    def respond(r):
        return httpx.Response(
            200, json={"value": [], "@odata.nextLink": str(r.url) + "&%24skiptoken=x"}
        )

    client = SAPClient(Settings(max_pages=1), httpx.MockTransport(respond))
    try:
        with pytest.raises(errors.IncompleteResultError):
            await ODataV4(client).collection(PATH, {})
    finally:
        await client.close()


@asynchronous
async def test_envelopes_separate():
    client = SAPClient(Settings(), httpx.MockTransport(lambda r: httpx.Response(200, json={})))
    try:
        assert ODataV2(client).unpack({"d": {"results": []}}) == ([], None)
        for adapter, payload in [
            (ODataV2(client), {"value": []}),
            (ODataV4(client), {"d": {"results": []}}),
        ]:
            with pytest.raises(errors.SAPDataValidationError):
                adapter.unpack(payload)
    finally:
        await client.close()


@pytest.mark.parametrize(
    "path", ["/admin", PATH + "/PayByPaymentCard", "/../../etc", "https://evil.example"]
)
@asynchronous
async def test_unapproved_path(path):
    client = SAPClient(Settings(), httpx.MockTransport(lambda r: pytest.fail("network touched")))
    try:
        with pytest.raises(errors.UnsupportedOperation):
            await client.get(path, {})
    finally:
        await client.close()


@asynchronous
async def test_no_live_network_default():
    client = SAPClient(Settings())
    try:
        with pytest.raises(errors.UnsupportedOperation):
            await client.get(PATH, {})
    finally:
        await client.close()


@asynchronous
async def test_declared_count_cannot_hide_missing_pages():
    client = SAPClient(
        Settings(),
        httpx.MockTransport(lambda r: httpx.Response(200, json={"value": [], "@odata.count": 6})),
    )
    try:
        with pytest.raises(errors.IncompleteResultError):
            await ODataV4(client).collection(PATH, {})
    finally:
        await client.close()


@asynchronous
async def test_v2_malformed_count_envelope_is_domain_error():
    client = SAPClient(
        Settings(), httpx.MockTransport(lambda r: httpx.Response(200, json={"d": None}))
    )
    try:
        with pytest.raises(errors.SAPDataValidationError):
            await ODataV2(client).collection(PATH, {})
    finally:
        await client.close()
