"""Human labels from validated fields; clearing and due-date timing stay distinct."""

from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any


def timing(row: dict[str, Any], key_date: Any) -> tuple[str, str] | None:
    if row.get("clearing_status") == "9":
        return None
    try:
        due = date.fromisoformat(row["due_date"])
        as_of = date.fromisoformat(key_date)
    except (KeyError, TypeError, ValueError):
        return None
    amount = row.get("open_amount", row.get("due_amount"))
    try:
        number = Decimal(str(amount))
        if not number.is_finite():
            return None
    except (InvalidOperation, ValueError):
        number = None
    if number is not None and number < 0:
        return "Credit", "info"
    if number is not None and number == 0:
        return "Zero selected amount", "neutral"
    if due < as_of:
        return (
            ("Overdue", "danger")
            if number is not None and row.get("clearing_status") == ""
            else ("Due date passed", "neutral")
        )
    if due == as_of:
        return "Due today", "warning"
    return "Not yet due", "neutral"


def clearing_badges(row: dict[str, Any], key_date: Any) -> list[dict[str, str]]:
    code = row.get("clearing_status")
    if code == "9":
        return [
            {
                "label": "Cleared",
                "tone": "success",
                "title": "SAP clearing status 9; clearing does not prove payment.",
            }
        ]
    if code != "":
        return [
            {
                "label": "Unknown",
                "tone": "neutral",
                "title": "Clearing status is absent or unrecognized.",
            }
        ]
    badges = [{"label": "Open", "tone": "info", "title": "SAP clearing status is blank (open)."}]
    due = timing(row, key_date)
    if due:
        badges.append(
            {
                "label": due[0],
                "tone": due[1],
                "title": f"Based on the returned amount and net due date as of {key_date}; separate from clearing status.",
            }
        )
    return badges


def annotate_tables(sections: list[dict[str, Any]]) -> None:
    for section in sections:
        key_date = section.get("context", {}).get("key_date")
        for table in section.get("tables", []):
            field = (
                "CAClearingStatus" if "CAClearingStatus" in table["columns"] else "clearing_status"
            )
            if field not in table["columns"]:
                continue
            table["cell_formats"] = [
                {
                    field: clearing_badges(
                        row if field == "clearing_status" else {"clearing_status": row.get(field)},
                        key_date,
                    )
                }
                for row in table["rows"]
            ]
