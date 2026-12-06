from copy import deepcopy

import pytest

from sap_fica_mcp.clients.brief import brief_explanation
from sap_fica_mcp.clients.presentation import present_answer
from sap_fica_mcp.clients.response_view import fallback_columns
from sap_fica_mcp.clients.status_display import clearing_badges


@pytest.mark.parametrize(
    "row,labels",
    [
        ({"clearing_status": "9", "due_date": "2026-01-01", "open_amount": "5"}, ["Cleared"]),
        (
            {"clearing_status": "", "due_date": "2026-11-10", "open_amount": "5"},
            ["Open", "Overdue"],
        ),
        (
            {"clearing_status": "", "due_date": "2026-11-11", "open_amount": "5"},
            ["Open", "Due today"],
        ),
        (
            {"clearing_status": "", "due_date": "2026-11-12", "open_amount": "5"},
            ["Open", "Not yet due"],
        ),
        (
            {"clearing_status": "", "due_date": "2026-11-10", "open_amount": "-5"},
            ["Open", "Credit"],
        ),
        (
            {"clearing_status": "", "due_date": "2026-11-10", "open_amount": "0"},
            ["Open", "Zero selected amount"],
        ),
        ({"clearing_status": "", "due_date": "2026-11-10"}, ["Open", "Due date passed"]),
        ({"clearing_status": ""}, ["Open"]),
        ({}, ["Unknown"]),
        ({"clearing_status": "unexpected"}, ["Unknown"]),
    ],
)
def test_clearing_and_due_are_separate_and_require_evidence(row, labels):
    badges = clearing_badges(row, "2026-11-11")
    assert [b["label"] for b in badges] == labels
    assert all(b["tone"] in {"info", "success", "warning", "danger", "neutral"} for b in badges)


def answer(rows, **extra):
    return {
        "status": "PASS",
        "sources": [
            {
                "source_tool": "get_fica_open_items",
                "status": "PASS",
                "output": {
                    "contract_account": "001",
                    "key_date": "2026-11-11",
                    "items": rows,
                    "truncated": False,
                    **extra,
                },
            }
        ],
    }


def test_projection_preserves_status_badges_and_raw_values():
    data = answer(
        [{"clearing_status": "", "due_date": "2026-11-10", "open_amount": "5", "currency": "USD"}]
    )
    data["display_columns"] = ["clearing_status"]
    before = deepcopy(data)
    presentation = present_answer(data, "Raw")
    table = presentation["sections"][0]["tables"][0]
    assert table["rows"] == [{"clearing_status": ""}]
    assert table["cell_formats"][0]["clearing_status"][1]["label"] == "Overdue"
    assert data == before
    assert "Suggested review" not in presentation["brief"]


def test_brief_is_factual_and_at_most_40_words_total():
    rows = [{"clearing_status": "", "due_date": "2026-11-10", "open_amount": "5"}] * 4
    rows += [{"clearing_status": "", "due_date": "2026-11-12", "open_amount": "5"}] * 2
    data = answer(rows)
    assert brief_explanation(data, []) == "6 open items returned. 4 overdue; 2 not yet due."
    data["sources"] *= 20
    text = brief_explanation(data, [{"status": "DIFFERENCE"}])
    assert len(text.split()) <= 40
    assert "cause is unconfirmed" in text


def test_brief_empty_partial_failure_priority_and_missing_status():
    assert "does not imply a zero balance" in brief_explanation(answer([]), [])
    data = answer([{"due_amount": "10.00"}], truncated=True)
    data["sources"].append(
        {"status": "FAIL", "source_tool": "get_fica_due_balance", "output": None}
    )
    text = brief_explanation(data, [{"status": "NOT_COMPARABLE"}])
    assert len(text.split()) <= 40 and text.startswith("Some reads failed")
    assert "Partial list" in text and "cannot be reliably reconciled" in text
    assert "overdue" not in text


@pytest.mark.parametrize(
    "phrase,columns",
    [
        ("doc number and amount due", ["document", "due_amount"]),
        ("outstanding balance and payment deadline", ["open_amount", "due_date"]),
        ("cleared or open and document reference", ["clearing_status", "document"]),
        ("settlement status and remaining amount", ["clearing_status", "open_amount"]),
    ],
)
def test_everyday_names_map_to_fields(phrase, columns):
    assert fallback_columns(f"Show line items with {phrase} only for CA 20000140") == columns


def test_document_list_labels_status_and_counts_distinct_documents():
    rows = [
        {"CADocumentNumber": "1", "CAClearingStatus": ""},
        {"CADocumentNumber": "1", "CAClearingStatus": "9"},
        {"CADocumentNumber": "2", "CAClearingStatus": "unrecognized"},
    ]
    data = {
        "status": "PASS",
        "sources": [
            {
                "source_tool": "list_fica_documents",
                "status": "PASS",
                "output": {"records": rows, "truncated": False},
            }
        ]
    }
    original = deepcopy(data)
    presentation = present_answer(data, "Source")
    table = next(t for t in presentation["sections"][0]["tables"] if t["title"] == "records")
    formats = table["cell_formats"]
    assert [f["CAClearingStatus"][0]["label"] for f in formats] == ["Open", "Cleared", "Unknown"]
    assert "3 items across 2 documents" in presentation["brief"]
    assert "1 open; 1 cleared; 1 unrecognized status" in presentation["brief"]
    assert len(presentation["brief"].split()) <= 40
    assert data == original
