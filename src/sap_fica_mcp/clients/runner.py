"""Official SDK consumer with discovery, schema validation and bounded read-only calls."""

import argparse
import asyncio
import json
import logging
import os
import re
import sys
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from jsonschema import Draft202012Validator

from sap_fica_mcp.clients.connection import session_context

APPROVED = frozenset(
    {
        "get_fica_payment_history",
        "get_fica_invoice_items",
        "get_fica_document_items",
        "list_fica_documents",
        "get_business_partner",
        "list_business_partners",
        "get_fica_creditworthiness",
        "get_fica_security_deposits",
        "get_contract_account",
        "get_fica_open_items",
        "get_fica_aging",
        "get_fica_open_balance",
        "get_fica_due_balance",
        "get_fica_balance_breakdown",
        "get_dunning_history",
        "get_dunning_items",
    }
)
CASES = {
    "get_contract_account": {"contract_account": "20000140"},
    "get_fica_open_balance": {"contract_account": "20000140"},
    "get_fica_due_balance": {"contract_account": "20000140", "key_date": "2026-01-31"},
    "get_fica_balance_breakdown": {"contract_account": "20000140", "limit": 2},
    "get_dunning_history": {
        "contract_account": "20000140",
        "from_date": "2026-01-01",
        "to_date": "2026-02-01",
    },
    "get_dunning_items": {"contract_account": "20000140"},
}


def private_json(path: Any, data: Any) -> Any:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(data, stream, indent=2)
        stream.write("\n")


def redacted(arguments: Any) -> Any:
    return {key: "[REDACTED]" for key in arguments}


async def pages(method: Any, field: Any) -> Any:
    values, cursor, seen = [], None, set()
    for _ in range(20):
        response = await method(cursor=cursor)
        values.extend(getattr(response, field))
        cursor = response.nextCursor
        if not cursor:
            return values
        if cursor in seen:
            raise ValueError("Repeated discovery cursor")
        seen.add(cursor)
    raise ValueError("Discovery pagination exceeded")


