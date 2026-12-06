from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import accounts_in_text, chat_request
from sap_fica_mcp.clients.presentation import present_answer
from tests.helpers import asynchronous

ACCOUNTS = ["20000140", "20000141"]
TOOL = "get_contract_account"


class Planner:
    def __init__(self, plans):
        self.plans = iter(plans)
        self.count = 0

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        self.count += 1
        return SimpleNamespace(tool_calls=next(self.plans))


def call(account, name=TOOL, **kwargs):
    return {"name": name, "args": {"contract_account": account, **kwargs}}


def consumer(results=None):
    tools = {
        name: SimpleNamespace(name=name, description="LIVE SAP: test", inputSchema={})
        for name in (TOOL, "get_fica_open_balance")
    }
    return SimpleNamespace(
        tools=tools,
        approved=lambda name: name in tools,
        timeout=2,
        mode="live-server",
        call=AsyncMock(side_effect=results)
        if results
        else AsyncMock(
            return_value={
                "status": "PASS",
                "grounded": True,
                "source_tool": TOOL,
                "output": {"category": "test"},
            }
        ),
    )


@pytest.mark.parametrize(
    "text",
    [
        "compare CA 20000140 and 20000141",
        "compare CA 20000140 and CA 20000141",
        "compare 20000140 vs 20000141",
        "Compare CA 20000140, 20000141 as of 2026-11-12",
    ],
)
def test_two_account_parsing(text):
    assert accounts_in_text(text) == ACCOUNTS


def test_bp_not_account_and_followups_preserve_or_replace_scope():
    assert accounts_in_text("CA 20000140 and BP 1000586 as of 2026-11-12") == ACCOUNTS[:1]
    messages = [
        {"role": "user", "content": "compare CA 20000140 and 20000141"},
        {"role": "user", "content": "open balances as of 2026-11-12"},
    ]
    assert chat_request(messages)["accounts"] == ACCOUNTS
    assert chat_request(messages + [{"role": "user", "content": "Now CA 20000142"}])[
        "accounts"
    ] == ["20000142"]


@asynchronous
async def test_vague_comparison_asks_metric_without_model_or_read():
    client = consumer()
    answer = await answer_question(
        client, None, "compare CA 20000140 and 20000141", ACCOUNTS, set(client.tools)
    )
    assert answer["retrieval_status"] == "clarification_required"
    assert all(ca in answer["reason"] for ca in ACCOUNTS)
    client.call.assert_not_awaited()


@pytest.mark.parametrize("graph", [False, True])
@asynchronous
async def test_incomplete_plan_repaired_before_any_execution(graph):
    client = consumer()
    planner = Planner([[call(ACCOUNTS[0])], [call(ca) for ca in ACCOUNTS]])
    answer = await answer_question(
        client, planner, "Compare account details", ACCOUNTS, set(client.tools), use_graph=graph
    )
    assert answer["status"] == "PASS" and planner.count == 2
    assert [args.args[1]["contract_account"] for args in client.call.await_args_list] == ACCOUNTS
    presentation = present_answer(answer, answer["answer"])
    assert presentation["sections"][0]["title"] == "Account comparison"
    assert [
        row["contract_account"] for row in presentation["sections"][0]["tables"][0]["rows"]
    ] == ACCOUNTS


@asynchronous
async def test_repeated_omission_and_unauthorized_plan_never_execute():
    for plans in ([[call(ACCOUNTS[0])]] * 2, [[call("99999999")]]):
        client = consumer()
        result = await answer_question(
            client, Planner(plans), "Compare account details", ACCOUNTS, set(client.tools)
        )
        assert result["status"] != "PASS"
        client.call.assert_not_awaited()


