"""Bounded read workflow; SAP evidence never becomes planner instructions."""

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any, TypedDict

from jsonschema import Draft202012Validator

from sap_fica_mcp.clients.dates import normalize_dates, resolve_dates
from sap_fica_mcp.clients.presentation import render_results
from sap_fica_mcp.clients.progress import progress, workflow_deadline

FINANCIAL = frozenset(
    {
        "get_fica_open_balance",
        "get_fica_due_balance",
        "get_fica_open_items",
        "get_fica_balance_breakdown",
        "get_fica_aging",
    }
)
TRANSIENT = frozenset(
    {"SAPTimeoutError", "SAPConnectionError", "SAPServiceUnavailable", "timeout_or_cancelled"}
)


class WorkflowState(TypedDict, total=False):
    question: str
    field_notes: list[str]
    display_columns: list[str]
    calls: list[dict[str, Any]]
    results: list[dict[str, Any]]
    index: int
    attempts: int
    repaired: bool
    repair: str
    route: str
    answer: dict[str, Any]
    current: dict[str, Any]
    review: str


def _clarification(message: str, kind: str = "clarification_required") -> dict[str, Any]:
    return {"status": "NOT TESTED", "grounded": False, "retrieval_status": kind, "reason": message}


async def execute_workflow(
    plan: Callable[[Any], Awaitable[Any]],
    consumer: Any,
    question: str,
    accounts: list[str],
    approved: Any,
    max_calls: int,
    use_graph: bool,
    expected_bp_calls: list[dict[str, Any]] | None = None,
    *,
    retry_tool_reads: bool = True,
) -> dict[str, Any]:
    """Same bounded state transitions for CLI and LangGraph; no hidden recursive plans."""
    question = resolve_dates(question)
    deadline = min(time.monotonic() + 75, workflow_deadline.get() or float("inf"))

    async def planning(state: WorkflowState) -> dict[str, Any]:
        try:
            async with asyncio.timeout(max(0.001, deadline - time.monotonic())):
                return dict(await plan(state))
        except TimeoutError:
            return {
                "calls": [],
                "answer": {
                    "status": "FAIL",
                    "grounded": False,
                    "classification": "planning_timeout",
                    "reason": "Planning timed out. Please retry.",
                },
            }

    async def validate(state: WorkflowState) -> dict[str, Any]:
        progress(
            "validation_plan", "running", "Checking account scope, dates, schemas and read coverage"
        )
        if state.get("answer"):
            return {"route": "finish"}
        calls = state.get("calls")
        if not calls:
            if not state.get("repaired"):
                return {"route": "repair"}
            return {
                "route": "finish",
                "answer": _clarification(
                    "I could not map this request to an available read tool. "
                    "Please name the data needed (for example, open line items). "
                    "Previously supplied accounts and dates are retained."
                ),
            }
        violation = None
        if not isinstance(calls, list):
            violation = (
                "invalid_tool_plan",
                "The planner returned an invalid read plan. Please retry the request.",
            )
        elif len(calls) > max_calls * max(1, len(accounts)):
            violation = (
                "tool_budget_exceeded",
                "The planned reads exceed the request's tool budget. Request fewer operations or accounts.",
            )
        else:
            for call in calls:
                if (
                    not isinstance(call, dict)
                    or not isinstance(call.get("args"), dict)
                    or not isinstance(call.get("name"), str)
                ):
                    violation = (
                        "invalid_tool_arguments",
                        "The planner returned malformed tool arguments. No SAP read was made.",
                    )
                elif call["name"] not in consumer.tools:
                    violation = (
                        "tool_not_discovered",
                        "The planned tool is not available on the connected MCP server. Refresh tools after restarting the server.",
                    )
                elif call["name"] not in approved or not consumer.approved(call["name"]):
                    violation = (
                        "tool_not_approved",
                        "The planned tool is not in the agent's approved read tools. Check MCP_APPROVED_TOOLS and restart the agent UI.",
                    )
                elif expected_bp_calls is not None:
                    if call not in expected_bp_calls or call["name"] not in {
                        "get_business_partner",
                        "list_business_partners",
                    }:
                        violation = (
                            "bp_selection_mismatch",
                            "The planned BP read does not match the requested selection. No SAP read was made.",
                        )
                elif call["args"].get("contract_account") not in accounts:
                    violation = (
                        "account_scope_mismatch",
                        "The planner omitted or changed the confirmed Contract Account. No SAP read was made. Retry with CA, BP and date in one request.",
                    )
                if violation:
                    break
        if violation:
            return {
                "route": "finish",
                "answer": {
                    "status": "BLOCKED",
                    "grounded": False,
                    "classification": violation[0],
                    "reason": violation[1],
                },
            }
        if any(
            sum(c["args"].get("contract_account") == ca for c in calls) > max_calls
            for ca in accounts
        ):
            return {
                "route": "finish",
                "answer": {
                    "status": "BLOCKED",
                    "grounded": False,
                    "reason": "Per-account tool budget exceeded",
                },
            }
        # Identical reads add no evidence. Keep each requested selection once.
        unique = {json.dumps([c["name"], c["args"]], sort_keys=True): c for c in calls}
        calls = list(unique.values())
        coverage = [
            {c["name"] for c in calls if c["args"].get("contract_account") == ca} for ca in accounts
        ]
        if not all(coverage) or (len(accounts) > 1 and any(c != coverage[0] for c in coverage)):
            if not state.get("repaired"):
                return {"route": "repair"}
            return {
                "route": "finish",
                "answer": _clarification(
                    "Could not build a complete comparison for all requested accounts. "
                    "Specify the data to compare, key date, and any account-specific BPs."
                ),
            }
        for call in calls:
            name, args = call["name"], call["args"]
            for date_key in ("key_date", "from_date", "to_date"):
                if isinstance(args.get(date_key), str):
                    args[date_key] = normalize_dates(args[date_key])
            if name == "list_fica_documents":
                supplied_dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question)
                for endpoint in ("from_date", "to_date"):
                    if args.get(endpoint) not in supplied_dates:
                        return {
                            "route": "finish",
                            "answer": _clarification(
                                f"Please provide a valid posting-date {endpoint} (for example, 2026-11-01) "
                                "for the document list."
                            ),
                        }
            if name in FINANCIAL and consumer.mode != "mock":
                value = args.get("key_date")
                try:
                    date.fromisoformat(value)
                except (ValueError, TypeError):
                    return {
                        "route": "finish",
                        "answer": _clarification(
                            "What key date (YYYY-MM-DD) should I use for the financial reads?"
                        ),
                    }
                if value not in re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question):
                    return {
                        "route": "finish",
                        "answer": _clarification(
                            "Please explicitly provide the key date (YYYY-MM-DD); I will not assume a date."
                        ),
                    }
            errors = list(Draft202012Validator(consumer.tools[name].inputSchema).iter_errors(args))
            if errors:
                return {
                    "route": "finish",
                    "answer": _clarification(
                        f"The inputs for {name} do not match its schema. Please clarify the account, "
                        "date, BP and requested selection."
                    ),
                }
        if len(accounts) > 1:
            for name in coverage[0]:
                selections = [c["args"] for c in calls if c["name"] == name]
                if any(
                    (
                        c.get("key_date"),
                        c.get("include_statistical", False),
                        c.get("from_date"),
                        c.get("to_date"),
                    )
                    != (
                        selections[0].get("key_date"),
                        selections[0].get("include_statistical", False),
                        selections[0].get("from_date"),
                        selections[0].get("to_date"),
                    )
                    for c in selections
                ):
                    return {
                        "route": "finish",
                        "answer": {
                            "status": "BLOCKED",
                            "grounded": False,
                            "reason": "Comparison requires matching dates and statistical selection",
                        },
                    }
        # Resolve requested master-data reads before dependent financial reads.
        calls.sort(key=lambda c: c["name"] != "get_contract_account")
        progress("validation_plan", "complete", "Read plan validated")
        return {"calls": calls, "results": [], "index": 0, "attempts": 0, "route": "read"}

    async def repair(state: WorkflowState) -> dict[str, Any]:
        progress("plan_repair", "running", "Completing account and tool coverage")
        return {
            "repaired": True,
            "repair": "The previous plan contained no executable reads, omitted accounts, or used "
            "different tools. Select real SAP reads using the supplied account/date and any fields "
            "supported by the tool schema. Create identical coverage for every requested account. "
            "If necessary information is missing, emit no calls.",
        }

    async def read(state: WorkflowState) -> dict[str, Any]:
        index = state["index"]
        call = state["calls"][index]
        args = dict(call["args"])
        ca = args.get("contract_account")
        if call["name"] in FINANCIAL and not args.get("business_partner"):
            masters = [
                r
                for r in state["results"]
                if r["source_tool"] == "get_contract_account"
                and r.get("requested_account") == ca
                and r["status"] == "PASS"
            ]
            for master in masters:
                output = master.get("output") or {}
                partners = set(output.get("business_partners", []))
                partners.update(
                    p.get("business_partner")
                    for p in output.get("partners", [])
                    if p.get("contract_account") == ca
                )
                partners = {
                    p for p in partners if isinstance(p, str) and re.fullmatch(r"[0-9]{1,10}", p)
                }
                if len(partners) > 1:
                    return {
                        "review": f"For CA {ca}, which Business Partner should I use: "
                        + ", ".join(sorted(partners))
                        + "? Reply with CA and BP together.",
                        "route": "finish",
                    }
                if len(partners) == 1:
                    args["business_partner"] = next(iter(partners))
        progress(
            f"tool_{index}",
            "running",
            f"{'CA ' + ca if ca else 'Business Partner'}: retrieving {call['name']}",
        )
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            result = {
                "source_tool": call["name"],
                "status": "FAIL",
                "grounded": False,
                "classification": "workflow_deadline",
                "output": None,
            }
        else:
            try:
                async with asyncio.timeout(min(remaining, consumer.timeout)):
                    result = await consumer.call(call["name"], args)
            except TimeoutError:
                result = {
                    "source_tool": call["name"],
                    "status": "FAIL",
                    "grounded": False,
                    "classification": "SAPTimeoutError",
                    "output": None,
                }
        # Scope is server-side evidence, not a new user instruction or a model tool argument.
        result = {
            **result,
            "requested_account": ca,
            "selection": args,
            "attempts": state.get("attempts", 0) + 1,
        }
        retry = (
            retry_tool_reads
            and result["status"] == "FAIL"
            and result.get("classification") in TRANSIENT
            and state.get("attempts", 0) == 0
            and deadline - time.monotonic() > 0.25
        )
        return {"current": result, "route": "retry" if retry else "record"}

    async def retry(state: WorkflowState) -> dict[str, Any]:
        progress(f"tool_{state['index']}", "running", "Temporary read failure; retrying once")
        await asyncio.sleep(0.25)
        return {"attempts": 1}

    async def record(state: WorkflowState) -> dict[str, Any]:
        result = state["current"]
        progress(
            f"tool_{state['index']}",
            "complete" if result["status"] == "PASS" else "failed",
            f"{result['source_tool']}: {result['status']}",
        )
        if result.get("safe_reason") == "multiple_business_partners_select_one":
            return {
                "results": [*state["results"], result],
                "route": "finish",
                "review": f"Which Business Partner should I use for CA {result['requested_account']}? "
                "Reply with CA and BP together.",
            }
        return {
            "results": [*state["results"], result],
            "index": state["index"] + 1,
            "attempts": 0,
            "route": "read" if state["index"] + 1 < len(state["calls"]) else "finish",
        }

    async def finish(state: WorkflowState) -> dict[str, Any]:
        if state.get("answer"):
            return {"answer": state["answer"]}
        results = state.get("results", [])
        progress("evidence", "running", "Checking retrieved evidence and completeness")
        answer = {
            "status": "PASS" if results and all(r["status"] == "PASS" for r in results) else "FAIL",
            "mode": consumer.mode,
            "grounded": bool(results) and all(r["grounded"] for r in results),
            "sources": results,
            "display_columns": state.get("display_columns", []),
            "field_notes": state.get("field_notes", []),
            "requested_accounts": accounts,
            "answer": render_results(results, consumer.mode),
        }
        if state.get("review"):
            answer.update(_clarification(state["review"]))
            answer["answer"] = state["review"] + "\n\n" + str(answer["answer"])
        progress("evidence", "complete", "Available results preserved with source and selection")
        return {"answer": answer}

    nodes = {
        "plan": planning,
        "validate": validate,
        "repair": repair,
        "read": read,
        "retry": retry,
        "record": record,
        "finish": finish,
    }
    fixed = {"plan": "validate", "repair": "plan", "retry": "read"}
    initial: WorkflowState = {"question": question}
    if not use_graph:
        state: Any = dict(initial)
        node = "plan"
        for _ in range(160):
            state.update(await nodes[node](state))
            if node == "finish":
                return dict(state["answer"])
            node = fixed.get(node) or state["route"]
        raise RuntimeError("Workflow transition budget exceeded")
    from langgraph.graph import END, START, StateGraph

    builder = StateGraph(WorkflowState)
    for name, handler in nodes.items():
        builder.add_node(name, handler)
    builder.add_edge(START, "plan")
    for source, target in fixed.items():
        builder.add_edge(source, target)
    for name, routes in {
        "validate": ["repair", "read", "finish"],
        "read": ["retry", "record", "finish"],
        "record": ["read", "finish"],
    }.items():
        builder.add_conditional_edges(name, lambda state: state["route"], {r: r for r in routes})
    builder.add_edge("finish", END)
    result = await builder.compile().ainvoke(initial, {"recursion_limit": 160})
    return dict(result["answer"])
