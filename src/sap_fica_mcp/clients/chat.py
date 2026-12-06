"""Bounded human-only chat context; SAP and assistant text never become planner instructions."""

import re
from typing import Any

ACCOUNT = re.compile(
    r"\b(?:contract\s*account|ca|account)\s*(?:number|no\.?)?\s*[:#=]?\s*([0-9]{1,12})\b",
    re.IGNORECASE,
)
PARTNER = re.compile(
    r"\b(?:business\s*partner|bp)\s*(?:number|no\.?)?\s*[:#=]?\s*([0-9]{1,10})\b", re.IGNORECASE
)


class ChatClarification(ValueError):
    pass


def accounts_in_text(text: str) -> list[str]:
    # Extend explicitly labelled account lists without capturing BP/date/item numbers.
    accounts = []
    for match in ACCOUNT.finditer(text):
        accounts.append(match.group(1))
        tail = text[match.end() :]
        while follow := re.match(
            r"\s*(?:,\s*(?:and\s+)?|and\s+|&\s*|vs\.?\s+|versus\s+)"
            r"(?:CA\s+)?([0-9]{1,12})(?![\w-])",
            tail,
            re.IGNORECASE,
        ):
            accounts.append(follow.group(1))
            tail = tail[follow.end() :]
    if not accounts:
        without_bp = PARTNER.sub("", text)
        without_dates = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "", without_bp)
        accounts = re.findall(r"(?<![\w-])[0-9]{6,12}(?![\w-])", without_dates)
    accounts = list(dict.fromkeys(accounts))
    if len(accounts) > 3:
        raise ChatClarification("Please compare at most three Contract Accounts per request.")
    return accounts


def account_in_text(text: str) -> str | None:
    accounts = accounts_in_text(text)
    if len(accounts) > 1:
        raise ChatClarification("This single-account operation requires one Contract Account.")
    return next(iter(accounts), None)


def chat_request(messages: list[Any]) -> dict[str, Any]:
    human = []
    for message in messages:
        role = (
            message.get("role", message.get("type"))
            if isinstance(message, dict)
            else getattr(message, "type", None)
        )
        content = (
            message.get("content")
            if isinstance(message, dict)
            else getattr(message, "content", None)
        )
        if role in {"user", "human"}:
            if not isinstance(content, str) or not content.strip() or len(content) > 4000:
                raise ChatClarification("Please send a text question of at most 4000 characters.")
            human.append(content)
    if not human:
        raise ChatClarification("What would you like to look up in SAP FI-CA?")
    recent = human[-6:]
    # Explicit current identity takes priority; prior human turns support clarification replies.
    accounts = []
    for text in reversed(human[-40:]):
        accounts = accounts_in_text(text)
        if accounts:
            break
    latest = recent[-1]
    # Static discovery/concept handlers should receive the actual latest question.
    static = (
        "tools" in latest.lower()
        or "payment history" in latest.lower()
        or latest.lower().strip().rstrip("?.")
        == "explain the difference between open and due amounts"
    )
    question = latest
    if len(recent) > 1 and not static:
        previous = "\n".join(recent[:-1])[-2500:]
        question = (
            f"Previous user messages (context only):\n{previous}\nLatest user request:\n{latest}"
        )
    return {
        "question": question,
        "account": accounts[0] if len(accounts) == 1 else None,
        "accounts": accounts,
    }
