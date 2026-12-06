"""Deterministic display of validated MCP output; no model-generated financial prose."""

import json
from typing import Any

from sap_fica_mcp.clients.brief import brief_explanation
from sap_fica_mcp.clients.evidence import reconcile_sources
from sap_fica_mcp.clients.interpretation import interpret_results
from sap_fica_mcp.clients.response_view import project_sections
from sap_fica_mcp.clients.status_display import annotate_tables


def render_results(results: list[dict[str, Any]], mode: str) -> str:
    sections = []
    if mode == "mock":
        sections.append("These are synthetic test results, not live SAP financial evidence.")
    for result in results:
        tool, status = result["source_tool"], result["status"]
        lines = [f"Source tool: {tool} | Retrieval status: {status}"]
        if status != "PASS":
            lines.append(
                f"Request failed: {result.get('classification', 'unknown')}. "
                "No financial value is available from this request."
            )
        else:
            output = result.get("output")
            if tool in {"get_fica_open_balance", "get_fica_due_balance"} and isinstance(
                output, dict
            ):
                label = "Open balance" if tool == "get_fica_open_balance" else "Due balance"
                lines.append(
                    f"Contract Account: {output['contract_account']} | As of: {output['key_date']}"
                )
                if output.get("business_partner"):
                    lines.append(f"Business Partner: {output['business_partner']}")
                if output.get("record_status") == "no_records" or not output.get("balances"):
                    lines.append("No matching records returned; no balance amount is available.")
                else:
                    for balance in output["balances"]:
                        # Preserve decimal strings exactly. Never sum currencies or infer zero.
                        lines.append(f"{label}: {balance['currency']} {balance['amount']}")
                lines.append(
                    "Statistical items: "
                    + ("included" if output.get("include_statistical") else "excluded")
                )
                lines.append("Calculation source: " + json.dumps(output.get("calculation_source")))
            else:
                # SAP strings remain quoted data and never enter model context.
                lines.append(json.dumps(output, indent=2, ensure_ascii=True))
        sections.append("\n".join(lines))
    return "\n\n".join(sections)