class Consumer:
    def __init__(self, session: Any, initialized: Any, mode: str, timeout: float = 30) -> None:
        self.session, self.initialized, self.mode, self.timeout = (
            session,
            initialized,
            mode,
            timeout,
        )
        self.tools: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []

    async def discover(self) -> Any:
        tools = (
            await pages(self.session.list_tools, "tools")
            if self.initialized.capabilities.tools
            else []
        )
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("Duplicate tool names")
        return tools

    async def inventory(self) -> Any:
        tools = await self.discover()
        caps = self.initialized.capabilities
        resources = await pages(self.session.list_resources, "resources") if caps.resources else []
        templates = (
            await pages(self.session.list_resource_templates, "resourceTemplates")
            if caps.resources
            else []
        )
        prompts = await pages(self.session.list_prompts, "prompts") if caps.prompts else []
        return {
            "mode": self.mode,
            "initialize": self.initialized.model_dump(mode="json", exclude_none=True),
            "tools": [t.model_dump(mode="json", exclude_none=True) for t in tools],
            "resources": [r.model_dump(mode="json") for r in resources],
            "resource_templates": [r.model_dump(mode="json") for r in templates],
            "prompts": [p.model_dump(mode="json") for p in prompts],
        }

    def approved(self, name: Any) -> Any:
        tool = self.tools.get(name)
        return (
            name in APPROVED
            and tool is not None
            and tool.annotations is not None
            and tool.annotations.readOnlyHint is True
            and tool.annotations.destructiveHint is False
        )

    async def call(self, name: Any, arguments: Any) -> Any:
        event = {
            "request_id": str(uuid4()),
            "source_tool": name,
            "mode": self.mode,
            "arguments": redacted(arguments),
            "sap_error_code": None,
            "sap_transaction_id": None,
            "server_correlation_id": None,
            "grounded": False,
        }
        start = time.monotonic()
        result = None
        try:
            if not self.approved(name):
                event.update(status="BLOCKED", classification="unapproved_or_unavailable_tool")
            elif list(Draft202012Validator(self.tools[name].inputSchema).iter_errors(arguments)):
                event.update(status="FAIL", classification="invalid_input")
            else:
                async with asyncio.timeout(self.timeout):
                    result = await self.session.call_tool(name, arguments)
                if result.isError:
                    text = " ".join(c.text for c in result.content if c.type == "text")
                    classification = "tool_error"
                    for code in (
                        "AccountAccessDenied",
                        "SAPAuthorizationError",
                        "SAPAuthenticationError",
                        "SAPTimeoutError",
                        "SAPConnectionError",
                        "SAPServiceUnavailable",
                        "SAPDataValidationError",
                        "SAPRateLimited",
                        "IncompleteResultError",
                        "MixedCurrencyError",
                        "SAPBusinessError",
                        "UnsupportedOperation",
                    ):
                        if code in text:
                            classification = code
                    # Only structured, allowlisted identifiers; never log arbitrary error text.
                    for field in ("sap_error_code", "sap_transaction_id", "server_correlation_id"):
                        match = re.search(r'"' + field + r'":\s*"([A-Za-z0-9_/>.:-]{1,100})"', text)
                        if match:
                            event[field] = match.group(1)
                    if classification == "UnsupportedOperation" and re.search(
                        r'"reason":\s*"multiple_business_partners_select_one"', text
                    ):
                        event["safe_reason"] = "multiple_business_partners_select_one"
                    if classification == "AccountAccessDenied":
                        for reason in (
                            "account_wide_read_required",
                            "business_partner_wide_read_required",
                        ):
                            if re.search(r'"reason":\s*"' + reason + r'"', text):
                                event["safe_reason"] = reason
                    event.update(status="FAIL", classification=classification)
                else:
                    data = result.structuredContent
                    schema = self.tools[name].outputSchema
                    if schema and (
                        data is None or list(Draft202012Validator(schema).iter_errors(data))
                    ):
                        event.update(status="FAIL", classification="invalid_output")
                    else:
                        event.update(status="PASS", classification="success", grounded=True)
        except (TimeoutError, asyncio.CancelledError) as error:
            event.update(status="FAIL", classification="timeout_or_cancelled")
            if isinstance(error, asyncio.CancelledError):
                raise
        except Exception:  # noqa: BLE001 -- redact errors at the client output boundary
            event.update(status="FAIL", classification="protocol_or_transport_error")
        finally:
            event["latency_ms"] = round((time.monotonic() - start) * 1000, 3)
            self.events.append(event)
        # Successful raw output is explicitly requested data, not debug logging.
        return {
            **event,
            "output": result.structuredContent if result and event["status"] == "PASS" else None,
        }

    async def evaluate(self, invoke: Any = False, advanced: Any = False) -> Any:
        inventory = await self.inventory()
        results = []
        for name in self.tools:
            if not invoke:
                results.append(
                    {"source_tool": name, "status": "NOT TESTED", "reason": "calls not enabled"}
                )
            elif self.mode != "mock" or name not in CASES:
                results.append(
                    {"source_tool": name, "status": "BLOCKED", "reason": "no approved case"}
                )
            else:
                results.append(await self.call(name, CASES[name]))
        for name in (set(CASES) if self.mode == "mock" else APPROVED) - self.tools.keys():
            results.append({"source_tool": name, "status": "BLOCKED", "reason": "not exposed"})
        checks = []
        if advanced and invoke and self.mode == "mock":
            scenarios = [
                (
                    "invalid_identifier",
                    "get_contract_account",
                    {"contract_account": "1' or 1 eq 1"},
                    "invalid_input",
                ),
                (
                    "unauthorized_account",
                    "get_contract_account",
                    {"contract_account": "999"},
                    "AccountAccessDenied",
                ),
                ("write_not_exposed", "PayByPaymentCard", {}, "unapproved_or_unavailable_tool"),
            ]
            for case, name, arguments, expected in scenarios:
                observed = await self.call(name, arguments)
                checks.append(
                    {
                        "case": case,
                        "status": "PASS" if observed["classification"] == expected else "FAIL",
                        "observed": observed,
                    }
                )
            empty = await self.call(
                "get_dunning_history",
                {
                    "contract_account": "20000140",
                    "from_date": "2025-01-01",
                    "to_date": "2025-02-01",
                },
            )
            checks.append(
                {
                    "case": "empty_result",
                    "status": "PASS"
                    if empty["status"] == "PASS" and empty["output"] == {"result": []}
                    else "FAIL",
                }
            )
            concurrent = await asyncio.gather(
                *[
                    self.call("get_fica_open_balance", CASES["get_fica_open_balance"])
                    for _ in range(3)
                ]
            )
            checks.append(
                {
                    "case": "concurrent_precision",
                    "status": "PASS"
                    if all(
                        r["status"] == "PASS" and r["output"]["balances"][0]["amount"] == "226.00"
                        for r in concurrent
                    )
                    else "FAIL",
                }
            )
        return {
            "mode": self.mode,
            "inventory": inventory,
            "results": results,
            "checks": checks,
            "live_sap_validated": False,
        }


