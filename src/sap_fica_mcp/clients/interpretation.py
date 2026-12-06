"""Evidence-based FI-CA interpretation, independent of the tool-selecting model."""

from decimal import Decimal, localcontext
from typing import Any


def interpret_results(results: list[dict[str, Any]]) -> list[dict[str, str]]:
    insights: list[dict[str, str]] = []

    def add(source: str, explanation: str, next_step: str) -> None:
        insights.append({"source": source, "explanation": explanation, "next_step": next_step})

    successful = [
        r for r in results if r.get("status") == "PASS" and isinstance(r.get("output"), dict)
    ]
    for result in results:
        if result.get("status") != "PASS":
            add(
                result["source_tool"],
                "This read failed, so it cannot establish a balance or confirm that records are absent.",
                "Resolve the reported retrieval error before drawing conclusions from this source.",
            )
    for result in successful:
        tool, output = result["source_tool"], result["output"]
        if output.get("record_status") == "no_records":
            add(
                tool,
                "No matching records were returned for this selection. This is not evidence "
                "of a zero balance or a nonexistent account.",
                "Confirm the account, business partner, date, and authorized selection.",
            )
            continue
        if tool in {"get_fica_open_balance", "get_fica_due_balance"}:
            for balance in output.get("balances", []):
                amount = Decimal(balance["amount"])
                value = f"{balance['currency']} {balance['amount']}"
                scope = f"for CA {output.get('contract_account', 'unspecified')} as of {output.get('key_date', 'unspecified')}"
                if amount < 0:
                    explanation = (
                        f"The signed {value} balance {scope} is net credit in this selection. "
                    )
                    explanation += (
                        "It does not by itself establish a refundable payment or available cash."
                    )
                    next_step = "Review the underlying debit and credit items before deciding on clearing or refund action."
                elif amount == 0:
                    explanation = f"The returned net balance is {value} {scope}. Offsetting items may still exist."
                    next_step = "Inspect open items if you need to confirm whether individual debit and credit items remain."
                elif tool == "get_fica_due_balance":
                    explanation = f"SAP reports {value} due {scope}. Due amounts are not necessarily all overdue."
                    next_step = "Use aging and item due dates to distinguish due-today items from overdue items before collection review."
                else:
                    explanation = f"SAP reports {value} outstanding {scope}. This alone does not show how much is due or overdue."
                    next_step = "Compare the due balance using the same date and selection; use aging for overdue exposure."
                add(tool, explanation, next_step)
        elif tool == "get_fica_aging":
            labels = {
                "not_overdue": "due today or later",
                "1_30": "1–30 days overdue",
                "31_60": "31–60 days overdue",
                "61_90": "61–90 days overdue",
                "over_90": "more than 90 days overdue",
            }
            for bucket in output.get("buckets", []):
                label = labels.get(bucket["bucket"], bucket["bucket"])
                add(
                    tool,
                    f"{bucket['currency']} {bucket['amount']} is assigned to {label} "
                    "based on net due dates. Bucket amounts are signed net values; credits can offset debits. "
                    "This aging classification does not replace SAP's due balance.",
                    "Review underlying items and applicable dispute or collection restrictions before taking action.",
                )
        elif tool in {"get_fica_open_items", "get_fica_balance_breakdown"}:
            rows = output.get("items", [])
            if not rows:
                add(
                    tool,
                    "No matching line items were returned for this account and date. "
                    "This does not establish a zero balance or that the account does not exist.",
                    "Check the requested date, account and statistical selection if records were expected.",
                )
                continue
            explanation = f"This response shows {len(rows)} item rows for the requested selection. "
            if output.get("truncated"):
                explanation += (
                    "The list is truncated and cannot establish the full account balance."
                )
            elif all("document" in row for row in rows):
                explanation += "Document identifiers are available for item investigation."
            else:
                explanation += (
                    "Only the selected fields are shown; document identifiers were not requested."
                )
            add(
                tool,
                explanation,
                "Use the balance tools for account totals; inspect individual due dates and signed amounts to explain specific items.",
            )
        elif tool == "get_contract_account":
            add(
                tool,
                "These details describe the returned account and visible business-partner relationships. "
                "Master data alone does not establish financial exposure or payment behavior.",
                "Use the appropriate business partner and an explicit key date for a balance review.",
            )

    opens = [r["output"] for r in successful if r["source_tool"] == "get_fica_open_balance"]
    dues = [r["output"] for r in successful if r["source_tool"] == "get_fica_due_balance"]
    scope_keys = ("contract_account", "business_partner", "key_date", "include_statistical")
    for opened in opens:
        for due in dues:
            # Do not compare unknown or differing selections, or empty responses.
            if (
                any(k not in opened or k not in due for k in scope_keys)
                or not opened.get("contract_account")
                or not opened.get("key_date")
                or any(opened[k] != due[k] for k in scope_keys)
                or opened.get("record_status") == "no_records"
                or due.get("record_status") == "no_records"
            ):
                continue
            for ob in opened.get("balances", []):
                matches = [db for db in due.get("balances", []) if db["currency"] == ob["currency"]]
                if len(matches) != 1:
                    continue
                with localcontext() as context:
                    context.prec = 40
                    difference = Decimal(ob["amount"]) - Decimal(matches[0]["amount"])
                add(
                    "get_fica_open_balance + get_fica_due_balance",
                    f"For CA {opened['contract_account']} as of {opened['key_date']}, "
                    f"{ob['currency']} open minus due is {difference:f} using the same BP and statistical selection. "
                    "This is a calculated net difference, not an overdue amount or proof of future payment timing.",
                    "Reconcile the difference against item due dates and signed credits if you need to explain its composition.",
                )
    return insights
