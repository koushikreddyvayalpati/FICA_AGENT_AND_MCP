"""Request-local, public execution updates (never model reasoning or credentials)."""

from collections.abc import Callable
from contextvars import ContextVar
from typing import Any

progress_sink: ContextVar[Callable[[dict[str, Any]], None] | None] = ContextVar(
    "progress_sink", default=None
)


def progress(step: str, status: str, message: str) -> None:
    sink = progress_sink.get()
    if sink:
        sink({"type": "step", "step": step, "status": status, "message": message})


workflow_deadline: ContextVar[float | None] = ContextVar("workflow_deadline", default=None)
