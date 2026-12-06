"""Live-only request handler for the local LangGraph Agent Server."""

import asyncio
import json
import os
import re
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.chat import ChatClarification, accounts_in_text, chat_request
from sap_fica_mcp.clients.connection import session_context
from sap_fica_mcp.clients.models import model_config
from sap_fica_mcp.clients.presentation import present_answer
from sap_fica_mcp.clients.progress import progress, workflow_deadline
from sap_fica_mcp.clients.runner import Consumer, private_json


class StudioInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=7000)
    account: str | None = Field(default=None, pattern=r"^[0-9]{1,12}$")
    accounts: list[Annotated[str, Field(pattern=r"^[0-9]{1,12}$")]] = Field(
        default_factory=list, max_length=3
    )
    provider: Literal["openai", "anthropic"] = "openai"


class StudioPlanner:
    def __init__(self, provider: str):
        self.provider = provider

    def bind_tools(self, schemas: Any) -> Any:
        return self._bind(schemas)

    def bind_repair_tools(self, schemas: Any) -> Any | None:
        model = os.getenv("MCP_REPAIR_MODEL")
        return self._bind(schemas, model) if model else None

    def _bind(self, schemas: Any, model_override: str | None = None) -> Any:
        from langchain.chat_models import init_chat_model

        profile = (
            None if self.provider == os.getenv("MCP_MODEL_PROVIDER", "openai") else self.provider
        )
        model, options = model_config(profile, model_override=model_override)
        return init_chat_model(model, **options).bind_tools(schemas)


class UnsupportedWorkspaceRequest(ValueError):
    pass


def check_workspace_scope(question: str) -> None:
    text = question.strip()
    if re.match(
        r"^(?:please\s+)?(?:post|reverse|void|adjust|create|update|delete|write\s+off)\s+"
        r"(?:(?:a|an|the|this|that)\s+)?(?:payment|invoice|balance|document|account|charge|credit)\b",
        text,
        re.IGNORECASE,
    ):
        raise UnsupportedWorkspaceRequest(
            "The workspace only reads SAP data. Use your approved SAP workflow for changes."
        )
    if re.match(
        r"^(?:please\s+)?(?:list|show|export|download|report on|compare)\s+"
        r"(?:all|every)\s+(?:contract accounts?|accounts?|customers?|business partners?)\b",
        text,
        re.IGNORECASE,
    ):
        raise UnsupportedWorkspaceRequest(
            "Bulk account requests belong in an approved reporting workflow. "
            "For a lookup, specify up to three contract accounts."
        )


