"""Explicit BP master-data requests, independent of contract-account context."""

import re
from datetime import date
from typing import Any

from sap_fica_mcp.clients.chat import ACCOUNT, PARTNER


def business_partner_plan(question: str) -> dict[str, Any] | None:
    latest = question.rsplit("Latest user request:\n", 1)[-1]
    if not re.search(r"\b(?:bp|bps|business\s+partners?)\b", latest, re.IGNORECASE):
        return None
    if "Latest user request:\n" in question:
        # Bare selector replies continue a pending request; explicit "get ... info"
        # starts a new BP master-data request even after financial conversation.
        remainder = ACCOUNT.sub("", PARTNER.sub("", latest)).strip(" ,.;")
        previous = question.rsplit("Latest user request:\n", 1)[0]
        if not remainder and re.search(
            r"\b(?:balance|items?|documents?|invoices?|payments?|dunning|aging|ageing|creditworthiness|deposits?)\b",
            previous,
            re.IGNORECASE,
        ):
            return None
    # A BP selector in a financial/account request must not turn it into a master read.
    if re.search(
        r"\b(?:balance|due|open|items?|documents?|invoices?|payments?|dunning|aging|ageing|creditworthiness|deposits?|compare|comparison)\b",
        latest,
        re.IGNORECASE,
    ):
        return None
    if re.search(r"\b(?:analy\w*|analay\w*|review|behav\w*)\b", latest, re.IGNORECASE):
        return None
    listing = bool(
        re.search(r"\b(?:list|top|first|business\s+partners|bps)\b", latest, re.IGNORECASE)
    )
    if listing:
        args: dict[str, Any] = {"top": 10}
        top = re.search(r"\b(?:top|first)\s+(\d+)\b", latest, re.IGNORECASE)
        if top:
            args["top"] = int(top[1])
        if not 1 <= args["top"] <= 100:
            return {"reason": "How many Business Partners should I list (1–100)?"}
        dates = re.findall(r"\b\d{4}-\d{2}-\d{2}\b", latest)
        if dates or re.search(r"\b(?:between|from|created|date)\b", latest, re.IGNORECASE):
            try:
                if len(dates) != 2 or date.fromisoformat(dates[0]) > date.fromisoformat(dates[1]):
                    raise ValueError()
            except ValueError:
                return {"reason": "Provide both creation dates as YYYY-MM-DD, start then end."}
            args.update(created_from=dates[0], created_to=dates[1])
        return {"calls": [{"name": "list_business_partners", "args": args}]}
    partners = list(dict.fromkeys(PARTNER.findall(latest)))
    accounts = list(dict.fromkeys(ACCOUNT.findall(latest)))
    if len(partners) > 1 or len(accounts) > 1:
        return {"reason": "Please select one BP or one Contract Account for this lookup."}
    if not partners and not accounts:
        return {"reason": "Which Business Partner ID would you like me to look up?"}
    args = {"business_partner": partners[0]} if partners else {"contract_account": accounts[0]}
    if partners and accounts:
        args["contract_account"] = accounts[0]
    return {"calls": [{"name": "get_business_partner", "args": args}]}
