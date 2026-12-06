"""Display-column helpers; line-item retrieval fields are carried on the real SAP tool."""

import re
from typing import Any

VIEW_TOOL = "set_response_view"
# Legacy formatting responses can still be decoded; this is never offered as a tool.

ALIASES = {
    "due_date": r"\b(?:due[ _]+(?:dates?|data)|payment[ _]+deadline|when[ _]+(?:it[ _]+is[ _]+)?due)\b",
    "due_amount": r"\b(?:due[ _]+amounts?|amounts?[ _]+due|payable[ _]+amounts?)\b",
    "open_amount": r"\b(?:open[ _]+amounts?|outstanding[ _]+(?:amounts?|balance)|remaining[ _]+(?:amounts?|balance)|unpaid[ _]+amounts?)\b",
    "currency": r"\bcurrency\b",
    "document": r"\b(?:document(?:[ _]+(?:numbers?|ids?))?|doc[ _]+(?:numbers?|ids?|no)|document[ _]+reference)\b",
    "business_partner": r"\bbusiness[ _]+partner\b|\bbp\b",
    "company_code": r"\bcompany[ _]+code\b",
    "contract_account": r"\bcontract[ _]+account\b",
    "statistical": r"\bstatistical\b",
    "clearing_status": r"\b(?:(?:clearing|settlement|item)[ _]+status|(?:cleared[ _]+or[ _]+open|open[ _]+or[ _]+cleared)|whether[ _]+(?:it[ _]+is|they[ _]+are)[ _]+cleared)\b",
}


def field_context(question: str) -> str:
    """Use the latest field/data request; a date-only clarification retains that request."""
    parts = question.split("Latest user request:\n")
    latest = parts[-1].strip()
    candidates = [latest]
    if len(parts) > 1:
        candidates.extend(reversed(parts[0].splitlines()))
    for candidate in candidates:
        if re.search(
            r"\b(?:line|open)\s+items\b|\b(?:fields|columns)\b|\b(?:only|just)\b",
            candidate,
            re.IGNORECASE,
        ):
            return candidate
    return latest


def field_clause(question: str) -> str:
    """Normalize whitespace and isolate columns from account/date/row selectors."""
    text = " ".join(field_context(question).lower().split())
    text = re.split(r"\b(?:for\s+(?:ca|contract account)|as of|where)\b", text)[0]
    if re.search(r"\b(?:line|open)\s+items\b", text):
        text = re.split(r"\b(?:line|open)\s+items\b", text, maxsplit=1)[1]
    else:
        text = re.sub(r"^(?:please\s+)?(?:show|display|return|include|use)\s+", "", text)
    return text.strip(" .?")


def default_item_fields(question: str) -> bool:
    context = " ".join(field_context(question).lower().split())
    if re.search(r"\b(?:all|every|default)\s+(?:fields|columns)\b", context):
        return True
    # Only an unqualified item request resets selection. Do not erase model fields
    # just because a field directive uses a different word order or a line break.
    clause = field_clause(question)
    return bool(
        re.search(r"\b(?:line|open)\s+items\b", context)
        and not re.sub(r"\b(?:only|just|please)\b", "", clause).strip()
    )


def fallback_columns(question: str) -> list[str]:
    """Resolve common field labels in prefix/suffix directives and requested order."""
    latest = " ".join(field_context(question).lower().split())
    if re.search(r"\b(?:all|every|default)\s+(?:fields|columns)\b", latest):
        return []
    clause = field_clause(question)
    if not re.search(r"\b(?:only|just|with|fields|columns)\b", clause):
        return []
    matches = [
        (match.start(), match.end(), key)
        for key, pattern in ALIASES.items()
        for match in re.finditer(pattern, clause)
    ]
    # In an open-item field list, bare 'amount' means open_amount. Preserve the
    # established due-date-and-amount shorthand as due_amount, and label defaults.
    for match in re.finditer(r"\bamounts?\b", clause):
        if not any(start <= match.start() < end for start, end, _ in matches):
            key = "due_amount" if any(k == "due_date" for _, _, k in matches) else "open_amount"
            matches.append((match.start(), match.end(), key))
    return list(dict.fromkeys(key for _, _, key in sorted(matches)))


def complete_field_clause(question: str) -> bool:
    clause = field_clause(question)
    for pattern in ALIASES.values():
        clause = re.sub(pattern, "", clause, flags=re.IGNORECASE)
    clause = re.sub(r"\b(?:and|with|only|just|fields|columns|amounts?)\b|[,\s]", "", clause)
    return bool(fallback_columns(question)) and not clause


def field_notes(question: str) -> list[str]:
    clause = field_clause(question)
    if "open_amount" in fallback_columns(question) and not re.search(
        ALIASES["open_amount"], clause
    ):
        return [
            "‘Amount’ is interpreted as open amount for open line items; request ‘due amount’ for that value."
        ]
    return []


def split_view(calls: Any, question: str) -> dict[str, Any]:
    reset = default_item_fields(question)
    columns = [] if reset else fallback_columns(question)
    if not isinstance(calls, list):
        return {
            "calls": calls,
            "display_columns": columns,
            "reset_fields": reset,
            "field_notes": field_notes(question),
            "explicit_columns": complete_field_clause(question),
        }
    reads = []
    for call in calls:
        if isinstance(call, dict) and call.get("name") == VIEW_TOOL:
            args = call.get("args")
            proposed = args.get("columns") if isinstance(args, dict) else None
            if (
                not reset
                and isinstance(proposed, list)
                and len(proposed) <= 20
                and all(
                    isinstance(c, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", c)
                    for c in proposed
                )
            ):
                columns = list(dict.fromkeys(proposed))
        else:
            reads.append(call)
    return {
        "calls": reads,
        "display_columns": columns,
        "reset_fields": reset,
        "field_notes": field_notes(question),
        "explicit_columns": complete_field_clause(question),
    }


def project_sections(sections: list[dict[str, Any]], columns: list[str]) -> None:
    """Project displayed rows only; never modify source objects used for analysis."""
    if not columns:
        return
    for section in sections:
        # Reconciliation and discovery tables retain their own defined semantics.
        if not section.get("source", "").startswith("get_") or section["status"] != "PASS":
            continue
        projected = []
        context = section.get("context", {})
        details = [t for t in section["tables"] if t["title"] == "Scope and details"]
        tables = [t for t in section["tables"] if t["title"] != "Scope and details"]
        if all(c in context for c in columns) or not tables:
            tables = [{"title": "Requested fields", "columns": list(context), "rows": [context]}]
        for table in tables:
            selected = list(columns)
            if (
                any(c == "amount" or c.endswith("_amount") for c in selected)
                and "currency" in table["columns"]
                and "currency" not in selected
            ):
                selected.append("currency")
                section["notes"].append("Currency is included to identify the monetary amounts.")
            missing = [c for c in columns if c not in table["columns"] and c not in context]
            if missing and table["rows"]:
                section["notes"].append("Not returned by this source: " + ", ".join(missing) + ".")
            projected.append(
                {
                    **table,
                    "columns": selected,
                    "rows": [
                        {c: row.get(c, context.get(c)) for c in selected} for row in table["rows"]
                    ],
                }
            )
        section["tables"] = projected
        section["details"] = details
        section["scope"] = {
            k: section.get("context", {}).get(k)
            for k in ("contract_account", "key_date")
            if section.get("context", {}).get(k) is not None
        }
