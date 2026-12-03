"""Tests for fleet-layout reference-run emission on a real public staff memo."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

import pytest

from doc_lineage.emit.reference_run import emit_reference_run

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = (
    REPO_ROOT
    / "tests"
    / "fixtures"
    / "public_corpus"
    / "ri_sic"
    / "2025-02"
    / "bpea-ix-staff-memo.pdf"
)
EXPECTED_FACTS = (
    REPO_ROOT
    / "tests"
    / "fixtures"
    / "public_corpus"
    / "ri_sic"
    / "2025-02"
    / "bpea-ix-staff-memo.expected_facts.json"
)
ENTITY_REF = "fund:bpea_private_equity_fund_ix"
AS_OF = "2025-02-26"
DOCUMENT_ID = "document:176555769998f0823e4e3cc7545d3f65a327cdfa0f8ab6abbecb19b300db1dc3"
REAL_FACTS_SHA256 = "4862af77ab16f40f142a4a89cbc1468a9ba8eeb22ce197e0c0df45543867d0e8"
REAL_SOURCE_SHA256 = "176555769998f0823e4e3cc7545d3f65a327cdfa0f8ab6abbecb19b300db1dc3"
REAL_EVIDENCE_SHA256 = {
    "evidence-80f4974bae94632a0bf136c3ad75f82e.json": (
        "9acef70c815d4abe8ecb443f2b9c9bc97c0e352f44bd11b5c52205a8823d9303"
    ),
    "evidence-e5b07dc282228a76f3c97c02e918275f.json": (
        "2ccf2ae0f3ce50adb49edaa88f916e9304ef858a2197435a7e33929d792b5bb2"
    ),
}


def test_ri_bpea_ix_memo_gives_two_fee_steps(tmp_path: Path) -> None:
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)

    facts = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))["facts"]
    expected = json.loads(EXPECTED_FACTS.read_text(encoding="utf-8"))
    assert len(facts) == len(expected) == 2

    for fact, exp in zip(facts, expected, strict=True):
        assert fact["step"] == exp["step"]
        assert fact["evidence"]["locator"]["page"] == exp["page"]
        assert fact["value"] == exp["value"]
        assert fact["step_label"] == exp["step_label"]
        assert fact["entity_ref"] == ENTITY_REF
        assert fact["as_of"] == AS_OF
        assert fact["unit"] == "ratio_per_year"
        assert fact["document_id"] == DOCUMENT_ID


def test_deliberate_break_raw_byte_routing_emits_no_management_facts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-fix routing leaves ingest coverage partial, so reference-run emits no facts."""
    import doc_lineage.adapters.docling_segmenter as seg

    real_offline = seg._offline_pages

    def raw_byte_only(data: bytes) -> tuple[object, ...]:
        font_markers = (b"/Font", b"/Encoding", b"/ToUnicode")
        if not any(marker in data for marker in font_markers):
            return seg._fontless_ascii_pages(data)
        return real_offline(data)

    monkeypatch.setattr(seg, "_offline_pages", raw_byte_only)
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)
    facts = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert facts == []


def test_deliberate_break_staff_fee_grammar_requires_first_close_discount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The RI memo fee sentence needs the optional first-close discount clause."""
    import doc_lineage.ingest as ingest

    stripped = re.compile(
        r"Management Fee: "
        + ingest._RATE
        + r"% of capital commitments during the investment period"
        + r"\. Afterward, "
        + ingest._RATE
        + r"% of invested capital\.",
        re.IGNORECASE,
    )
    monkeypatch.setattr(ingest, "_FEE_STAFF", stripped)

    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)
    facts = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert facts == []


def test_real_document_facts_json_is_byte_identical_on_rerun(tmp_path: Path) -> None:
    out_a = tmp_path / "run-a"
    out_b = tmp_path / "run-b"
    first = emit_reference_run(FIXTURE, out_a, entity_ref=ENTITY_REF, as_of=AS_OF)
    second = emit_reference_run(FIXTURE, out_b, entity_ref=ENTITY_REF, as_of=AS_OF)
    assert first["run_id"] == second["run_id"]
    assert (out_a / "facts.json").read_bytes() == (out_b / "facts.json").read_bytes()

    ev_a = sorted(p.name for p in out_a.glob("evidence-*.json"))
    ev_b = sorted(p.name for p in out_b.glob("evidence-*.json"))
    assert ev_a == ev_b
    for name in ev_a:
        assert (out_a / name).read_bytes() == (out_b / name).read_bytes()


def test_emit_real_document_run_script_writes_two_facts(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "emit_real_document_run.sh"),
            str(tmp_path),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    facts = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert len(facts) == 2
    assert [fact["value"] for fact in facts] == [0.0155, 0.0135]


def test_emit_real_document_run_script_preserves_pinned_facts_digest(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "emit_real_document_run.sh"),
            str(tmp_path),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    digest = hashlib.sha256((tmp_path / "facts.json").read_bytes()).hexdigest()
    assert digest == REAL_FACTS_SHA256


def test_emit_real_document_run_script_manifest_pins_join_artifacts(tmp_path: Path) -> None:
    """Manifest bytes vary with run.json provenance; pin join-facing artifact digests instead."""
    completed = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "emit_real_document_run.sh"),
            str(tmp_path),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    by_path = {entry["path"]: entry["sha256"] for entry in manifest["artifacts"]}
    assert by_path["facts.json"] == REAL_FACTS_SHA256
    assert by_path["source/bpea-ix-staff-memo.pdf"] == REAL_SOURCE_SHA256
    assert by_path["run.json"]
    for path, digest in REAL_EVIDENCE_SHA256.items():
        assert by_path[path] == digest
