"""CLI classified section comparison: ingest → classify → lookup replay."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
from reportlab.pdfgen import canvas
from tests.blackline.test_comparison_run_cli import (
    MALFORMATION_DIAGNOSTICS,
    HashConsistentMalformation,
    apply_hash_consistent_malformation,
)

import doc_lineage.blackline as blackline
from doc_lineage.blackline import (
    DocumentSections,
    Section,
    create_classified_section_comparison,
    load_classified_section_comparison,
    load_section_ingest,
)
from doc_lineage.compare.classify import load_class_catalog, load_tier_catalog
from doc_lineage.identity import sha256_bytes

ROOT = Path(__file__).resolve().parents[2]


def cli(*args: object, cwd: Path) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    return subprocess.run(
        [sys.executable, "-m", "doc_lineage.cli", *map(str, args)],
        env=env,
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def make_classified_runs(root: Path) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    for name, fee, headings in [
        ("before", "two", ["1. FEES", "2. TERM", "3. NOTICE"]),
        ("after", "three", ["1. FEES", "2. TERM", "4. TAXES"]),
    ]:
        source = root / f"{name}.pdf"
        pdf = canvas.Canvas(str(source), invariant=1)
        for header in headings:
            pdf.drawString(72, 720, header)
            if header.startswith("1."):
                pdf.drawString(72, 700, f"The management fee is {fee} percent.")
            elif header.startswith("2."):
                pdf.drawString(72, 700, "The term is five years.")
            else:
                pdf.drawString(72, 700, f"The fee is {fee} percent.")
            pdf.showPage()
        pdf.save()
        before = source.read_bytes()
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        assert source.read_bytes() == before
        source.unlink()
    return root / "before", root / "after"


def make_partial_gap_classified_runs(root: Path) -> tuple[Path, Path]:
    """Persisted ingests with partial coverage and a genuine unreadable page gap."""
    root.mkdir(parents=True, exist_ok=True)
    for name, fee in [("before", "two"), ("after", "three")]:
        source = root / f"{name}.pdf"
        pdf = canvas.Canvas(str(source), invariant=1)
        pdf.drawString(72, 720, "1. FEES")
        pdf.drawString(72, 700, f"The management fee is {fee} percent.")
        pdf.showPage()
        pdf.showPage()  # page 2: no text layer → unreadable gap when OCR is off
        pdf.drawString(72, 720, "2. TERM")
        pdf.drawString(72, 700, "The term is five years.")
        pdf.showPage()
        pdf.save()
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        segments = json.loads((root / name / "segments.json").read_bytes())
        assert segments["coverage"]["status"] == "partial"
        assert segments["unreadable_pages"] == [2]
        assert [row["page"] for row in segments["segments"]] == [1, 3]
        source.unlink()
    return root / "before", root / "after"


def make_renumbered_clause_runs(root: Path) -> tuple[Path, Path]:
    """Insert a new clause 2 so same-number pairing would mis-compare headings."""
    root.mkdir(parents=True, exist_ok=True)
    for name, headings in [
        ("before", ["1. FEES", "2. KEY PERSON", "3. TERM"]),
        ("after", ["1. FEES", "2. CARRIED INTEREST", "3. KEY PERSON"]),
    ]:
        source = root / f"{name}.pdf"
        pdf = canvas.Canvas(str(source), invariant=1)
        for header in headings:
            pdf.drawString(72, 720, header)
            pdf.drawString(72, 700, f"Body text under {header}.")
            pdf.showPage()
        pdf.save()
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        source.unlink()
    return root / "before", root / "after"


def make_duplicate_title_mismatch_runs(root: Path) -> tuple[Path, Path]:
    """Duplicate section 2 on the left, one different-titled section 2 on the right."""
    root.mkdir(parents=True, exist_ok=True)
    for name, headings in [
        ("before", ["1. FEES", "2. TERM", "2. TERM"]),
        ("after", ["1. FEES", "2. FEES"]),
    ]:
        source = root / f"{name}.pdf"
        pdf = canvas.Canvas(str(source), invariant=1)
        for header in headings:
            pdf.drawString(72, 720, header)
            pdf.drawString(72, 700, f"Body under {header}.")
            pdf.showPage()
        pdf.save()
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        source.unlink()
    return root / "before", root / "after"


def make_duplicate_runs(root: Path) -> tuple[Path, Path]:
    """Pairing-only duplicate-ID control fixture (same as comparison CLI regression)."""
    root.mkdir(parents=True, exist_ok=True)
    for name, fee, headings in [
        ("before", "two", ["1. FEES", "2. TERM", "2. TERM", "3. NOTICE"]),
        ("after", "three", ["1. FEES", "2. TERM", "4. TAXES"]),
    ]:
        source = root / f"{name}.pdf"
        pdf = canvas.Canvas(str(source), invariant=1)
        for header in headings:
            pdf.drawString(72, 720, header)
            pdf.drawString(72, 700, f"The fee is {fee} percent.")
            pdf.showPage()
        pdf.save()
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        source.unlink()
    return root / "before", root / "after"


def _row_by_section(record: dict[str, Any], section_id: str) -> dict[str, Any]:
    for row in record["classifications"]:
        if row["section_id"] == section_id:
            return row
    raise AssertionError(f"missing classified row for section {section_id}")


def _unresolved_for(record: dict[str, Any], section_id: str) -> list[dict[str, Any]]:
    return [row for row in record["unresolved"] if row["section_id"] == section_id]


@pytest.fixture
def classified_runs(tmp_path: Path) -> tuple[Path, Path]:
    return make_classified_runs(tmp_path)


def test_partial_ingest_gap_classify_lookup_replay(tmp_path: Path) -> None:
    left, right = make_partial_gap_classified_runs(tmp_path)
    left_segments = json.loads((left / "segments.json").read_bytes())["segments"]
    right_segments = json.loads((right / "segments.json").read_bytes())["segments"]
    store = tmp_path / "store"
    result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "original run has partial ingest coverage with unreadable page(s) 2" in result.stderr
    assert "modified run has partial ingest coverage with unreadable page(s) 2" in result.stderr
    cid = result.stdout.strip()
    artifact = store / f"{cid}.json"
    raw = artifact.read_bytes()
    record = json.loads(raw)
    assert record["coverage"] == {
        "original": {"status": "partial", "unreadable_pages": [2]},
        "modified": {"status": "partial", "unreadable_pages": [2]},
    }

    fees = _row_by_section(record, "1")
    assert fees["left_segment_ids"] == [left_segments[0]["segment_id"]]
    assert fees["right_segment_ids"] == [right_segments[0]["segment_id"]]
    assert fees["left_evidence_pages"] == [0]
    assert fees["right_evidence_pages"] == [0]

    term = _row_by_section(record, "2")
    assert term["left_segment_ids"] == [left_segments[1]["segment_id"]]
    assert term["right_segment_ids"] == [right_segments[1]["segment_id"]]
    assert term["left_evidence_pages"] == [2]
    assert term["right_evidence_pages"] == [2]

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    replay = cli("lookup-classified-sections", cid, "--store", store, cwd=elsewhere)
    assert replay.returncode == 0, replay.stderr
    assert json.loads(replay.stdout) == record
    assert artifact.read_bytes() == raw, "LOOKUP_MUST_NOT_REWRITE"

    relocated = tmp_path / "moved"
    relocated.mkdir()
    for directory in [left, right, store]:
        shutil.move(str(directory), relocated / directory.name)
    reloaded = load_classified_section_comparison(cid, store=relocated / "store")
    assert reloaded == record
    fees_reload = _row_by_section(reloaded, "1")
    assert fees_reload["left_segment_ids"] == [left_segments[0]["segment_id"]]
    assert fees_reload["right_segment_ids"] == [right_segments[0]["segment_id"]]
    assert fees_reload["left_evidence_pages"] == [0]
    assert fees_reload["right_evidence_pages"] == [0]
    term_reload = _row_by_section(reloaded, "2")
    assert term_reload["left_segment_ids"] == [left_segments[1]["segment_id"]]
    assert term_reload["right_segment_ids"] == [right_segments[1]["segment_id"]]
    assert term_reload["left_evidence_pages"] == [2]
    assert term_reload["right_evidence_pages"] == [2]

    apply_hash_consistent_malformation(relocated / "before", "shifted_locator")
    with pytest.raises(ValueError, match="^segment/evidence provenance mismatch$"):
        load_classified_section_comparison(cid, store=relocated / "store")


def test_pair_sections_title_mismatch_warning(tmp_path: Path) -> None:
    left, right = make_renumbered_clause_runs(tmp_path)
    store = tmp_path / "store"
    result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    cid = result.stdout.strip()
    assert re.fullmatch(r"cmp_[0-9a-f]{32}", cid)
    assert "2 same-number section pair(s)" in result.stderr
    record = json.loads((store / f"{cid}.json").read_bytes())
    mismatch_decisions = [
        decision
        for decision in record["decisions"]
        if decision.get("manual_review_reason") == "section_title_mismatch"
    ]
    assert {decision["section_id"] for decision in mismatch_decisions} == {"2", "3"}
    fees = next(decision for decision in record["decisions"] if decision["section_id"] == "1")
    assert fees.get("manual_review_reason") != "section_title_mismatch"
    assert fees["pairing_method"] == "section_id"


def test_renumbered_clause_is_not_classified(tmp_path: Path) -> None:
    left, right = make_renumbered_clause_runs(tmp_path)
    store = tmp_path / "store"
    result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "mismatched titles" in result.stderr
    cid = result.stdout.strip()
    _, left_doc, left_segments, _ = load_section_ingest(left)
    _, right_doc, right_segments, _ = load_section_ingest(right)
    left_titles = {section.section_id: section.title for section in left_doc.sections}
    right_titles = {section.section_id: section.title for section in right_doc.sections}

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    replay = cli("lookup-classified-sections", cid, "--store", store, cwd=elsewhere)
    assert replay.returncode == 0, replay.stderr
    record = json.loads(replay.stdout)

    mismatch_rows = [
        row for row in record["unresolved"] if row["reason"] == "section_title_mismatch"
    ]
    assert {row["section_id"] for row in mismatch_rows} == {"2", "3"}

    for row in record["classifications"]:
        section_id = row["section_id"]
        if row["left_segment_ids"] and row["right_segment_ids"]:
            assert left_titles[section_id] == right_titles[section_id]
    assert [row["section_id"] for row in record["classifications"]] == ["1"]

    for row in mismatch_rows:
        section_id = row["section_id"]
        left_section = next(
            section for section in left_doc.sections if section.section_id == section_id
        )
        right_section = next(
            section for section in right_doc.sections if section.section_id == section_id
        )
        left_ids = list(left_section.segment_ids)
        right_ids = list(right_section.segment_ids)
        assert row["left_segment_ids"] == left_ids
        assert row["right_segment_ids"] == right_ids
        assert row["left_evidence_pages"] == sorted(
            {left_segments[segment_id].page - 1 for segment_id in left_ids}
        )
        assert row["right_evidence_pages"] == sorted(
            {right_segments[segment_id].page - 1 for segment_id in right_ids}
        )


def test_duplicate_id_row_keeps_title_mismatch_indicator(tmp_path: Path) -> None:
    left, right = make_duplicate_title_mismatch_runs(tmp_path)
    store = tmp_path / "store"
    result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "mismatched titles" in result.stderr
    record = json.loads((store / f"{result.stdout.strip()}.json").read_bytes())
    dup_rows = [row for row in record["unresolved"] if row["reason"] == "duplicate_section_id"]
    assert any(row.get("section_title_mismatch") for row in dup_rows)


def test_independent_classify_lookup_replay(
    classified_runs: tuple[Path, Path], tmp_path: Path
) -> None:
    left, right = classified_runs
    store = tmp_path / "store"
    result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    cid = result.stdout.strip()
    assert re.fullmatch(r"cmp_[0-9a-f]{32}", cid)
    artifact = store / f"{cid}.json"
    raw = artifact.read_bytes()
    record = json.loads(raw)
    assert record["schema_version"] == "section-classified-comparison/v2"
    assert record["identity"]["options"]["classification_engine"] == "segment-classify/v2"
    assert record["coverage"] == {
        "original": {"status": "complete", "unreadable_pages": []},
        "modified": {"status": "complete", "unreadable_pages": []},
    }
    assert record["identity"]["catalogs"]["segment_classes_sha256"]
    classes = load_class_catalog()
    tiers = load_tier_catalog()

    fee = _row_by_section(record, "1")
    assert fee["change_type"] in {"REVISED", "NEAR_VERBATIM"}
    assert fee["tier"] == classes.tier_for(fee["change_type"])
    assert fee["tier_label"] == tiers.label_for(fee["tier"])
    assert fee["left_segment_ids"] and fee["right_segment_ids"]
    assert fee["left_evidence_pages"] == [0]
    assert fee["right_evidence_pages"] == [0]

    term = _row_by_section(record, "2")
    assert term["change_type"] == "VERBATIM"
    assert term["tier"] == classes.tier_for("VERBATIM")
    assert term["left_evidence_pages"] == [1]
    assert term["right_evidence_pages"] == [1]

    notice = _row_by_section(record, "3")
    assert notice["change_type"] == "UNKNOWN_ABSENCE"
    assert notice["tier"] == classes.tier_for("UNKNOWN_ABSENCE")
    assert notice["left_segment_ids"] and not notice["right_segment_ids"]
    assert notice["left_evidence_pages"] == [2]
    assert notice["right_evidence_pages"] == []

    taxes = _row_by_section(record, "4")
    assert taxes["change_type"] == "NEW"
    assert not taxes["left_segment_ids"] and taxes["right_segment_ids"]
    assert taxes["right_evidence_pages"] == [2]

    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    replay = cli("lookup-classified-sections", cid, "--store", store, cwd=elsewhere)
    assert replay.returncode == 0, replay.stderr
    assert json.loads(replay.stdout) == record
    assert artifact.read_bytes() == raw, "LOOKUP_MUST_NOT_REWRITE"
    relocated = tmp_path / "moved"
    relocated.mkdir()
    for directory in [left, right, store]:
        shutil.move(str(directory), relocated / directory.name)
    assert load_classified_section_comparison(cid, store=relocated / "store") == record


def test_unknown_absence_deliberate_dropped_break_fails(
    classified_runs: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    left, right = classified_runs
    store = tmp_path / "store"
    cid = create_classified_section_comparison(left, right, store=store)
    record = load_classified_section_comparison(cid, store=store)
    assert _row_by_section(record, "3")["change_type"] == "UNKNOWN_ABSENCE"

    import doc_lineage.compare.classify as classify_mod

    original_infer = classify_mod._infer_change_type

    def force_dropped(pair: classify_mod.SegmentPair) -> str:
        if pair.prior_text and not pair.current_text:
            return "DROPPED"
        return original_infer(pair)

    monkeypatch.setattr(classify_mod, "_infer_change_type", force_dropped)
    monkeypatch.setattr(
        blackline,
        "apply_silence_invariant",
        lambda classified, **kwargs: classified,
    )
    broken_id = create_classified_section_comparison(left, right, store=store)
    broken = json.loads((store / f"{broken_id}.json").read_bytes())
    with pytest.raises(AssertionError):
        assert _row_by_section(broken, "3")["change_type"] == "UNKNOWN_ABSENCE"


def test_duplicate_and_low_confidence_stay_unresolved(
    classified_runs: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dup_left, dup_right = make_duplicate_runs(tmp_path / "dup")
    store = tmp_path / "store"
    cid = create_classified_section_comparison(dup_left, dup_right, store=store)
    record = load_classified_section_comparison(cid, store=store)
    dup_rows = _unresolved_for(record, "2")
    assert len(dup_rows) >= 1
    assert all(row["reason"] == "duplicate_section_id" for row in dup_rows)
    assert dup_rows[0]["left_segment_ids"] or dup_rows[0]["right_segment_ids"]
    assert not any(row["section_id"] == "2" for row in record["classifications"])

    left, right = classified_runs
    original_build = blackline.build_section_tree
    call = {"count": 0}

    def low_confidence_tree(segments, *, source_sha256: str) -> DocumentSections:
        doc = original_build(segments, source_sha256=source_sha256)
        call["count"] += 1
        if call["count"] == 1:
            sections = tuple(
                Section(
                    section_id=section.section_id,
                    title=section.title,
                    header_confidence=(
                        0.2 if section.section_id == "1" else section.header_confidence
                    ),
                    segment_ids=section.segment_ids,
                    text=section.text,
                )
                for section in doc.sections
            )
            return DocumentSections(
                source_sha256=doc.source_sha256,
                sections=sections,
                unassigned_char_count=doc.unassigned_char_count,
                unassigned_segment_ids=doc.unassigned_segment_ids,
            )
        return doc

    monkeypatch.setattr(blackline, "build_section_tree", low_confidence_tree)
    store_low = tmp_path / "store-low"
    cid_low = create_classified_section_comparison(left, right, store=store_low, threshold=0.8)
    low_record = json.loads((store_low / f"{cid_low}.json").read_bytes())
    low_rows = [row for row in low_record["unresolved"] if row["reason"] == "low_header_confidence"]
    assert any(row["section_id"] == "1" for row in low_rows)
    assert not any(row["section_id"] == "1" for row in low_record["classifications"])


@pytest.mark.parametrize(
    "failure",
    ["unknown", "path", "order", "options", "record", "classifications", "checksum", "binding"],
)
def test_lookup_rejects_tamper_before_output(
    classified_runs: tuple[Path, Path], tmp_path: Path, failure: str
) -> None:
    left, right = classified_runs
    store = tmp_path / "store"
    cid = create_classified_section_comparison(left, right, store=store)
    artifact = store / f"{cid}.json"
    selection = cid
    extra: list[object] = []
    expected = ""
    if failure == "unknown":
        selection, expected = "cmp_" + "f" * 32, "unknown comparison ID"
    elif failure == "path":
        selection, expected = str(artifact), "not a comparison ID"
    elif failure == "order":
        extra, expected = ["--original-run", right, "--modified-run", left], "source order mismatch"
    elif failure == "options":
        extra, expected = ["--threshold", "0.5"], "pairing options mismatch"
    elif failure == "binding":
        source = next(left.glob("source-*.bin"))
        source.write_bytes(source.read_bytes() + b"\n")
        expected = "hash/size mismatch"
    elif failure == "record":
        record = json.loads(artifact.read_bytes())
        record["identity"]["mode"] = "native-docx"
        artifact.write_text(json.dumps(record))
        expected = "artifact tamper"
    elif failure == "checksum":
        record = json.loads(artifact.read_bytes())
        record["classifications"][0]["tier"] = "T9"
        record.pop("record_sha256", None)
        record["record_sha256"] = sha256_bytes(blackline._canonical_bytes(record))
        artifact.write_text(json.dumps(record) + "\n")
        expected = "classification tamper"
    else:
        record = json.loads(artifact.read_bytes())
        record["classifications"] = []
        artifact.write_text(json.dumps(record))
        expected = "artifact tamper"
    snapshot = {p.name: p.read_bytes() for p in store.iterdir()}
    result = cli("lookup-classified-sections", selection, "--store", store, *extra, cwd=tmp_path)
    assert result.returncode == 1, result.stdout
    assert result.stdout == ""
    assert expected in result.stderr
    assert "Traceback" not in result.stderr
    assert {p.name: p.read_bytes() for p in store.iterdir()} == snapshot


def test_lookup_rejects_unresolved_tamper_with_recomputed_checksum(tmp_path: Path) -> None:
    dup_left, dup_right = make_duplicate_runs(tmp_path / "dup")
    store = tmp_path / "store"
    cid = create_classified_section_comparison(dup_left, dup_right, store=store)
    artifact = store / f"{cid}.json"
    record = json.loads(artifact.read_bytes())
    assert record["unresolved"]
    record["unresolved"][0]["reason"] = "tampered_reason"
    record.pop("record_sha256", None)
    record["record_sha256"] = sha256_bytes(blackline._canonical_bytes(record))
    artifact.write_text(json.dumps(record) + "\n")
    snapshot = {p.name: p.read_bytes() for p in store.iterdir()}
    result = cli("lookup-classified-sections", cid, "--store", store, cwd=tmp_path)
    assert result.returncode == 1, result.stdout
    assert result.stdout == ""
    assert "comparison unresolved pairing tamper" in result.stderr
    assert "Traceback" not in result.stderr
    assert {p.name: p.read_bytes() for p in store.iterdir()} == snapshot


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_partial_ingest_fails_classified_creation_without_publication(
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, right = make_partial_gap_classified_runs(tmp_path)
    apply_hash_consistent_malformation(left, malformation)
    store = tmp_path / "never-published"
    result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert MALFORMATION_DIAGNOSTICS[malformation] in result.stderr
    assert "Traceback" not in result.stderr
    assert not store.exists(), "INVALID_INPUT_MUST_NOT_PUBLISH"


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_ingest_fails_classified_creation_without_publication(
    classified_runs: tuple[Path, Path],
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, right = classified_runs
    apply_hash_consistent_malformation(left, malformation)
    store = tmp_path / "never-published"
    result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert MALFORMATION_DIAGNOSTICS[malformation] in result.stderr
    assert "Traceback" not in result.stderr
    assert not store.exists(), "INVALID_INPUT_MUST_NOT_PUBLISH"


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_ingest_fails_classified_lookup_after_valid_creation(
    classified_runs: tuple[Path, Path],
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, right = classified_runs
    store = tmp_path / "store"
    cid = create_classified_section_comparison(left, right, store=store)
    apply_hash_consistent_malformation(left, malformation)
    snapshot = {p.name: p.read_bytes() for p in store.iterdir()}
    result = cli("lookup-classified-sections", cid, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert MALFORMATION_DIAGNOSTICS[malformation] in result.stderr
    assert "Traceback" not in result.stderr
    assert {p.name: p.read_bytes() for p in store.iterdir()} == snapshot


def test_pairing_loader_rejects_classified_schema(
    classified_runs: tuple[Path, Path], tmp_path: Path
) -> None:
    left, right = classified_runs
    store = tmp_path / "store"
    cid = create_classified_section_comparison(left, right, store=store)
    result = cli("lookup-section-pairing", cid, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert "schema" in result.stderr.lower() or "tamper" in result.stderr.lower()


def _make_revised_side_unread_page_runs(root: Path) -> tuple[Path, Path]:
    """Build real PDFs where only the revised side has an unreadable page 2."""
    root.mkdir(parents=True, exist_ok=True)
    before_pdf = root / "before.pdf"
    pdf = canvas.Canvas(str(before_pdf), invariant=1)
    pdf.drawString(72, 720, "1. FEES")
    pdf.drawString(72, 700, "The management fee is two percent during the commitment period.")
    pdf.showPage()
    pdf.drawString(72, 720, "Thereafter the fee drops to one percent of invested capital.")
    pdf.drawString(72, 700, "2. KEY PERSON")
    pdf.drawString(72, 680, "A key person event suspends the commitment period.")
    pdf.showPage()
    pdf.drawString(72, 720, "3. TERM")
    pdf.drawString(72, 700, "The term of the partnership is ten years.")
    pdf.showPage()
    pdf.drawString(72, 720, "4. NOTICE")
    pdf.drawString(72, 700, "Notices shall be delivered in writing to the partnership.")
    pdf.showPage()
    pdf.save()

    after_pdf = root / "after.pdf"
    pdf = canvas.Canvas(str(after_pdf), invariant=1)
    pdf.drawString(72, 720, "1. FEES")
    pdf.drawString(72, 700, "The management fee is two percent during the commitment period.")
    pdf.showPage()
    pdf.showPage()  # page 2: no text layer -> unreadable on revised side only
    pdf.drawString(72, 720, "3. TERM")
    pdf.drawString(72, 700, "The term of the partnership is ten years.")
    pdf.showPage()
    pdf.drawString(72, 720, "4. NOTICE")
    pdf.drawString(72, 700, "Notices shall be delivered electronically by certified email.")
    pdf.drawString(72, 680, "5. TAXES")
    pdf.drawString(72, 660, "Taxes shall be borne by each limited partner.")
    pdf.showPage()
    pdf.save()

    for name, source in [("before", before_pdf), ("after", after_pdf)]:
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        source.unlink()

    before_seg = json.loads((root / "before" / "segments.json").read_bytes())
    after_seg = json.loads((root / "after" / "segments.json").read_bytes())
    assert before_seg["coverage"]["status"] == "complete"
    assert before_seg["unreadable_pages"] == []
    assert after_seg["coverage"]["status"] == "partial"
    assert after_seg["unreadable_pages"] == [2]
    return root / "before", root / "after"


def test_unread_page_leaves_affected_rows_unresolved(tmp_path: Path) -> None:
    left, right = _make_revised_side_unread_page_runs(tmp_path / "runs")
    store = tmp_path / "store"
    expected_coverage = {
        "original": {"status": "complete", "unreadable_pages": []},
        "modified": {"status": "partial", "unreadable_pages": [2]},
    }

    pair_result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert pair_result.returncode == 0, pair_result.stderr
    assert "modified" in pair_result.stderr and "2" in pair_result.stderr
    assert "original" not in pair_result.stderr
    pair_id = pair_result.stdout.strip()
    pair_lookup = cli("lookup-section-pairing", pair_id, "--store", store, cwd=tmp_path)
    assert pair_lookup.returncode == 0, pair_lookup.stderr
    pair_record = json.loads(pair_lookup.stdout)
    assert pair_record["coverage"] == expected_coverage

    classify_result = cli("classify-sections", left, right, "--store", store, cwd=tmp_path)
    assert classify_result.returncode == 0, classify_result.stderr
    assert "modified" in classify_result.stderr and "2" in classify_result.stderr
    assert "original" not in classify_result.stderr
    cid = classify_result.stdout.strip()
    lookup = cli("lookup-classified-sections", cid, "--store", store, cwd=tmp_path)
    assert lookup.returncode == 0, lookup.stderr
    record = json.loads(lookup.stdout)
    assert record["coverage"] == expected_coverage

    classified_ids = {row["section_id"] for row in record["classifications"]}
    # Section 1 (truncated by unread page 2) and Section 2 (missing on revised side with
    # unread page 2) must not be resolved as REVISED or UNKNOWN_ABSENCE.
    assert "1" not in classified_ids
    assert "2" not in classified_ids
    assert [row["reason"] for row in _unresolved_for(record, "1")] == ["incomplete_ingest_coverage"]
    assert [row["reason"] for row in _unresolved_for(record, "2")] == ["incomplete_ingest_coverage"]
    # Unaffected sections retain their classifications: verbatim page 3, revised page 4,
    # and a new section on the revised side when the original side has complete coverage.
    assert _row_by_section(record, "3")["change_type"] == "VERBATIM"
    assert _row_by_section(record, "4")["change_type"] == "REVISED"
    assert _row_by_section(record, "5")["change_type"] == "NEW"

    # Reverse direction: original side has unreadable page 2, modified side is complete.
    reverse_result = cli("classify-sections", right, left, "--store", store, cwd=tmp_path)
    assert reverse_result.returncode == 0, reverse_result.stderr
    assert "original" in reverse_result.stderr and "2" in reverse_result.stderr
    assert "modified" not in reverse_result.stderr
    reverse_record = load_classified_section_comparison(reverse_result.stdout.strip(), store=store)
    reverse_classified_ids = {row["section_id"] for row in reverse_record["classifications"]}
    assert "1" not in reverse_classified_ids
    assert "2" not in reverse_classified_ids
    assert [row["reason"] for row in _unresolved_for(reverse_record, "1")] == [
        "incomplete_ingest_coverage"
    ]
    assert [row["reason"] for row in _unresolved_for(reverse_record, "2")] == [
        "incomplete_ingest_coverage"
    ]
    assert _row_by_section(reverse_record, "5")["change_type"] == "UNKNOWN_ABSENCE"

    # Tampering recorded coverage and recomputing record_sha256 must fail lookup.
    artifact = store / f"{cid}.json"
    tampered = json.loads(artifact.read_bytes())
    tampered["coverage"]["modified"] = {"status": "complete", "unreadable_pages": []}
    tampered.pop("record_sha256")
    tampered["record_sha256"] = sha256_bytes(blackline._canonical_bytes(tampered))
    artifact.write_bytes(blackline._canonical_bytes(tampered))
    tampered_lookup = cli("lookup-classified-sections", cid, "--store", store, cwd=tmp_path)
    assert tampered_lookup.returncode == 1
    assert tampered_lookup.stdout == ""
    assert "comparison coverage tamper" in tampered_lookup.stderr

    # Retired v1 schema and classification engine are rejected explicitly.
    retired_schema = json.loads(blackline._canonical_bytes(record))
    retired_schema.pop("record_sha256")
    retired_schema.pop("coverage")
    retired_schema["schema_version"] = "section-classified-comparison/v1"
    retired_schema["record_sha256"] = sha256_bytes(blackline._canonical_bytes(retired_schema))
    artifact.write_bytes(blackline._canonical_bytes(retired_schema))
    with pytest.raises(ValueError, match="section-classified-comparison/v1 is retired"):
        load_classified_section_comparison(cid, store=store)

    retired_engine = json.loads(blackline._canonical_bytes(record))
    retired_engine.pop("record_sha256")
    retired_engine["identity"]["options"]["classification_engine"] = "segment-classify/v1"
    retired_engine["identity_sha256"] = sha256_bytes(
        blackline._canonical_bytes(retired_engine["identity"])
    )
    retired_engine["record_sha256"] = sha256_bytes(blackline._canonical_bytes(retired_engine))
    artifact.write_bytes(blackline._canonical_bytes(retired_engine))
    with pytest.raises(ValueError, match="segment-classify/v1 is retired"):
        load_classified_section_comparison(cid, store=store)