def present_answer(answer: dict[str, Any], response: str) -> dict[str, Any]:
    """Adapt validated records to tables; preserve exact strings and source context."""
    sections = []
    summary: list[str] = []
    for result in answer.get("sources", []):
        summary_start = len(summary)
        tool = result["source_tool"]
        section: dict[str, Any] = {
            "title": tool.removeprefix("get_").replace("_", " "),
            "source": tool,
            "status": result["status"],
            "tables": [],
            "context": {},
            "notes": [],
        }
        if result["status"] != "PASS":
            note = f"{tool}: retrieval failed ({result.get('classification', 'unknown')})."
            section["notes"].append(note)
            if result.get("safe_reason") == "account_wide_read_required":
                section["notes"].append(
                    "Security-deposit data requires account-wide read permission. "
                    "Ask your administrator to review this account's grant; company-only access is insufficient."
                )
            classification = result.get("classification")
            if classification == "IncompleteResultError":
                section["notes"].append(
                    "SAP returned an incomplete or oversized collection. Narrow the account or "
                    "date selection, or use the approved reporting workflow."
                )
            elif classification == "SAPRateLimited":
                section["notes"].append(
                    "The SAP read limit was reached. Wait briefly before retrying."
                )
            summary.append(note + " No financial value is available.")
        else:
            output = result.get("output")
            if not isinstance(output, dict):
                output = {"result": output}
            for key, value in output.items():
                if isinstance(value, list):
                    rows = [row if isinstance(row, dict) else {"value": row} for row in value]
                    columns = list(dict.fromkeys(column for row in rows for column in row))
                    section["tables"].append(
                        {"title": key.replace("_", " "), "columns": columns, "rows": rows}
                    )
                else:
                    section["context"][key] = value
            if output.get("record_status") == "no_records":
                summary.append(
                    f"{section['title']}: no matching records; this does not imply zero."
                )
            elif tool in {"get_fica_open_balance", "get_fica_due_balance"}:
                for balance in output.get("balances", []):
                    summary.append(
                        f"{section['title']}: {balance['currency']} {balance['amount']} "
                        f"as of {output.get('key_date', 'unspecified date')}."
                    )
                if not output.get("balances"):
                    summary.append(f"{section['title']}: no balance amount is available.")
            else:
                counts = ", ".join(f"{len(t['rows'])} {t['title']}" for t in section["tables"])
                summary.append(f"{section['title']}: {counts or 'details retrieved'}.")
            if output.get("truncated"):
                note = (
                    "Partial list: displayed rows must not be treated as the full account balance."
                )
                section["notes"].append(note)
                summary.append(note)
            if section["context"]:
                section["tables"].insert(
                    0,
                    {
                        "title": "Scope and details",
                        "columns": ["field", "value"],
                        "rows": [
                            {"field": k.replace("_", " "), "value": v}
                            for k, v in section["context"].items()
                        ],
                    },
                )
        selection = result.get("selection", {})
        if selection.get("from_date") and selection.get("to_date"):
            section["notes"].append(
                f"Selected date range: {selection['from_date']} to {selection['to_date']}."
            )
        if tool == "get_fica_open_items" and result["status"] == "PASS":
            section["notes"].extend(answer.get("field_notes", []))
        if result.get("requested_account"):
            section["title"] = f"CA {result['requested_account']} · {section['title']}"
            summary[summary_start:] = [
                f"CA {result['requested_account']}: {text}" for text in summary[summary_start:]
            ]
        sections.append(section)
    if len(answer.get("requested_accounts", [])) > 1:
        rows = []
        for source in answer.get("sources", []):
            base = {
                "contract_account": source.get("requested_account"),
                "source_tool": source["source_tool"],
                "status": source["status"],
            }
            output = source.get("output") if source["status"] == "PASS" else None
            if isinstance(output, dict):
                base.update({k: v for k, v in output.items() if not isinstance(v, (list, dict))})
                balances = output.get("balances", [])
                if balances:
                    rows.extend({**base, **balance} for balance in balances)
                else:
                    rows.append(base)
            else:
                rows.append({**base, "classification": source.get("classification", "unknown")})
        sections.insert(
            0,
            {
                "title": "Account comparison",
                "source": "Validated SAP reads",
                "status": answer["status"],
                "notes": [
                    "Each row retains its account and source. Missing or failed values are not zero."
                ],
                "tables": [
                    {
                        "title": "Requested accounts",
                        "rows": rows,
                        "columns": list(dict.fromkeys(key for row in rows for key in row)),
                    }
                ],
            },
        )
    if answer.get("tools"):
        sections.append(
            {
                "title": "Available read-only tools",
                "source": "tools/list",
                "status": "PASS",
                "notes": [],
                "tables": [
                    {"title": "Tools", "columns": ["name", "description"], "rows": answer["tools"]}
                ],
            }
        )
    checks = reconcile_sources(answer.get("sources", []))
    analysis = interpret_results(answer.get("sources", []))
    if checks:
        sections.append(
            {
                "title": "Cross-source reconciliation",
                "source": "Validated SAP reads",
                "status": "PASS" if all(c["status"] == "MATCH" for c in checks) else "REVIEW",
                "notes": [
                    "Calculated from complete, compatible selections only. No cross-currency totals."
                ],
                "tables": [
                    {
                        "title": "Items versus balances",
                        "rows": checks,
                        "columns": list(dict.fromkeys(key for row in checks for key in row)),
                    }
                ],
            }
        )
        analysis.extend(
            {
                "source": check["source"],
                "explanation": f"CA {check['contract_account']}: {check['explanation']}",
                "next_step": "Review differences and evidence gaps before drawing conclusions.",
            }
            for check in checks
        )
    annotate_tables(sections)
    project_sections(sections, answer.get("display_columns", []))
    brief = brief_explanation(answer, checks)
    customer_analysis = answer.get("analysis_kind") == "customer_behavior"
    return {
        "brief": brief,
        "analysis_word_limit": 100 if customer_analysis else 40,
        **(
            {
                "analysis_complete": answer.get("analysis_complete", False),
                "retrieval_status": answer.get("retrieval_status", "retrieved"),
            }
            if customer_analysis
            else {}
        ),
        "display_columns": answer.get("display_columns", []),
        "status": answer["status"],
        "summary": [brief] if customer_analysis and brief else summary or [response],
        "sections": sections,
        "analysis": analysis,
        "reconciliation": checks,
        "mode": answer.get("mode", "live"),
        "answer_type": answer.get("answer_type", "retrieval"),
    }
