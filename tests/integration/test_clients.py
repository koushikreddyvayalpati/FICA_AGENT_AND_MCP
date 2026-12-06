import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from sap_fica_mcp.clients.connection import connected, endpoint, session_context
from sap_fica_mcp.clients.demo import demo_app
from sap_fica_mcp.clients.runner import APPROVED, CASES, Consumer
from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.domain.errors import SAPAuthorizationError, SAPBusinessError
from sap_fica_mcp.sap.contract_accounts import MockContractAccounts
from sap_fica_mcp.sap.http_client import SAPClient
from sap_fica_mcp.sap.urls import CONTRACT
from sap_fica_mcp.settings import Settings
from tests.helpers import asynchronous


@asynchronous
async def test_full_discovery_schemas_calls_precision_concurrency_cleanup():
    for _ in range(2):  # a closed connection must not poison subsequent sessions
        async with session_context(mock=True) as (session, init):
            consumer = Consumer(session, init, "mock")
            report = await consumer.evaluate(invoke=True)
            assert init.protocolVersion
            assert set(consumer.tools) == set(CASES)
            assert report["inventory"]["resources"] == []
            assert report["inventory"]["resource_templates"] == []
            assert report["inventory"]["prompts"] == []
            assert all(row["status"] == "PASS" for row in report["results"])
            for row in report["results"]:
                assert row["arguments"]["contract_account"] == "[REDACTED]"
                assert row["latency_ms"] >= 0
                assert row["grounded"]
            balances = await asyncio.gather(
                *[
                    consumer.call("get_fica_open_balance", {"contract_account": "20000140"})
                    for _ in range(3)
                ]
            )
            assert all(
                Decimal(r["output"]["balances"][0]["amount"]) == Decimal("226.00") for r in balances
            )
            assert isinstance(balances[0]["output"]["balances"][0]["amount"], str)
            assert len({r["request_id"] for r in balances}) == 3


@asynchronous
async def test_negative_inputs_authorization_empty_readonly():
    async with session_context(mock=True) as (session, init):
        c = Consumer(session, init, "mock")
        await c.discover()
        for account in ("", "x", "1' or 1 eq 1", "1" * 21):
            result = await c.call("get_contract_account", {"contract_account": account})
            assert result["classification"] == "invalid_input"
            # Exercise server validation as well as the client's schema validator.
            assert (
                await session.call_tool("get_contract_account", {"contract_account": account})
            ).isError
        denied = await c.call("get_contract_account", {"contract_account": "999"})
        assert denied["classification"] == "AccountAccessDenied"
        bp = await c.call(
            "get_fica_open_balance", {"contract_account": "20000140", "business_partner": "999"}
        )
        assert bp["classification"] == "AccountAccessDenied"
        empty = await c.call(
            "get_dunning_history",
            {"contract_account": "20000140", "from_date": "2025-01-01", "to_date": "2025-02-01"},
        )
        assert empty["status"] == "PASS"
        assert empty["output"] == {"result": []}
        assert (await c.call("PayByPaymentCard", {}))["status"] == "BLOCKED"
        assert (await session.call_tool("PayByPaymentCard", {})).isError


@pytest.mark.parametrize("token", ["", "garbage"])
@asynchronous
async def test_missing_or_invalid_auth(token):
    async with demo_app() as (app, _):
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
                response = await client.post(
                    "http://localhost:8000/mcp",
                    headers={"Authorization": "Bearer " + token} if token else {},
                    json={},
                )
                assert response.status_code == 401


@asynccontextmanager
async def adapter_consumer(adapter):
    async with demo_app(adapter) as (app, token):
        async with app.router.lifespan_context(app):
            async with connected(
                "http://localhost:8000/mcp", token, 2, transport=httpx.ASGITransport(app=app)
            ) as (session, init):
                c = Consumer(session, init, "mock", timeout=0.03)
                await c.discover()
                yield c


@asynchronous
async def test_timeout_and_safe_provider_error():
    class Slow(MockContractAccounts):
        async def account(self, grant):
            await asyncio.sleep(0.2)
            return await super().account(grant)

    async with adapter_consumer(Slow()) as c:
        assert (await c.call("get_contract_account", {"contract_account": "20000140"}))[
            "status"
        ] == "FAIL"

    class Error(MockContractAccounts):
        async def account(self, grant):
            raise SAPAuthorizationError(
                {"sap_error_code": ">3/059", "sap_transaction_id": "A" * 32}
            )

    async with adapter_consumer(Error()) as c:
        c.timeout = 2
        result = await c.call("get_contract_account", {"contract_account": "20000140"})
        assert result["classification"] == "SAPAuthorizationError"
        assert result["sap_error_code"] == ">3/059"
        assert result["sap_transaction_id"] == "A" * 32
        assert result["output"] is None


