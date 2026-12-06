"""Narrow, exact read-intent recognition; complex questions stay with the planner."""

import re
from datetime import date
from typing import Any

from sap_fica_mcp.clients.response_view import ALIASES, fallback_columns

ITEM_REQUEST = re.compile(
    r"(?:can you\s+)?(?:please\s+)?(?:fetch|show|get|retrieve)\s+"
    r"(?:ca\s+)?(?:line|open)\s+items\s+(?:with\s+)?(?:(?:only|just)\s+)?"
    r"(?P<fields>[a-z_ ,]+?)\s+(?:only\s+)?for\s+(?:ca|contract account)\s+"
    r"(?P<account>[0-9]{1,12})\s+as of\s+(?P<date>\d{4}-\d{2}-\d{2})[?.]?",
    re.IGNORECASE,
)


def exact_item_calls(
    question: str, accounts: list[str], tools: dict[str, Any]
) -> list[dict[str, Any]] | None:
    name = "get_fica_open_items"
    if name not in tools:
        return None
    from sap_fica_mcp.clients.analysis_intent import active_request
    from sap_fica_mcp.clients.chat import ACCOUNT, PARTNER

    intent = active_request(question)
    stripped = ACCOUNT.sub("", PARTNER.sub("", intent))
    stripped = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", stripped)
    stripped = re.sub(r"\b(?:for|the|as of|on|and)\b", " ", stripped, flags=re.IGNORECASE)
    stripped = " ".join(re.sub(r"[,?.]", " ", stripped).split())
    simple = re.fullmatch(
        r"(?:(?:can you|please)\s+)?(?:(?:show|fetch|get|retrieve)\s+)?(?:open(?:\s+line)?|line)\s+items",
        stripped,
        re.IGNORECASE,
    )
    if simple and len(accounts) == 1:
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question)
        # Prefer selectors in the active request, then human clarification context.
        partners = list(dict.fromkeys(PARTNER.findall(intent) or PARTNER.findall(question)))
        explicit_accounts = ACCOUNT.findall(intent)
        if (
            dates
            and len(partners) <= 1
            and (not explicit_accounts or set(explicit_accounts) == set(accounts))
        ):
            try:
                date.fromisoformat(dates[-1])
            except ValueError:
                return None
            args = {"contract_account": accounts[0], "key_date": dates[-1]}
            if partners:
                args["business_partner"] = partners[0]
            return [{"name": name, "args": args}]
    latest = " ".join(question.split("Latest user request:\n")[-1].split())
    plain = re.fullmatch(
        r"(?:can you\s+)?(?:please\s+)?(?:fetch|show|get|retrieve)\s+"
        r"(?:ca\s+)?(?:line|open)\s+items\s+for\s+(?:ca|contract account)\s+"
        r"(?P<account>[0-9]{1,12})\s+as of\s+(?P<date>\d{4}-\d{2}-\d{2})[?.]?",
        latest,
        re.IGNORECASE,
    )
    if plain and accounts == [plain["account"]]:
        try:
            date.fromisoformat(plain["date"])
        except ValueError:
            return None
        return [
            {
                "name": name,
                "args": {"contract_account": plain["account"], "key_date": plain["date"]},
            }
        ]
    if "fields" not in tools[name].inputSchema.get("properties", {}):
        return None
    match = ITEM_REQUEST.fullmatch(latest)
    if not match and "Latest user request:\n" in question:
        followup = re.fullmatch(
            r"(?:for\s+(?:ca|contract account)\s+(?P<account>[0-9]{1,12})\s+)?"
            r"as of\s+(?P<date>\d{4}-\d{2}-\d{2})[?.]?",
            latest,
            re.IGNORECASE,
        )
        if followup:
            previous = question.split("Latest user request:\n")[0].splitlines()
            for line in reversed(previous):
                original = ITEM_REQUEST.fullmatch(" ".join(line.split()))
                if original and len(accounts) == 1:
                    if followup["account"] and followup["account"] != accounts[0]:
                        return None
                    latest = (
                        f"Fetch line items with only {original['fields']} for CA {accounts[0]} "
                        f"as of {followup['date']}"
                    )
                    match = ITEM_REQUEST.fullmatch(latest)
                    break
    if not match or accounts != [match["account"]]:
        return None
    fields = fallback_columns(latest)
    # Every part of the field clause must be understood; no silent filter/sort loss.
    remaining = match["fields"]
    for pattern in ALIASES.values():
        remaining = re.sub(pattern, "", remaining, flags=re.IGNORECASE)
    remaining = re.sub(
        r"\b(?:and|fields|columns|only|amounts?)\b|[,\s]", "", remaining, flags=re.IGNORECASE
    )
    if remaining or not fields:
        return None
    try:
        date.fromisoformat(match["date"])
    except ValueError:
        return None
    return [
        {
            "name": name,
            "args": {
                "contract_account": match["account"],
                "key_date": match["date"],
                "fields": fields,
            },
        }
    ]


def attach_item_fields(plan: dict[str, Any], tools: dict[str, Any]) -> dict[str, Any]:
    calls = plan.get("calls")
    if not isinstance(calls, list):
        return plan
    for call in calls:
        if not isinstance(call, dict) or call.get("name") != "get_fica_open_items":
            continue
        tool = tools.get(call["name"])
        args = call.get("args")
        if tool is None or not isinstance(args, dict):
            continue
        if plan.get("reset_fields"):
            args.pop("fields", None)
            plan["display_columns"] = []
            continue
        if "fields" not in tool.inputSchema.get("properties", {}):
            continue
        if plan.get("display_columns") and (plan.get("explicit_columns") or "fields" not in args):
            args["fields"] = list(plan["display_columns"])
        if args.get("fields") and isinstance(args["fields"], list):
            plan["display_columns"] = args["fields"]
    return plan
