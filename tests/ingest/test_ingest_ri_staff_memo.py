"""Ingest and variable extraction for the Rhode Island BPEA staff recommendation memo."""

from __future__ import annotations

from pathlib import Path

import pytest

from doc_lineage.ingest import _staff_fee_bounded_match, extract_variables, ingest_document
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


@pytest.mark.parametrize(
    ("text", "expected_rates"),
    [
        (
            "Management Fee: 1.55% of capital commitments during the investment period, "
            "including a 15bps first-close discount. Afterward, 1.35% of invested capital.",
            ("1.55", "1.35"),
        ),
        (
            "Management Fee: 2.0% of capital commitments during the investment period. "
            "Afterward, 1.25% of invested capital.",
            ("2.0", "1.25"),
        ),
        (
            "Diversity: Yes \uf0b7 Management Fee: 1.55% of capital commitments during the "
            "investment period, including a 15bps first-close discount. Afterward, 1.35% of "
            "invested capital. \uf0b7 Carried Interest: 20%",
            ("1.55", "1.35"),
        ),
        (
            "Term: 10 years \u2022 Management Fee: 1.75% of capital commitments during the "
            "investment period. Afterward, 1.5% of invested capital. \u2022 Carry: 20%",
            ("1.75", "1.5"),
        ),
    ],
)
def test_staff_fee_bounded_match_accepts_supported_clauses(
    text: str,
    expected_rates: tuple[str, str],
) -> None:
    match = _staff_fee_bounded_match(text)
    assert match is not None
    assert (match.group(1), match.group(2)) == expected_rates


@pytest.mark.parametrize(
    "text",
    [
        # Extra qualification inside the same bullet must be rejected.
        (
            "\uf0b7 Management Fee: 1.55% of capital commitments during the investment period, "
            "including a 15bps first-close discount. Afterward, 1.35% of invested capital. "
            "Subject to step-down. \uf0b7 Carry: 20%"
        ),
        # Unbulleted prefix before the sentence must be rejected.
        (
            "Base Management Fee: 1.55% of capital commitments during the investment period. "
            "Afterward, 1.35% of invested capital."
        ),
        # Duplicate occurrences in the same segment must be rejected.
        (
            "\u2022 Management Fee: 1.55% of capital commitments during the investment period. "
            "Afterward, 1.35% of invested capital. "
            "\u2022 Management Fee: 1.55% of capital commitments during the investment period. "
            "Afterward, 1.35% of invested capital."
        ),
        # Non-first-close qualification must be rejected.
        (
            "Management Fee: 1.55% of capital commitments during the investment period, "
            "including a 15bps size discount. Afterward, 1.35% of invested capital."
        ),
        # Discount larger than three digits must be rejected.
        (
            "Management Fee: 1.55% of capital commitments during the investment period, "
            "including a 1000bps first-close discount. Afterward, 1.35% of invested capital."
        ),
        # Missing space after bullet must be rejected.
        (
            "Diversity: Yes \uf0b7Management Fee: 1.55% of capital commitments during the "
            "investment period. Afterward, 1.35% of invested capital."
        ),
    ],
)
def test_staff_fee_bounded_match_rejects_unbounded_or_qualified_clauses(text: str) -> None:
    assert _staff_fee_bounded_match(text) is None
