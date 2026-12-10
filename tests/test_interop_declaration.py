"""Checks for the interop producer declaration and source-grounded expected pages."""

from __future__ import annotations

import json
import os
from pathlib import Path

from pypdf import PdfReader

REPO_ROOT = Path(__file__).resolve().parents[1]
PRODUCER_PATH = REPO_ROOT / "interop" / "producer.json"
EXPECTED_PAGES_PATH = REPO_ROOT / "interop" / "expected_pages.json"
REFERENCE_PDF_PATH = REPO_ROOT / "tests" / "fixtures" / "synthetic_lpa.pdf"

EXPECTED_PDF_RATES: dict[tuple[str, int], str] = {
    ("fees.management_fee_rate", 0): "1.75%",
    ("fees.management_fee_rate", 1): "1.25%",
}


def test_expected_pages_match_the_source_pdf_text() -> None:
    """Every declared expected page must contain the corresponding rate text in the source PDF."""
    payload = json.loads(EXPECTED_PAGES_PATH.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "interop-expected-pages/v1"
    facts = payload["facts"]
    assert isinstance(facts, list) and facts

    reader = PdfReader(REFERENCE_PDF_PATH)
    seen: set[tuple[str, int]] = set()
    for entry in facts:
        key = (entry["ontology_key"], entry["step"])
        assert key in EXPECTED_PDF_RATES, f"unexpected expected-pages entry: {key!r}"
        page_index = entry["page_index"]
        assert isinstance(page_index, int) and not isinstance(page_index, bool)
        assert (
            0 <= page_index < len(reader.pages)
        ), f"page_index {page_index} out of range for {REFERENCE_PDF_PATH.name}"
        page_text = reader.pages[page_index].extract_text() or ""
        expected_rate = EXPECTED_PDF_RATES[key]
        assert expected_rate in page_text, (
            f"expected {expected_rate!r} for {key!r} on page_index {page_index}, "
            f"got text: {page_text!r}"
        )
        seen.add(key)

    assert seen == set(EXPECTED_PDF_RATES)


def test_producer_declaration_runs_the_reference_run_script() -> None:
    """interop/producer.json must point to the executable reference-run script within 120s."""
    payload = json.loads(PRODUCER_PATH.read_text(encoding="utf-8"))
    assert payload["schema_version"] == "interop-producer/v1"
    assert payload["repo"] == "stranske/Doc-Lineage"

    reference_run = payload["reference_run"]
    command = reference_run["command"]
    assert isinstance(command, list) and command
    assert "scripts/emit_reference_run.sh" in command
    assert "{output}" in command

    script_path = REPO_ROOT / "scripts" / "emit_reference_run.sh"
    assert script_path.is_file(), f"missing reference run script: {script_path}"
    assert os.access(script_path, os.X_OK), f"reference run script is not executable: {script_path}"

    timeout_seconds = reference_run["timeout_seconds"]
    assert isinstance(timeout_seconds, int) and not isinstance(timeout_seconds, bool)
    assert 1 <= timeout_seconds <= 120
