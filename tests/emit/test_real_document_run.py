"""Tests for fleet-layout reference-run emission on a real public staff memo."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from doc_lineage.emit.reference_run import emit_reference_run
from tests.conftest import (
    patch_raw_byte_font_routing,
    patch_staff_fee_grammar_without_first_close_discount,
    write_synthetic_staff_memo_pdf,
)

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
    patch_raw_byte_font_routing(monkeypatch)
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)
    facts = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert facts == []


def test_deliberate_break_staff_fee_grammar_requires_first_close_discount(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The RI memo fee sentence needs the optional first-close discount clause."""
    patch_staff_fee_grammar_without_first_close_discount(monkeypatch)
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


@pytest.mark.parametrize(
    ("name", "bullets"),
    [
        (
            "supported_then_competing",
            [
                "\u2022 Management Fee: 1.55% of capital commitments during the investment period, "
                "including a 15bps first-close discount. Afterward, 1.35% of invested capital.",
                "\u2022 Management Fee: 2% instead.",
            ],
        ),
        (
            "competing_then_supported",
            [
                "\u2022 Management Fee: 2% instead.",
                "\u2022 Management Fee: 1.55% of capital commitments during the investment period, "
                "including a 15bps first-close discount. Afterward, 1.35% of invested capital.",
            ],
        ),
    ],
)
def test_competing_staff_fee_bullet_emits_no_facts_and_unresolved_warning(
    tmp_path: Path,
    name: str,
    bullets: list[str],
) -> None:
    memo_pdf = write_synthetic_staff_memo_pdf(tmp_path / f"{name}.pdf", bullets)
    out_dir = tmp_path / "run"
    emit_reference_run(memo_pdf, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    facts = json.loads((out_dir / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert facts == []
    assert list(out_dir.glob("evidence-*.json")) == []

    run_record = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
    assert run_record["status"] == "partial"
    assert run_record["outputs"]["summary"]["fact_count"] == 0
    assert run_record["outputs"]["summary"]["unresolved_count"] == 1
    assert run_record["outputs"]["summary"]["evidence_count"] == 0
    (warning,) = run_record["warnings"]
    assert warning["code"] == "multiple_management_fee_candidates"
    assert warning["severity"] == "warning"
    assert "unresolved" in warning["message"]


def test_deliberate_break_bypassing_bullet_candidate_count_emits_competing_facts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Proves pre-fix reference-run behavior: bypassing bullet counting emits confident facts."""
    import doc_lineage.ingest as ingest

    monkeypatch.setattr(ingest, "_staff_fee_candidate_count", lambda _text: 1)
    memo_pdf = write_synthetic_staff_memo_pdf(
        tmp_path / "deliberate-break-competing-ref.pdf",
        [
            "\u2022 Management Fee: 1.55% of capital commitments during the investment period, "
            "including a 15bps first-close discount. Afterward, 1.35% of invested capital.",
            "\u2022 Management Fee: 2% instead.",
        ],
    )
    out_dir = tmp_path / "run"
    emit_reference_run(memo_pdf, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    facts = json.loads((out_dir / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert len(facts) == 2
    run_record = json.loads((out_dir / "run.json").read_text(encoding="utf-8"))
    assert run_record["status"] == "success"
    assert run_record["outputs"]["summary"]["fact_count"] == 2
    assert run_record["outputs"]["summary"]["unresolved_count"] == 0
    assert run_record["warnings"] == []
