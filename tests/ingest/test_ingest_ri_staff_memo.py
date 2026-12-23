"""Ingest and variable extraction for the Rhode Island BPEA staff recommendation memo."""

from __future__ import annotations

from pathlib import Path

import pytest

from doc_lineage.ingest import (
    _staff_fee_bounded_match,
    _staff_fee_candidate_count,
    extract_variables,
    ingest_document,
)
from tests.conftest import (
    patch_staff_fee_grammar_without_first_close_discount,
    write_synthetic_staff_memo_pdf,
)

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
SUPPORTED_STAFF_FEE_BULLET = (
    "\u2022 Management Fee: 1.55% of capital commitments during the investment period, "
    "including a 15bps first-close discount. Afterward, 1.35% of invested capital."
)
COMPETING_STAFF_FEE_BULLET = "\u2022 Management Fee: 2% instead."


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
        # Competing differently worded Management Fee bullet after supported bullet.
        (
            "\u2022 Management Fee: 1.55% of capital commitments during the investment period, "
            "including a 15bps first-close discount. Afterward, 1.35% of invested capital. "
            "\u2022 Management Fee: 2% instead."
        ),
        # Competing differently worded Management Fee bullet before supported bullet.
        (
            "\uf0b7 Management Fee: 2% instead. "
            "\uf0b7 Management Fee: 1.55% of capital commitments during the investment period. "
            "Afterward, 1.35% of invested capital."
        ),
    ],
)
def test_staff_fee_bounded_match_rejects_unbounded_or_qualified_clauses(text: str) -> None:
    assert _staff_fee_bounded_match(text) is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Carry: 20%", 0),
        (SUPPORTED_STAFF_FEE_BULLET, 1),
        (f"{SUPPORTED_STAFF_FEE_BULLET} {COMPETING_STAFF_FEE_BULLET}", 2),
        (f"{COMPETING_STAFF_FEE_BULLET} {SUPPORTED_STAFF_FEE_BULLET}", 2),
        (
            "\uf0b7 Management Fee: 1.55% of capital commitments during the investment period. "
            "Afterward, 1.35% of invested capital. \uf0b7 Management Fees: 2% on co-investments.",
            2,
        ),
    ],
)
def test_staff_fee_candidate_count_counts_bullets_mentioning_management_fee(
    text: str,
    expected: int,
) -> None:
    assert _staff_fee_candidate_count(text) == expected


def test_synthetic_staff_memo_single_supported_bullet_asserts_schedule(tmp_path: Path) -> None:
    """Control: a synthetic one-page memo with only the supported bullet asserts the schedule."""
    memo_pdf = write_synthetic_staff_memo_pdf(
        tmp_path / "synthetic-staff-memo.pdf",
        [SUPPORTED_STAFF_FEE_BULLET, "\u2022 Carried Interest: 20% after an 8% preferred return."],
    )
    ingested = ingest_document(
        memo_pdf,
        output_dir=tmp_path / "ingest",
        allow_docling=False,
        ocr_enabled=False,
    )
    result = extract_variables(ingested.output_dir, source=memo_pdf, entity_ref=ENTITY_REF)
    assert result["unresolved"] == []
    (record,) = result["records"]
    assert record["status"] == "asserted"
    assert record["value_structured"] == {
        "unit": "percent_per_annum",
        "schedule": [
            {"rate": 1.55, "basis": "capital commitments", "period": "investment period"},
            {"rate": 1.35, "basis": "invested capital", "period": "thereafter"},
        ],
    }


@pytest.mark.parametrize(
    ("name", "bullets"),
    [
        (
            "supported_then_competing",
            [SUPPORTED_STAFF_FEE_BULLET, COMPETING_STAFF_FEE_BULLET],
        ),
        (
            "competing_then_supported",
            [COMPETING_STAFF_FEE_BULLET, SUPPORTED_STAFF_FEE_BULLET],
        ),
    ],
)
def test_synthetic_staff_memo_competing_fee_bullet_stays_unresolved(
    tmp_path: Path,
    name: str,
    bullets: list[str],
) -> None:
    """A competing Management Fee bullet in either order must leave extraction unresolved."""
    memo_pdf = write_synthetic_staff_memo_pdf(tmp_path / f"{name}.pdf", bullets)
    ingested = ingest_document(
        memo_pdf,
        output_dir=tmp_path / "ingest",
        allow_docling=False,
        ocr_enabled=False,
    )
    result = extract_variables(ingested.output_dir, source=memo_pdf, entity_ref=ENTITY_REF)
    assert result["records"] == []
    (unresolved,) = result["unresolved"]
    assert unresolved["status"] == "unresolved"
    assert unresolved["ontology_key"] == "legal.fees.management_rate"
    assert unresolved["reason"] == "multiple_management_fee_candidates"
    assert unresolved["evidence_refs"] == [f"evidence/{ingested.evidence[0]['evidence_id']}.json"]
