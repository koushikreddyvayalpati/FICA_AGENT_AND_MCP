"""Bounded in-memory checkpoints for local UI clarification, never a shared-user store."""

import time
from dataclasses import dataclass
from secrets import token_urlsafe
from typing import Any

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from sap_fica_mcp.clients.studio_graph import build_graph


class SessionInputError(ValueError):
    """Safe local session guidance; no upstream exception text."""


@dataclass
class Pending:
    updated: float
    graph: Any
    busy: bool = False


class UISessions:
    def __init__(self, ttl: float = 900, limit: int = 32) -> None:
        self.ttl, self.limit = ttl, limit
        self.saver = InMemorySaver()
        self.pending: dict[str, Pending] = {}

    async def discard(self, token: str) -> None:
        self.pending.pop(token, None)
        await self.saver.adelete_thread(token)

    async def expire(self) -> None:
        for token, entry in list(self.pending.items()):
            if not entry.busy and time.monotonic() - entry.updated >= self.ttl:
                await self.discard(token)

    async def run(
        self,
        handler: Any,
        messages: list[dict[str, str]],
        resume_token: str | None = None,
        resume: str | None = None,
    ) -> dict[str, Any]:
        await self.expire()
        if resume_token:
            if resume_token not in self.pending:
                raise SessionInputError("This paused request expired. Start a new conversation.")
            entry = self.pending[resume_token]
            if entry.busy:
                raise SessionInputError("This request is already resuming.")
            if not isinstance(resume, str) or not resume.strip() or len(resume) > 4000:
                raise SessionInputError("Enter a clarification of 1–4000 characters.")
            token = resume_token
            input_value: Any = Command(resume=resume)
        else:
            if len(self.pending) >= self.limit:
                raise SessionInputError(
                    "Too many paused requests. Finish or cancel a paused request first."
                )
            token = token_urlsafe(32)
            entry = Pending(time.monotonic(), build_graph(handler, self.saver))
            self.pending[token] = entry
            input_value = {"messages": messages, "interactive": True}
        entry.busy = True
        paused = False
        try:
            result = await entry.graph.ainvoke(
                input_value, {"configurable": {"thread_id": token}, "recursion_limit": 50}
            )
            if result.get("__interrupt__"):
                paused = True
                return {
                    "type": "interrupt",
                    "resume_token": token,
                    "question": result["__interrupt__"][0].value["question"],
                    "response": result.get("response", ""),
                    "presentation": result.get("presentation", {}),
                }
            return {
                "type": "result",
                "response": result["response"],
                "presentation": result["presentation"],
            }
        finally:
            entry.busy = False
            entry.updated = time.monotonic()
            if not paused:
                await self.discard(token)
