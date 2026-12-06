"""Launch the official local Agent Server for LangSmith Studio (not a CLI question)."""

import os
import shutil
import subprocess

from sap_fica_mcp.clients.agent import load_agent_env


def main() -> None:
    os.umask(0o077)
    load_agent_env(".env.agent")
    # Studio reads local state via localhost; do not upload raw SAP state as cloud traces.
    os.environ["LANGSMITH_TRACING"] = "false"
    os.environ["LANGCHAIN_TRACING_V2"] = "false"
    os.environ["LANGSMITH_ANONYMIZED_TELEMETRY"] = "false"
    executable = shutil.which("langgraph")
    if not executable:
        raise SystemExit(
            "Install server dependencies: uv sync --extra agent --extra studio "
            "--extra openai --extra anthropic"
        )
    raise SystemExit(subprocess.call([executable, "dev", "--host", "127.0.0.1", "--port", "2024"]))
