"""Live graph with an optional checkpointed clarification/resume boundary."""

from typing import Any, NotRequired, TypedDict

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, MessagesState, StateGraph
from langgraph.types import interrupt

from sap_fica_mcp.clients.chat import PARTNER, ChatClarification, accounts_in_text, chat_request
from sap_fica_mcp.clients.progress import progress_sink
from sap_fica_mcp.clients.studio import live_request


class StudioState(MessagesState):
    question: NotRequired[str]
    account: NotRequired[str]
    accounts: NotRequired[list[str]]
    provider: NotRequired[str]
    response: NotRequired[str]
    answer: NotRequired[dict[str, Any]]
    audit: NotRequired[dict[str, Any]]
    presentation: NotRequired[dict[str, Any]]
    interactive: NotRequired[bool]
    clarification_rounds: NotRequired[int]
    resume_valid: NotRequired[bool]


class StudioOutput(TypedDict):
    messages: list[Any]
    response: str
    answer: dict[str, Any]
    audit: dict[str, Any]
    presentation: dict[str, Any]


def build_graph(handler: Any = None, checkpointer: Any = None) -> Any:
    async def execute(state: StudioState) -> dict[str, Any]:
        stream = get_stream_writer()
        outer = progress_sink.get()

        def emit(event: dict[str, Any]) -> None:
            stream(event)
            if outer:
                outer(event)

        token = progress_sink.set(emit)
        try:
            result = await (handler or live_request)(dict(state))
        finally:
            progress_sink.reset(token)
        text = (
            result.get("response") or result["answer"].get("reason") or result["answer"]["status"]
        )
        return {**result, "messages": [AIMessage(content=text)]}

    def route(state: StudioState) -> str:
        answer = state.get("answer", {})
        needs_input = (
            answer.get("retrieval_status") == "clarification_required"
            or answer.get("classification") == "clarification_required"
        )
        if state.get("interactive") and needs_input and state.get("clarification_rounds", 0) < 3:
            return "await_input"
        return END

    def await_input(state: StudioState) -> dict[str, Any]:
        # No network action before interrupt: this node is replayed on resume.
        reply = interrupt(
            {
                "kind": "clarification",
                "question": state["answer"].get("reason", "Please clarify your request."),
                "round": state.get("clarification_rounds", 0) + 1,
            }
        )
        if not isinstance(reply, str) or not reply.strip() or len(reply) > 4000:
            message = "Resume requires a text answer of 1–4000 characters. Start a new request."
            answer = {"status": "BLOCKED", "grounded": False, "reason": message}
            return {
                "resume_valid": False,
                "response": message,
                "answer": answer,
                "presentation": {
                    "status": "BLOCKED",
                    "summary": [message],
                    "sections": [],
                    "analysis": [],
                },
                "messages": [AIMessage(content=message)],
            }
        human = []
        # Form callers have no original HumanMessage; preserve their original scope on resume.
        if not any(getattr(m, "type", None) == "human" for m in state.get("messages", [])):
            scope = state.get("accounts") or ([state["account"]] if state.get("account") else [])
            question = state.get("question", "")
            human.append(
                HumanMessage(content=" ".join(f"CA {ca}" for ca in scope) + " " + question)
            )
        content = reply.strip()
        if PARTNER.search(content):
            try:
                original = chat_request([*state.get("messages", []), *human])["accounts"]
                mentioned = accounts_in_text(content)
                if len(original) > 1 and mentioned and set(mentioned) <= set(original):
                    content = (
                        "Continue the original request for "
                        + " and ".join(f"CA {ca}" for ca in original)
                        + ". Account-specific clarification: "
                        + content
                    )
            except ChatClarification:
                pass  # The normal request validator will ask for clarification again.
        human.append(HumanMessage(content=content))
        return {
            "messages": human,
            "clarification_rounds": state.get("clarification_rounds", 0) + 1,
            "resume_valid": True,
        }

    builder = StateGraph(StudioState, output_schema=StudioOutput)
    builder.add_node("live_sap_agent", execute)
    builder.add_node("await_input", await_input)
    builder.add_edge(START, "live_sap_agent")
    builder.add_conditional_edges("live_sap_agent", route, {"await_input": "await_input", END: END})
    builder.add_conditional_edges(
        "await_input",
        lambda state: "live_sap_agent" if state.get("resume_valid") else END,
        {"live_sap_agent": "live_sap_agent", END: END},
    )
    return builder.compile(checkpointer=checkpointer)


# Agent Server owns persistence. Legacy callers keep ordinary final clarification responses;
# enable interactive=true with a checkpointer/thread_id to receive resumable interrupts.
graph = build_graph()
