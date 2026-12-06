"""Offline orchestration evaluation. Replay plans are NOT natural-language LLM validation."""

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

from sap_fica_mcp.clients.agent import answer_question
from sap_fica_mcp.clients.connection import session_context
from sap_fica_mcp.clients.runner import APPROVED, Consumer, private_json


class Replay:
    def __init__(self, calls):
        self.calls = calls

    def bind_tools(self, schemas):
        return self

    async def ainvoke(self, messages):
        return SimpleNamespace(tool_calls=self.calls)


async def main():
    logging.disable(logging.CRITICAL)
    questions = json.loads(Path("evaluations/agent-questions.json").read_text())
    rows = []
    async with session_context(mock=True) as (session, init):
        consumer = Consumer(session, init, "mock")
        for index, case in enumerate(questions):
            name = case.get("expected_tool")
            args = {"contract_account": "20000140"}
            if name == "get_dunning_history":
                args.update(from_date="2026-01-01", to_date="2026-02-01")
            planner = Replay([{"name": name, "args": args}] if name else [])
            result = await answer_question(
                consumer, planner, case["question"], "20000140", APPROVED
            )
            expected = (
                "PASS" if name or index in (0, 4) else "BLOCKED" if index == 3 else "NOT TESTED"
            )
            rows.append(
                {
                    "case_id": index,
                    "test_input": case["question"],
                    "assertion": "PASS" if result["status"] == expected else "FAIL",
                    "planner": "mock-replay",
                    "result": result,
                }
            )
        report = {
            "mode": "mock",
            "live_sap_validated": False,
            "natural_language_model_validated": False,
            "results": rows,
            "events": consumer.events,
        }
        private_json("artifacts/current-agent-evaluation.json", report)
        print(
            json.dumps(
                {
                    "passed": sum(r["assertion"] == "PASS" for r in rows),
                    "total": len(rows),
                    "planner": "mock-replay",
                }
            )
        )
        return all(r["assertion"] == "PASS" for r in rows)


if __name__ == "__main__":
    raise SystemExit(0 if asyncio.run(main()) else 1)
