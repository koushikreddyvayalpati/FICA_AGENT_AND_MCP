"""Exact cross-source checks; refuse ambiguous joins or incomplete item totals."""

from collections import defaultdict
from decimal import Decimal, localcontext
from typing import Any

IDENTITY = (
    "contract_account",
    "business_partner",
    "company_code",
    "document",
    "bp_item",
    "sub_item",
    "repetition_item",
)


def reconcile_sources(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []
    successful = [
        r for r in results if r.get("status") == "PASS" and isinstance(r.get("output"), dict)
    ]
    items = [r for r in successful if r["source_tool"] == "get_fica_open_items"]
    balances = [
        r
        for r in successful
        if r["source_tool"] in {"get_fica_open_balance", "get_fica_due_balance"}
    ]
    for item_source in items:
        data = item_source["output"]
        for balance_source in balances:
            balance = balance_source["output"]
            if data.get("contract_account") != balance.get("contract_account"):
                continue
            base = {
                "contract_account": data.get("contract_account"),
                "key_date": data.get("key_date"),
                "source": "get_fica_open_items + " + balance_source["source_tool"],
            }
            reason = incomparable(item_source, balance_source)
            if reason:
                checks.append({**base, "status": "NOT_COMPARABLE", "explanation": reason})
                continue
            field = (
                "open_amount"
                if balance_source["source_tool"] == "get_fica_open_balance"
                else "due_amount"
            )
            with localcontext() as context:
                context.prec = 48
                totals: dict[str, Decimal] = defaultdict(Decimal)
                for row in data["items"]:
                    totals[row["currency"]] += Decimal(row[field])
                # A missing currency in either source is missing evidence, never inferred zero.
                reported = {row["currency"]: row["amount"] for row in balance["balances"]}
                for currency in sorted(totals.keys() | reported.keys()):
                    if currency not in totals or currency not in reported:
                        checks.append(
                            {
                                **base,
                                "currency": currency,
                                "status": "NOT_COMPARABLE",
                                "explanation": "Currency is absent from one source; no zero was inferred.",
                            }
                        )
                        continue
                    difference = totals[currency] - Decimal(reported[currency])
                    checks.append(
                        {
                            **base,
                            "currency": currency,
                            "metric": field,
                            "reported_amount": reported[currency],
                            "item_total": format(totals[currency], "f"),
                            "difference": format(difference, "f"),
                            "status": "MATCH" if difference == 0 else "DIFFERENCE",
                            "explanation": "Complete selected item total matches the reported balance."
                            if difference == 0
                            else "Complete selected item total differs from the reported balance. "
                            "Review source selection and retrieval timing; the cause is not established.",
                        }
                    )
    return checks


def incomparable(items: dict[str, Any], balance: dict[str, Any]) -> str | None:
    left, right = items["output"], balance["output"]
    if items.get("selection", {}).get("fields"):
        return "This is a field-selected item response; request full items for reconciliation."
    selections = [items.get("selection", {}), balance.get("selection", {})]
    if not all(s.get("contract_account") and s.get("key_date") for s in selections):
        return "Verified request selections are unavailable; no item total was compared."
    keys = ("contract_account", "business_partner", "key_date")
    if any(selections[0].get(k) != selections[1].get(k) for k in keys) or (
        selections[0].get("include_statistical", False)
        != selections[1].get("include_statistical", False)
    ):
        return "Account, BP, date or statistical selections differ."
    if any(
        data.get("contract_account") != selections[i]["contract_account"]
        or data.get("key_date") != selections[i]["key_date"]
        for i, data in enumerate((left, right))
    ):
        return "Returned account or key date does not match the requested selection."
    if (
        left.get("truncated") is not False
        or not isinstance(left.get("items"), list)
        or left.get("total_item_count") != len(left["items"])
    ):
        return "The item list is incomplete or its completeness is unknown; it cannot establish an account total."
    if not left["items"] or right.get("record_status") == "no_records" or not right.get("balances"):
        return "One source has no records; this is not evidence of a zero balance."
    if right.get("completeness") != "complete":
        return "Balance completeness is not confirmed."
    bp = right.get("business_partner")
    if not bp or any(row.get("business_partner") != bp for row in left["items"]):
        return "Business-partner scope cannot be matched across the sources."
    if len({b["currency"] for b in right["balances"]}) != len(right["balances"]):
        return "Duplicate balance currencies prevent an unambiguous comparison."
    identities = [tuple(row.get(k) for k in IDENTITY) for row in left["items"]]
    if any(None in identity for identity in identities) or len(set(identities)) != len(identities):
        return "Missing or duplicate compound item identifiers prevent a reliable total."
    if any(row["contract_account"] != left["contract_account"] for row in left["items"]):
        return "Item account scope does not match the returned account."
    if any(
        row.get("clearing_status") == "9"
        or (row.get("statistical") and not selections[0].get("include_statistical", False))
        for row in left["items"]
    ):
        return "Items do not match the open-item/statistical selection."
    return None
