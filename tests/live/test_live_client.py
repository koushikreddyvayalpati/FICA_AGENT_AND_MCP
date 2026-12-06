"""Explicit opt-in; never exercises SAP by default."""

import json
import os

import pytest

from sap_fica_mcp.clients.connection import session_context
from sap_fica_mcp.clients.runner import Consumer
from tests.helpers import asynchronous


@pytest.mark.skipif(os.getenv("RUN_LIVE_MCP_TESTS") != "1", reason="live MCP calls require opt-in")
@asynchronous
async def test_live_approved_read():
    name = os.environ.get("LIVE_MCP_TOOL")
    if not name or not os.environ.get("LIVE_MCP_ARGUMENTS"):
        pytest.skip("BLOCKED: specify LIVE_MCP_TOOL and LIVE_MCP_ARGUMENTS")
    async with session_context() as (session, init):
        client = Consumer(session, init, "live-candidate")
        await client.discover()
        if name not in client.tools:
            pytest.skip("BLOCKED: requested live tool is not exposed")
        description = (client.tools[name].description or "").lower()
        if "synthetic" in description or "fixture" in description:
            pytest.skip("BLOCKED: tool is synthetic, not live")
        result = await client.call(name, json.loads(os.environ["LIVE_MCP_ARGUMENTS"]))
        assert result["status"] == "PASS", result["classification"]
        assert result["output"] is not None
        # Successful execution does not prove reconciliation or access-isolation coverage.