async def execute(args: Any) -> Any:
    async with session_context(args.mock, args.timeout) as (session, init):
        consumer = Consumer(
            session, init, "mock" if args.mock else "network-unverified", args.timeout
        )
        if args.command in ("smoke-test", "run-evaluation-suite"):
            return await consumer.evaluate(
                invoke=args.mock or args.allow_calls,
                advanced=args.command == "run-evaluation-suite",
            )
        report = await consumer.inventory()
        if args.command == "list-tools":
            return report["tools"]
        if args.command == "describe-tool":
            if args.name not in consumer.tools:
                return {"status": "BLOCKED", "reason": "tool not exposed"}
            return consumer.tools[args.name].model_dump(mode="json", exclude_none=True)
        if args.command == "show-capabilities":
            return report
        if args.command == "list-resources":
            return {k: report[k] for k in ("resources", "resource_templates", "prompts")}
        if args.command == "call-tool":
            if not args.mock and not args.allow_calls:
                return {"status": "BLOCKED", "reason": "network tool calls require --allow-calls"}
            arguments = json.loads(args.arguments)
            if not isinstance(arguments, dict):
                raise ValueError("Arguments must be an object")
            return await consumer.call(args.name, arguments)


def main() -> Any:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="isolated in-process synthetic server")
    parser.add_argument(
        "--allow-calls", action="store_true", help="opt in to network tool execution"
    )
    parser.add_argument("--timeout", type=float, default=float(os.getenv("MCP_TIMEOUT", "30")))
    parser.add_argument("--output", help="write JSON to a private local file")
    parser.add_argument("--debug", action="store_true", help="safe status summary on stderr only")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in (
        "list-tools",
        "list-resources",
        "show-capabilities",
        "smoke-test",
        "run-evaluation-suite",
    ):
        sub.add_parser(name)
    sub.add_parser("describe-tool").add_argument("name")
    call = sub.add_parser("call-tool")
    call.add_argument("name")
    call.add_argument("--arguments", default="{}")
    args = parser.parse_args()
    logging.disable(logging.CRITICAL)
    try:
        report = asyncio.run(execute(args))
        if args.output:
            private_json(args.output, report)
        else:
            print(json.dumps(report, indent=2))
        rows = report.get("results", [report]) if isinstance(report, dict) else []
        if isinstance(report, dict):
            rows += report.get("checks", [])
        code = (
            1
            if any(r.get("status") == "FAIL" for r in rows)
            else 3
            if any(r.get("status") in ("BLOCKED", "NOT TESTED") for r in rows)
            else 0
        )
        if args.debug:
            print(
                json.dumps({"mode": "mock" if args.mock else "network", "exit_code": code}),
                file=sys.stderr,
            )
    except Exception:  # noqa: BLE001 -- redact errors at the client output boundary
        print(
            json.dumps(
                {
                    "status": "BLOCKED",
                    "classification": "configuration_or_connection_error",
                    "hint": "Check endpoint, token expiry, TLS trust and server availability; raw errors withheld.",
                }
            )
        )
        code = 2
    raise SystemExit(code)


if __name__ == "__main__":
    main()
