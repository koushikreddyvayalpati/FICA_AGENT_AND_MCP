"""A short, evidence-based explanation with a hard total word budget."""

from collections import Counter
from typing import Any

from sap_fica_mcp.clients.status_display import timing

WORD_LIMIT = 40


def brief_explanation(answer: dict[str, Any], checks: list[dict[str, Any]]) -> str:
    if answer.get("analysis_kind") == "customer_behavior":
        from sap_fica_mcp.clients.customer_behavior import behavior_summary

        return behavior_summary(answer.get("sources", []))
    sentences = []
    sources = answer.get("sources", [])
    if any(r.get("safe_reason") == "account_wide_read_required" for r in sources):
        sentences.append(
            "Security deposits require account-wide read permission; ask your administrator to review access."
        )
    if any(r.get("status") != "PASS" for r in sources):
        sentences.append("Some reads failed; available results are incomplete.")
    if any(
        r.get("output", {}).get("truncated") for r in sources if isinstance(r.get("output"), dict)
    ):
        sentences.append("Partial list: displayed items are not the full account total.")
    if any(c["status"] == "DIFFERENCE" for c in checks):
        sentences.append("Item totals differ from reported balances; the cause is unconfirmed.")
    elif any(c["status"] == "NOT_COMPARABLE" for c in checks):
        sentences.append(
            "These sources cannot be reliably reconciled with the available selection."
        )
    elif checks:
        sentences.append("Complete item totals match the reported balances by currency.")
    multi = len(answer.get("requested_accounts", [])) > 1
    ordered = sorted(sources, key=lambda r: r.get("source_tool") == "get_contract_account")
    for source in ordered:
        if source.get("status") != "PASS" or not isinstance(source.get("output"), dict):
            continue
        output = source["output"]
        prefix = (
            f"CA {source.get('requested_account', output.get('contract_account', 'unknown'))}: "
            if multi
            else ""
        )
        if source["source_tool"] in {"get_fica_open_items", "get_fica_balance_breakdown"}:
            rows = output.get("items", [])
            if not rows:
                sentences.append(
                    prefix + "No matching items returned; this does not imply a zero balance."
                )
                continue
            sentences.append(prefix + f"{len(rows)} open items returned.")
            statuses = Counter(timing(row, output.get("key_date")) for row in rows)
            labels = [
                f"{count} {status[0].lower()}" for status, count in statuses.items() if status
            ]
            if labels:
                sentences.append("; ".join(labels).capitalize() + ".")
            elif source.get("selection", {}).get("fields"):
                sentences.append("Only the requested fields are shown.")
        elif source["source_tool"] in {"get_fica_open_balance", "get_fica_due_balance"}:
            label = "Open" if source["source_tool"] == "get_fica_open_balance" else "Due"
            if output.get("record_status") == "no_records":
                sentences.append(prefix + "No balance records returned; zero cannot be inferred.")
            for balance in output.get("balances", []):
                sentences.append(
                    prefix
                    + f"{label}: {balance['currency']} {balance['amount']} as of {output.get('key_date', 'the requested date')}."
                )
        elif source["source_tool"] in {"list_fica_documents", "get_fica_document_items"}:
            rows = output.get("records", [])
            if not rows:
                sentences.append(prefix + "No matching document items returned.")
            else:
                documents = len({r["CADocumentNumber"] for r in rows})
                sentences.append(
                    prefix + f"{len(rows)} items across {documents} documents returned."
                )
                counts = Counter(r.get("CAClearingStatus") for r in rows)
                sentences.append(
                    f"{counts['']} open; {counts['9']} cleared; "
                    f"{sum(v for k, v in counts.items() if k not in ('', '9'))} unrecognized status."
                )
                due_dates = Counter(r.get("CANetDueDate") for r in rows if r.get("CANetDueDate"))
                if due_dates:
                    due, count = due_dates.most_common(1)[0]
                    if count > 1:
                        sentences.append(f"{count} items share due date {due}.")
                sentences.append("Clearing alone does not establish payment behavior.")
        elif source["source_tool"] == "get_fica_aging":
            sentences.append(
                prefix
                + "Aging groups signed amounts by net due date, separately for each currency."
            )
        elif source["source_tool"] == "get_contract_account":
            sentences.append(prefix + "Account details and visible partner relationships returned.")
    result: list[str] = []
    count = 0
    for sentence in dict.fromkeys(sentences):
        words = len(sentence.split())
        if count + words <= WORD_LIMIT:
            result.append(sentence)
            count += words
    return " ".join(result)
