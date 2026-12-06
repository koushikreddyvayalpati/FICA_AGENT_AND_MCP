import httpx
from starlette.responses import JSONResponse
from sap_fica_mcp.security.transport import RequestLimits
from tests.helpers import asynchronous


@asynchronous
async def test_limits_before_backend():
    async def endpoint(scope, receive, send):
        await JSONResponse({"ok": True})(scope, receive, send)

    app = RequestLimits(endpoint, max_bytes=10, per_minute=2)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost"
    ) as client:
        assert (await client.post("/mcp", content="x" * 11)).status_code == 413
        assert (await client.post("/mcp", content="x")).status_code == 200
        assert (await client.post("/mcp", content="x")).status_code == 429