async def live_request(
    state: dict[str, Any],
    *,
    open_session: Callable[[], AbstractAsyncContextManager[Any]] | None = None,
) -> dict[str, Any]:
    """Every run opens a fresh authenticated MCP session; no credentials enter state."""
    deadline_token = workflow_deadline.set(time.monotonic() + 85)
    run_id = str(uuid4())
    stage = "input_validation"
    consumer = None
    result: dict[str, Any]
    progress("validation", "running", "Checking the question and account context")
    try:
        if open_session is not None:
            check_workspace_scope(state["messages"][-1]["content"])
        if state.get("messages"):
            # Chat identity comes from human messages, never stale form fields or assistant output.
            payload = chat_request(state["messages"])
            payload["provider"] = state.get("provider") or os.getenv("MCP_MODEL_PROVIDER", "openai")
        else:
            payload = {
                k: state[k] for k in ("question", "account", "accounts", "provider") if k in state
            }
            if isinstance(payload.get("question"), str):
                explicit = accounts_in_text(payload["question"])
                if explicit:
                    payload["accounts"] = explicit
                    payload["account"] = explicit[0] if len(explicit) == 1 else None
        request = StudioInput.model_validate(payload)
        approved = set(filter(None, os.getenv("MCP_APPROVED_TOOLS", "").split(",")))
        progress("validation", "complete", "Request context checked")
        stage = "mcp_connection"
        progress("connection", "running", "Connecting to the live SAP tool service")
        async with asyncio.timeout(90):
            async with (
                open_session() if open_session else session_context(mock=False) as (
                    session,
                    initialized,
                )
            ):
                consumer = Consumer(session, initialized, "live-server")
                progress("connection", "complete", "Connected to the tool service")
                stage = "tool_discovery"
                progress("discovery", "running", "Checking approved live tools")
                await consumer.discover()
                selected = [
                    tool
                    for name, tool in consumer.tools.items()
                    if name in approved and consumer.approved(name)
                ]
                if not selected or any(
                    not (t.description or "").startswith("LIVE SAP:") for t in selected
                ):
                    result = {
                        "status": "BLOCKED",
                        "grounded": False,
                        "classification": "live_tools_required",
                        "reason": "No approved LIVE SAP tools, or a synthetic server is connected.",
                    }
                else:
                    progress("discovery", "complete", "Approved live tools available")
                    stage = "model_planning_or_tool_execution"
                    result = await answer_question(
                        consumer,
                        StudioPlanner(request.provider),
                        request.question,
                        (
                            request.accounts
                            if len(request.accounts) > 1
                            else request.account or next(iter(request.accounts), None)
                        ),
                        approved,
                        use_graph=True,
                        max_calls=6,
                        **(
                            {"retry_tool_reads": False, "workspace_starters": True}
                            if open_session is not None
                            else {}
                        ),
                    )
    except UnsupportedWorkspaceRequest as error:
        result = {
            "status": "BLOCKED",
            "grounded": False,
            "classification": "unsupported_operation",
            "stage": "input_validation",
            "reason": str(error),
        }
    except ChatClarification as error:
        result = {
            "status": "BLOCKED",
            "grounded": False,
            "classification": "clarification_required",
            "stage": "input_validation",
            "reason": str(error),
        }
    except ValidationError as error:
        # Field names and predefined guidance only; never echo invalid user values.
        hints = {
            "question": "question must be text between 1 and 4000 characters",
            "account": 'account must be a quoted string of 1–12 digits, e.g. "20000140"',
            "accounts": "accounts must contain at most three numeric Contract Account strings",
            "provider": 'provider must be exactly "openai" or "anthropic"',
        }
        fields = sorted(
            {
                str(item["loc"][0])
                for item in error.errors(include_input=False)
                if item["loc"] and item["loc"][0] in hints
            }
        )
        result = {
            "status": "BLOCKED",
            "grounded": False,
            "classification": "invalid_studio_input",
            "stage": "input_validation",
            "invalid_fields": fields,
            "reason": "Please correct the Studio input: "
            + "; ".join(hints[f] for f in fields)
            + ". Send your question in Studio Chat mode.",
        }
    except Exception as error:  # noqa: BLE001 -- redact provider errors at the public boundary
        # Do not serialize exception messages: provider errors may include request data.
        classification = "request_failed"
        if isinstance(error, (ImportError, ModuleNotFoundError)):
            classification = "missing_agent_dependency"
        elif isinstance(error, TimeoutError):
            classification = "timeout"
        elif type(error).__name__ in {
            "AuthenticationError",
            "PermissionDeniedError",
            "RateLimitError",
            "NotFoundError",
            "APIConnectionError",
        }:
            classification = type(error).__name__
        result = {
            "status": "BLOCKED",
            "grounded": False,
            "classification": classification,
            "stage": stage,
            "reason": "Check the indicated stage, MCP token expiry, installed provider packages "
            "and model access. Raw exception text withheld.",
        }
    finally:
        workflow_deadline.reset(deadline_token)
    events = consumer.events if consumer else []
    trace = {
        "evaluation_id": run_id,
        "question": "[REDACTED]",
        "events": events,
        "status": result["status"],
        "grounded": result.get("grounded", False),
        "stage": stage,
        "classification": result.get("classification"),
        "invalid_fields": result.get("invalid_fields", []),
    }
    if open_session is None:
        try:
            await asyncio.to_thread(private_json, f"artifacts/studio/{run_id}.json", trace)
        except OSError:
            result["trace_status"] = "unavailable"
    response = result.get("answer") or result.get("reason") or result["status"]
    if "tools" in result:
        response = "Available read-only tools (source: tools/list; status: PASS):\n" + "\n".join(
            f"- {tool['name']}: {json.dumps(tool.get('description', ''))}"
            for tool in result["tools"]
        )
    progress("analysis", "running", "Interpreting returned FI-CA data and its limitations")
    presentation = present_answer(result, response)
    if presentation.get("brief") and result.get("analysis_kind") != "customer_behavior":
        response += "\n\nWhat this means\n" + presentation["brief"]
    progress("analysis", "complete", "Evidence-based business interpretation prepared")
    progress("summary", "complete", "Response and source tables prepared")
    needs_input = (
        result.get("retrieval_status") == "clarification_required"
        or result.get("classification") == "clarification_required"
    )
    progress(
        "finished",
        "paused" if needs_input else "complete" if result["status"] == "PASS" else "failed",
        "Waiting for clarification"
        if needs_input
        else "Request complete"
        if result["status"] == "PASS"
        else "Request needs attention",
    )
    return {
        "presentation": presentation,
        "response": response,
        "answer": result,
        "audit": trace,
    }
