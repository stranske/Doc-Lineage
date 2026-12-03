"""Ingest and variable extraction for the Rhode Island BPEA staff recommendation memo."""

from __future__ import annotations

from pathlib import Path

import pytest

from doc_lineage.ingest import extract_variables, ingest_document
from tests.conftest import patch_staff_fee_grammar_without_first_close_discount

REPO_ROOT = Path(__file__).resolve().parents[2]
RI_STAFF_MEMO = (
    REPO_ROOT
    / "tests"
    / "fixtures"
    / "public_corpus"
    / "ri_sic"
    / "2025-02"
    / "bpea-ix-staff-memo.pdf"
)
ENTITY_REF = "fund:bpea_private_equity_fund_ix"


def test_ri_staff_memo_extract_variables_returns_two_step_schedule(tmp_path: Path) -> None:
    ingested = ingest_document(
        RI_STAFF_MEMO,
        output_dir=tmp_path / "ingest",
        allow_docling=False,
        ocr_enabled=False,
    )
    result = extract_variables(ingested.output_dir, source=RI_STAFF_MEMO, entity_ref=ENTITY_REF)
    assert result["unresolved"] == []
    (record,) = result["records"]
    assert record["ontology_key"] == "legal.fees.management_rate"
    assert record["value_structured"] == {
        "unit": "percent_per_annum",
        "schedule": [
            {"rate": 1.55, "basis": "capital commitments", "period": "investment period"},
            {"rate": 1.35, "basis": "invested capital", "period": "thereafter"},
        ],
    }
    assert "Management Fee: 1.55%" in record["value_text"]
    assert record["evidence"]["locator"]["page"] == 2


def test_deliberate_break_staff_fee_grammar_leaves_fee_unresolved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Staff memo fee sentences require the optional first-close discount clause."""
    patch_staff_fee_grammar_without_first_close_discount(monkeypatch)
    ingested = ingest_document(
        RI_STAFF_MEMO,
        output_dir=tmp_path / "ingest",
        allow_docling=False,
        ocr_enabled=False,
    )
    result = extract_variables(ingested.output_dir, source=RI_STAFF_MEMO, entity_ref=ENTITY_REF)
    assert result["records"] == []
    assert result["unresolved"]
    assert result["unresolved"][0]["reason"] == "unsupported_management_fee_clause"
