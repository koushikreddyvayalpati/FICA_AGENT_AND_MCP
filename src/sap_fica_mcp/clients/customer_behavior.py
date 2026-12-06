"""Bounded observations from payment and item evidence; no invented risk scores."""

from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext
from typing import Any


def behavior_summary(sources: list[dict[str, Any]]) -> str:
    successful = [
        s for s in sources if s.get("status") == "PASS" and isinstance(s.get("output"), dict)
    ]
    evidence = [s for s in successful if s["output"].get("records")]
    if not evidence:
        if successful:
            return (
                "SAP returned no matching records in the successful reads for this selection. Customer behavior cannot be assessed from empty results; this does not establish nonpayment or a zero balance. "
                + (
                    "Other reads failed or were unavailable."
                    if len(successful) < len(sources)
                    else ""
                )
            )
        return "No usable SAP records were retrieved. Customer behavior cannot be assessed yet; review the source errors and availability."
    sentences = []
    if any(s.get("status") != "PASS" for s in sources):
        sentences.append("Some reads failed; this assessment uses only available evidence.")
    if any(isinstance(s.get("output"), dict) and s["output"].get("truncated") for s in sources):
        sentences.append("Results are truncated; these observations cover returned rows only.")
    # These qualifications must remain visible even when the word budget is exhausted.
    sentences.append(
        "Creation dates are not confirmed payment dates; lateness and payment reliability cannot be established from these fields alone."
    )
    for source in sources:
        output = source.get("output")
        if source.get("status") != "PASS" or not isinstance(output, dict):
            continue
        rows = output.get("records", [])
        if not isinstance(rows, list):
            continue
        tool = source.get("source_tool")
        ca = output.get("contract_account") or source.get("requested_account")
        prefix = f"CA {ca}: " if ca else ""
        if tool == "get_fica_payment_history":
            if not rows:
                sentences.append(
                    prefix
                    + "No payment items matched the selection; this does not prove nonpayment."
                )
                continue
            documents = {r.get("CAPaymentDocument") for r in rows if r.get("CAPaymentDocument")}
            dates = sorted({r.get("CreationDate") for r in rows if r.get("CreationDate")})
            sentences.append(
                prefix
                + f"{len(rows)} payment items reference {len(documents)} distinct payment documents."
            )
            if dates:
                sentences.append(f"Recorded creation dates span {dates[0]} to {dates[-1]}.")
            totals: dict[str, Decimal] = {}
            try:
                with localcontext() as context:
                    context.prec = 40
                    for row in rows:
                        value = Decimal(row["AmountInDisplayCurrency"])
                        currency = row["DisplayCurrency"]
                        if not value.is_finite():
                            raise ValueError()
                        totals[currency] = totals.get(currency, Decimal(0)) + value
                for currency, total in sorted(totals.items()):
                    sentences.append(
                        f"Returned item amounts sum to {currency} {total:f}; this is not a payment-header total."
                    )
            except (KeyError, ValueError, TypeError, InvalidOperation):
                sentences.append("Payment-item amounts could not be reliably summarized.")
        elif tool == "list_fica_documents":
            if not rows:
                sentences.append(
                    prefix
                    + "No document items matched; conclusions use the other returned evidence."
                )
                continue
            counts = Counter(r.get("CAClearingStatus") for r in rows)
            sentences.append(
                prefix
                + f"Document evidence contains {counts['9']} cleared and {counts['']} open items; clearing alone does not prove payment."
            )
        elif tool == "get_fica_invoice_items":
            if not rows:
                sentences.append(
                    prefix
                    + "No invoice items matched; conclusions use the other returned evidence."
                )
                continue
            sentences.append(
                prefix
                + f"{len(rows)} invoice items were returned for the selected creation period."
            )
    labels = {
        "get_fica_payment_history": "Payment history",
        "list_fica_documents": "Document items",
        "get_fica_invoice_items": "Invoice items",
    }
    present = {s.get("source_tool") for s in sources}
    absent = [label for name, label in labels.items() if name not in present]
    if absent:
        sentences.append(", ".join(absent) + " unavailable; conclusions use the retrieved sources.")
    # Reserve space for at least one item finding before optional payment metrics.
    findings = [s for s in sentences if "Document evidence" in s or "invoice items were" in s]
    others = [s for s in sentences if s not in findings]
    insertion = next(
        (i for i, s in enumerate(others) if "Recorded creation dates" in s), len(others)
    )
    ordered = others[:insertion] + findings + others[insertion:]
    # Reserve limitations, then lead with actual findings instead of missing-data notices.
    caveats = [
        s
        for s in ordered
        if any(
            term in s
            for term in ("reads failed", "truncated", "not confirmed payment dates", "unavailable")
        )
    ]
    facts = [s for s in ordered if s not in caveats]
    reserved = sum(len(s.split()) for s in caveats)
    selected = []
    words = reserved
    for sentence in facts:
        count = len(sentence.split())
        if words + count <= 100:
            selected.append(sentence)
            words += count
    return " ".join(selected + caveats)
