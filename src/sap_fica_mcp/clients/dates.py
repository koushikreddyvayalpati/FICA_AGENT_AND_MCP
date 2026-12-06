"""Normalize unambiguous year-first dates without guessing or repairing invalid dates."""

import re
from datetime import date

DATE_TOKEN = re.compile(r"(?<![\w/-])(\d{4})-(\d{1,2})-(\d{1,2})(?![\w/-])")


def normalize_dates(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        try:
            return date(*(int(part) for part in match.groups())).isoformat()
        except ValueError:
            return match.group(0)

    return DATE_TOKEN.sub(replace, text)


MONTHS = {
    name: index
    for index, names in enumerate(
        [
            "jan january",
            "feb february",
            "mar march",
            "apr april",
            "may",
            "jun june",
            "jul july",
            "aug august",
            "sep sept september",
            "oct october",
            "nov november",
            "dec december",
        ],
        1,
    )
    for name in names.split()
}


def resolve_dates(text: str, today: date | None = None) -> str:
    """Resolve explicit relative dates against the server's local request date.

    A month at a range start means its first day; a month at the end means its
    last day. Standalone months and ambiguous numeric dates remain unchanged.
    """
    import calendar

    today = today or date.today()
    text = normalize_dates(text)
    text = re.sub(r"\b(?:present date|current date|today)\b", today.isoformat(), text, flags=re.IGNORECASE)
    names = "|".join(MONTHS)
    pattern = rf"\b(from|since|to|through|until)\s+({names})\s+(\d{{4}})\b"

    def month_endpoint(match: re.Match[str]) -> str:
        connector, month, year = match.groups()
        year_number, month_number = int(year), MONTHS[month.lower()]
        try:
            day = (
                1
                if connector.lower() in {"from", "since"}
                else calendar.monthrange(year_number, month_number)[1]
            )
            value = date(year_number, month_number, day).isoformat()
        except ValueError:
            return match.group(0)
        return f"{connector} {value}"

    return re.sub(pattern, month_endpoint, text, flags=re.IGNORECASE)