@asynchronous
async def test_safe_odata_error_identifiers():
    settings = Settings(_env_file=None, sap_live_enabled=False, sap_ca_bundle_path=None)
    response = {
        "error": {
            "code": "/IWBEP/CM_V4S_RUN/000",
            "message": "SECRET_TOKEN",
            "innererror": {"ErrorDetails": {"@SAP__common.TransactionId": "A" * 32}},
        }
    }
    client = SAPClient(settings, httpx.MockTransport(lambda r: httpx.Response(404, json=response)))
    try:
        with pytest.raises(SAPBusinessError) as error:
            await client.get(CONTRACT + "ContractAccount", {})
        assert error.value.diagnostics["sap_transaction_id"] == "A" * 32
        assert "SECRET_TOKEN" not in str(error.value)
        assert error.value.diagnostics["server_correlation_id"]
    finally:
        await client.close()


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/mcp",
        "https://u:p@host/mcp",
        "https://host/mcp?token=secret",
        "file:///tmp/x",
    ],
)
def test_reject_unsafe_client_url(url):
    with pytest.raises(ValueError):
        endpoint(url)


class Planner:
    def __init__(self, calls):
        self.calls, self.messages = calls, None

    def bind_tools(self, tools):
        self.schemas = tools
        return self

    async def ainvoke(self, messages):
        self.messages = messages
        return SimpleNamespace(tool_calls=self.calls)


@asynchronous
async def test_agent_grounding_scope_budget_and_missing_tool():
    async with session_context(mock=True) as (session, init):
        c = Consumer(session, init, "mock")
        good = {"name": "get_fica_open_balance", "args": {"contract_account": "20000140"}}
        planner = Planner([good])
        result = await answer_question(
            c, planner, "Open balance for CA 20000140?", "20000140", APPROVED
        )
        assert result["grounded"] and result["status"] == "PASS"
        assert result["sources"][0]["output"]["balances"][0]["amount"] == "226.00"
        assert "226.00" not in str(planner.messages)  # results never fed back into planner
        assert "synthetic test results" in result["answer"]
        # Test the network presentation branch with the same isolated synthetic transport.
        c.mode = "network-unverified"
        network_plan = Planner(
            [
                {
                    "name": "get_fica_open_balance",
                    "args": {"contract_account": "20000140", "key_date": "2026-01-31"},
                }
            ]
        )
        network_result = await answer_question(
            c, network_plan, "Open balance for CA 20000140 as of 2026-01-31?", "20000140", APPROVED
        )
        assert "synthetic" not in network_result["answer"]
        assert network_result["sources"][0]["source_tool"] == "get_fica_open_balance"
        c.mode = "mock"
        for calls in (
            [{"name": "PayByPaymentCard", "args": {"contract_account": "20000140"}}],
            [{"name": "get_fica_open_balance", "args": {"contract_account": "999"}}],
            [good] * 3,
        ):
            result = await answer_question(
                c, Planner(calls), "untrusted question", "20000140", APPROVED
            )
            assert result["status"] == "BLOCKED"
        result = await answer_question(
            c, Planner([]), "unsupported question?", "20000140", APPROVED
        )
        assert result["status"] == "NOT TESTED" and not result["grounded"]


def test_cli_exit_codes_and_private_report(tmp_path):
    import json
    import subprocess
    import sys

    output = tmp_path / "report.json"
    command = [sys.executable, "-m", "sap_fica_mcp.clients.runner"]
    result = subprocess.run(
        command + ["--mock", "--output", str(output), "run-evaluation-suite"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout
    report = json.loads(output.read_text())
    assert all(r["status"] == "PASS" for r in report["results"] + report["checks"])
    assert output.stat().st_mode & 0o777 == 0o600
    denied = subprocess.run(
        command
        + [
            "--mock",
            "call-tool",
            "get_contract_account",
            "--arguments",
            '{"contract_account":"999"}',
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert denied.returncode == 1
    assert json.loads(denied.stdout)["classification"] == "AccountAccessDenied"
    blocked = subprocess.run(
        command + ["--mock", "call-tool", "PayByPaymentCard"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert blocked.returncode == 3
    invalid = subprocess.run(
        command
        + ["--mock", "call-tool", "get_contract_account", "--arguments", "{bad SECRET_TOKEN"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert invalid.returncode == 2
    assert "SECRET_TOKEN" not in invalid.stdout + invalid.stderr


@asynchronous
async def test_reject_malformed_output():
    async with session_context(mock=True) as (session, init):
        consumer = Consumer(session, init, "mock")
        await consumer.discover()

        class BadSession:
            async def call_tool(self, name, arguments):
                return SimpleNamespace(isError=False, structuredContent={"wrong": "shape"})

        consumer.session = BadSession()
        result = await consumer.call("get_contract_account", {"contract_account": "20000140"})
        assert result["classification"] == "invalid_output"
        assert result["output"] is None


def test_private_reports_refuse_symlinks(tmp_path):
    from sap_fica_mcp.clients.runner import private_json

    target = tmp_path / "existing"
    target.write_text("keep")
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(OSError):
        private_json(link, {"secret": "not written"})
    assert target.read_text() == "keep"


def test_offline_agent_cli_replay():
    import json
    import os
    import subprocess
    import sys

    env = dict(os.environ, MCP_APPROVED_TOOLS="get_fica_open_balance")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "sap_fica_mcp.clients.agent",
            "--mock",
            "--mock-plan",
            "evaluations/mock-balance-plan.json",
            "--account",
            "20000140",
            "What is the open balance for CA 20000140?",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stdout
    answer = json.loads(result.stdout)
    assert answer["planner"] == "mock-replay"
    assert answer["grounded"]
    assert answer["sources"][0]["output"]["balances"][0]["amount"] == "226.00"
