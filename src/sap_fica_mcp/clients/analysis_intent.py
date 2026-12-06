"""Small, explicit analysis workflows; all calls still pass normal authorization guards."""

import re
from typing import Any


def active_request(question: str) -> str:
    parts = question.split("Latest user request:\n")
    latest = parts[-1].strip()
    # Date/account-only replies fill the most recent substantive request.
    topic = re.compile(
        r"\b(?:(?:analy|analay)\w*|review|pattern\w*|behav\w*|documents?|doc|items?|balance|payment|deposit|aging|fetch|show|retrieve|get)\b",
        re.IGNORECASE,
    )
    if topic.search(latest):
        return latest
    if len(parts) > 1:
        for line in reversed(parts[0].splitlines()):
            if topic.search(line):
                return line.strip()
    return latest


def analysis_plan(
    question: str, accounts: list[str], tools: dict[str, Any], max_calls: int = 6
) -> dict[str, Any] | None:
    intent = active_request(question).lower()
    analysis = bool(re.search(r"\b(?:(?:analy|analay)\w*|review|patterns?|behav\w*)\b", intent))
    customer = (
        analysis
        and bool(re.search(r"\b(?:customer|profile|behav\w*)\b", intent))
        and not re.search(r"\b(?:doc|documents?)\b", intent)
    )
    if customer:
        ranges = re.findall(
            r"(\d{4}-\d{2}-\d{2})\s+(?:to|through|until|and)\s+(\d{4}-\d{2}-\d{2})",
            question,
            re.IGNORECASE,
        )
        currencies = re.findall(
            r"\b(?:USD|EUR|GBP|INR|CAD|AUD|JPY|CHF|CNY)\b", question, re.IGNORECASE
        )
        candidates = ["get_fica_payment_history", "list_fica_documents", "get_fica_invoice_items"]
        available = [name for name in candidates if name in tools]
        if not available:
            return {
                "reason": "No approved payment, document-item or invoice tools are available for this analysis."
            }
        if not ranges:
            return {
                "reason": "Provide a start and end date (YYYY-MM-DD, up to 366 days) for customer behavior analysis."
            }
        if not currencies and "list_fica_documents" not in available:
            return {
                "reason": "Provide the display currency, such as USD, for the available payment/invoice reads."
            }
        eligible = [name for name in available if currencies or name == "list_fica_documents"]
        names = eligible[:max_calls]
        unavailable = [name for name in candidates if name not in names]
        start, end = ranges[-1]
        from datetime import date

        try:
            if not 0 <= (date.fromisoformat(end) - date.fromisoformat(start)).days <= 366:
                raise ValueError()
        except ValueError:
            return {
                "reason": "Provide a valid analysis date range of at most 366 days, start before end."
            }
        from sap_fica_mcp.clients.chat import PARTNER

        partners = list(dict.fromkeys(PARTNER.findall(question)))
        calls = []
        for ca in accounts:
            for name in names:
                args = {"contract_account": ca, "from_date": start, "to_date": end}
                if len(accounts) == 1 and len(partners) == 1:
                    args["business_partner"] = partners[0]
                if name != "list_fica_documents":
                    args.update(display_currency=currencies[-1].upper(), limit=100)
                calls.append({"name": name, "args": args})
        return {
            "calls": calls,
            "analysis_kind": "customer_behavior",
            "unavailable_sources": unavailable,
        }
    documents = bool(re.search(r"\b(?:doc|documents?)\b", intent))
    account = bool(re.search(r"\b(?:ca|account)\b", intent))
    listing = documents and bool(re.search(r"\b(?:all|list)\b", intent))
    # Filtered, sorted or field-specific requests require the schema-guided planner.
    if re.search(
        r"\b(?:only|except|exclude|excluding|sort|largest|smallest|overdue|before|after)\b", intent
    ):
        return None
    if not (analysis or listing) or not (documents or account):
        return None
    # Specialized payment/deposit analysis stays with the schema-guided planner.
    if re.search(r"\b(?:payments?|deposits?|dunning|balances?|aging|ageing)\b", intent):
        return None
    if documents:
        names = ["list_fica_documents"]
        ranges = re.findall(
            r"\b(?:(?:from|since)\s+)?(\d{4}-\d{2}-\d{2})\s+(?:to|through|until)\s+(\d{4}-\d{2}-\d{2})\b",
            question,
            re.IGNORECASE,
        )
        if not ranges:
            if re.search(r"\b\d{4}-\d{2}-\d{2}\b", question.split("Latest user request:\n")[-1]):
                return {
                    "reason": "What posting-date range should I use? Specify its start and end, for example from Jan 2026 to today."
                }
            return {
                "reason": "What posting-date range should I use? For example, from Jan 2026 to today."
            }
        start, end = ranges[-1]
        args = {"from_date": start, "to_date": end}
    else:
        names = [
            "get_contract_account",
            "get_fica_open_balance",
            "get_fica_due_balance",
            "get_fica_open_items",
            "get_fica_aging",
        ]
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", question)
        if not dates:
            return {"reason": "What date should I use for the account analysis? You can say today."}
        args = {"key_date": dates[-1]}
    missing = [name for name in names if name not in tools]
    if missing:
        return {
            "reason": "The analysis needs approved tools that are unavailable: "
            + ", ".join(missing)
            + "."
        }
    calls = [
        {
            "name": name,
            "args": {"contract_account": ca, **({} if name == "get_contract_account" else args)},
        }
        for ca in accounts
        for name in names
    ]
    return {"calls": calls}


def workspace_read_plan(question: str, accounts: list[str]) -> list[dict[str, Any]] | None:
    """Exact workspace starters can select tools without sending the question to a model."""
    if len(accounts) != 1:
        return None
    account = accounts[0]
    request = question.rsplit("Latest user request:\n", 1)[-1].strip().rstrip(".")
    scope = {"contract_account": account}
    if re.fullmatch(rf"Show account details for CA {account}", request, re.IGNORECASE):
        return [{"name": "get_contract_account", "args": scope}]

    patterns = (
        ("Compare open and due balances", ("get_fica_open_balance", "get_fica_due_balance"), ""),
        ("Show open items", ("get_fica_open_items",), ", limit 20"),
        ("Show aging", ("get_fica_aging",), ""),
    )
    for prompt, names, limit in patterns:
        match = re.fullmatch(
            rf"{prompt} for CA {account} as of (\d{{4}}-\d{{2}}-\d{{2}}){limit}, excluding statistical items",
            request,
            re.IGNORECASE,
        )
        if match:
            args = {**scope, "key_date": match[1], "include_statistical": False}
            if limit:
                args["limit"] = 20
            return [{"name": name, "args": args} for name in names]
    return None