@pytest.mark.parametrize(
    "classification,retries",
    [
        ("SAPTimeoutError", True),
        ("SAPServiceUnavailable", True),
        ("SAPAuthorizationError", False),
        ("SAPDataValidationError", False),
        ("SAPAuthenticationError", False),
        ("SAPRateLimited", False),
    ],
)
@asynchronous
async def test_only_transient_reads_retry_once_and_preserve_partial_results(
    classification, retries
):
    failure = {
        "status": "FAIL",
        "grounded": False,
        "source_tool": TOOL,
        "classification": classification,
        "output": None,
    }
    success = {
        "status": "PASS",
        "grounded": True,
        "source_tool": TOOL,
        "output": {"category": "test"},
    }
    client = consumer([failure, failure, success] if retries else [failure, success])
    answer = await answer_question(
        client,
        Planner([[call(ca) for ca in ACCOUNTS]]),
        "Compare account details",
        ACCOUNTS,
        set(client.tools),
    )
    assert client.call.await_count == (3 if retries else 2)
    assert answer["status"] == "FAIL"
    assert [r["status"] for r in answer["sources"]] == ["FAIL", "PASS"]
    assert [r["requested_account"] for r in answer["sources"]] == ACCOUNTS
    if retries:
        assert client.call.await_args_list[0] == client.call.await_args_list[1]


@asynchronous
async def test_four_reads_for_open_and_due_style_comparison_and_date_guard():
    client = consumer()
    calls = [call(ca, tool, key_date="2026-11-12") for ca in ACCOUNTS for tool in client.tools]
    answer = await answer_question(
        client,
        Planner([calls]),
        "Compare balances and account details as of 2026-11-12",
        ACCOUNTS,
        set(client.tools),
    )
    assert answer["status"] == "PASS" and client.call.await_count == 4
    client.call.reset_mock()
    calls[-1]["args"]["key_date"] = "2026-11-13"
    answer = await answer_question(
        client,
        Planner([calls]),
        "Compare balances as of 2026-11-12 and 2026-11-13",
        ACCOUNTS,
        set(client.tools),
    )
    assert answer["status"] == "BLOCKED"
    client.call.assert_not_awaited()


@asynchronous
async def test_studio_passes_both_accounts_from_exact_user_wording(monkeypatch, tmp_path):
    from contextlib import asynccontextmanager

    from sap_fica_mcp.clients import studio

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MCP_APPROVED_TOOLS", TOOL)

    @asynccontextmanager
    async def session_context(mock):
        yield None, None

    client = consumer()
    client.events = []
    client.discover = AsyncMock()
    handler = AsyncMock(
        return_value={"status": "NOT TESTED", "grounded": False, "reason": "Which data?"}
    )
    monkeypatch.setattr(studio, "session_context", session_context)
    monkeypatch.setattr(studio, "Consumer", lambda *args: client)
    monkeypatch.setattr(studio, "answer_question", handler)
    for state in (
        {"messages": [{"role": "user", "content": "compare CA 20000140 and 20000141"}]},
        {"question": "compare CA 20000140 and 20000141", "account": "99999999"},
    ):
        await studio.live_request(state)
        assert handler.await_args.args[3] == ACCOUNTS


@asynchronous
async def test_retry_recovers_and_cancellation_propagates():
    import asyncio

    failure = {
        "status": "FAIL",
        "grounded": False,
        "source_tool": TOOL,
        "classification": "SAPTimeoutError",
    }
    success = {
        "status": "PASS",
        "grounded": True,
        "source_tool": TOOL,
        "output": {"category": "test"},
    }
    client = consumer([failure, success])
    answer = await answer_question(
        client,
        Planner([[call(ACCOUNTS[0])]]),
        "Get account details",
        ACCOUNTS[0],
        set(client.tools),
    )
    assert answer["status"] == "PASS"
    assert answer["sources"][0]["attempts"] == 2
    client = consumer([asyncio.CancelledError()])
    with pytest.raises(asyncio.CancelledError):
        await answer_question(
            client,
            Planner([[call(ACCOUNTS[0])]]),
            "Get account details",
            ACCOUNTS[0],
            set(client.tools),
        )
    assert client.call.await_count == 1
