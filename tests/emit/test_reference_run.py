"""Tests for fleet-layout reference-run emission."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from doc_lineage.cli import main
from doc_lineage.emit.reference_run import emit_reference_run

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "synthetic_lpa.pdf"
EXPECTED_FACTS = REPO_ROOT / "tests" / "fixtures" / "synthetic_lpa.expected_facts.json"
ENTITY_REF = "fund:summit_arc_special_situations"
AS_OF = "2024-06-30"
SYNTHETIC_FACTS_SHA256 = "3ff0cd60a7b48e7de9ac8807697ad92230b1077d3d176787a11b2a47cb1f83f2"


def _fixture_sha256() -> str:
    return hashlib.sha256(FIXTURE.read_bytes()).hexdigest()


def _write_single_rate_pdf(path: Path) -> Path:
    from reportlab.pdfgen import canvas

    pdf = canvas.Canvas(str(path))
    pdf.drawString(
        72,
        750,
        "1. MANAGEMENT FEE The Partnership shall pay the General Partner an annual "
        "management fee equal to 2.0% of aggregate Capital Commitments.",
    )
    pdf.showPage()
    pdf.save()
    return path


def test_reference_run_writes_fleet_layout(tmp_path: Path) -> None:
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)

    assert (tmp_path / "run.json").is_file()
    assert (tmp_path / "manifest.json").is_file()
    assert (tmp_path / "facts.json").is_file()
    assert (tmp_path / "source" / "synthetic_lpa.pdf").is_file()
    assert (tmp_path / "source" / "synthetic_lpa.pdf").read_bytes() == FIXTURE.read_bytes()

    root_evidence = sorted(tmp_path.glob("evidence-*.json"))
    assert len(root_evidence) == 2
    assert not (tmp_path / "evidence").exists()
    assert not (tmp_path / "artifact-manifest.json").exists()

    for json_file in [
        tmp_path / "run.json",
        tmp_path / "manifest.json",
        tmp_path / "facts.json",
        *root_evidence,
    ]:
        text = json_file.read_text(encoding="utf-8")
        assert text.endswith("\n")
        parsed = json.loads(text)
        assert text == json.dumps(parsed, indent=2, sort_keys=True) + "\n"


def test_facts_json_holds_two_typed_fee_steps(tmp_path: Path) -> None:
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)
    digest = _fixture_sha256()

    payload = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert payload["schema_version"] == "fact-set/v1"
    assert payload["producer"] == "stranske/Doc-Lineage"
    assert payload["dictionary_version"] == "1"

    facts = payload["facts"]
    assert isinstance(facts, list)
    assert len(facts) == 2

    step0, step1 = facts
    assert step0["step"] == 0
    assert step0["value"] == 0.0175
    assert step0["as_reported_value"] == 1.75
    assert step0["step_label"] == "Commitment Period"

    assert step1["step"] == 1
    assert step1["value"] == 0.0125
    assert step1["as_reported_value"] == 1.25
    assert step1["step_label"] == "thereafter"

    for fact in facts:
        assert fact["schema_version"] == "tracked-variable/v1"
        assert fact["ontology_key"] == "fees.management_fee_rate"
        assert fact["ontology_family"] == "clause"
        assert fact["unit"] == "ratio_per_year"
        assert fact["as_reported_unit"] == "percent_per_year"
        assert fact["entity_ref"] == ENTITY_REF
        assert fact["as_of"] == AS_OF
        assert fact["text_basis"] == "native"
        assert fact["status"] == "asserted"
        assert fact["document_id"] == f"document:{digest}"
        assert fact["provenance"]["mirror"] == {
            "mirror_root": ".",
            "blob_path": "source/synthetic_lpa.pdf",
            "page_anchor": "#page=1",
        }


def test_each_fact_has_its_own_evidence(tmp_path: Path) -> None:
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)
    digest = _fixture_sha256()

    facts_text = (tmp_path / "facts.json").read_text(encoding="utf-8")
    assert str(tmp_path) not in facts_text
    facts = json.loads(facts_text)["facts"]
    assert len(facts) == 2

    variable_ids = [fact["variable_id"] for fact in facts]
    assert len(set(variable_ids)) == 2
    for variable_id in variable_ids:
        assert re.fullmatch(r"var:[0-9a-f]{64}", variable_id)

    evidence_ids = [fact["evidence"]["evidence_id"] for fact in facts]
    assert len(set(evidence_ids)) == 2

    embedded_by_id = {}
    for fact in facts:
        evidence = fact["evidence"]
        assert evidence["fact_ref"] == fact["variable_id"]
        assert evidence["source_id"] == digest
        embedded_by_id[evidence["evidence_id"]] = evidence

    root_files = sorted(tmp_path.glob("evidence-*.json"))
    assert len(root_files) == 2
    for path in root_files:
        raw = path.read_text(encoding="utf-8")
        assert str(tmp_path) not in raw
        loaded = json.loads(raw)
        assert loaded["evidence_id"] in embedded_by_id
        assert loaded == embedded_by_id[loaded["evidence_id"]]


def test_evidence_pages_match_expected_file(tmp_path: Path) -> None:
    emit_reference_run(FIXTURE, tmp_path, entity_ref=ENTITY_REF, as_of=AS_OF)

    facts = json.loads((tmp_path / "facts.json").read_text(encoding="utf-8"))["facts"]
    expected = json.loads(EXPECTED_FACTS.read_text(encoding="utf-8"))
    assert len(facts) == len(expected)

    for fact, exp in zip(facts, expected, strict=True):
        assert fact["step"] == exp["step"]
        assert fact["evidence"]["locator"]["page"] == exp["page"]
        assert fact["value"] == exp["value"]
        assert fact["step_label"] == exp["step_label"]


def test_facts_json_is_byte_identical_on_rerun(tmp_path: Path) -> None:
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


def test_emit_reference_run_script_preserves_pinned_facts_digest(tmp_path: Path) -> None:
    completed = subprocess.run(
        [
            "bash",
            str(REPO_ROOT / "scripts" / "emit_reference_run.sh"),
            str(tmp_path),
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr or completed.stdout
    digest = hashlib.sha256((tmp_path / "facts.json").read_bytes()).hexdigest()
    assert digest == SYNTHETIC_FACTS_SHA256


def _emitted_bundle_files(out_dir: Path) -> set[str]:
    emitted: set[str] = set()
    for path in out_dir.rglob("*"):
        if path.is_file():
            rel = path.relative_to(out_dir).as_posix()
            if rel != "manifest.json":
                emitted.add(rel)
    return emitted


def test_run_record_conforms(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    emit_reference_run(FIXTURE, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    registry_path = tmp_path / "backplane_participants.json"
    registry_path.write_text(
        json.dumps(
            {
                "schema_version": "backplane-participants/v1",
                "participants": [
                    {
                        "repo": "stranske/Doc-Lineage",
                        "role": "producer",
                        "status": "emitting",
                        "required_sections": ["evidence_refs", "identity_refs"],
                        "emitted_evidence_policy": "manifest-evidence-closure/v1",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    result = subprocess.run(
        [
            sys.executable,
            str(REPO_ROOT / "scripts" / "validate_run_contract.py"),
            str(out_dir / "run.json"),
            "--manifest",
            str(out_dir / "manifest.json"),
            "--registry",
            str(registry_path),
            "--repo",
            "stranske/Doc-Lineage",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr + result.stdout
    assert "conforms to run-contract/v1" in result.stdout

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    facts_entries = [entry for entry in manifest["artifacts"] if entry["path"] == "facts.json"]
    assert len(facts_entries) == 1
    assert facts_entries[0]["kind"] == "tracked_variables"
    assert (
        facts_entries[0]["sha256"]
        == hashlib.sha256((out_dir / "facts.json").read_bytes()).hexdigest()
    )

    manifest_paths = [entry["path"] for entry in manifest["artifacts"]]
    assert len(manifest_paths) == len(set(manifest_paths))
    assert set(manifest_paths) == _emitted_bundle_files(out_dir)

    for entry in manifest["artifacts"]:
        on_disk = out_dir / entry["path"]
        disk_bytes = on_disk.read_bytes()
        assert entry["sha256"] == hashlib.sha256(disk_bytes).hexdigest()
        assert entry["bytes"] == len(disk_bytes)

    run_entries = [entry for entry in manifest["artifacts"] if entry["path"] == "run.json"]
    assert len(run_entries) == 1
    assert run_entries[0]["kind"] == "envelope"


def test_single_rate_fee_omits_step_fields(tmp_path: Path) -> None:
    pdf_path = _write_single_rate_pdf(tmp_path / "single_rate.pdf")
    out_dir = tmp_path / "out"
    emit_reference_run(pdf_path, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    facts = json.loads((out_dir / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert len(facts) == 1
    fact = facts[0]
    assert fact["value"] == 0.02
    assert fact["as_reported_value"] == 2.0
    assert "step" not in fact
    assert "step_label" not in fact


def test_reference_run_cli_and_invalid_as_of(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out_dir = tmp_path / "cli-out"
    exit_code = main(
        [
            "reference-run",
            str(FIXTURE),
            "--output",
            str(out_dir),
            "--entity-ref",
            ENTITY_REF,
            "--as-of",
            AS_OF,
        ]
    )
    assert exit_code == 0
    assert (out_dir / "facts.json").is_file()
    assert (out_dir / "run.json").is_file()

    bad_code = main(
        [
            "reference-run",
            str(FIXTURE),
            "--output",
            str(tmp_path / "bad-out"),
            "--entity-ref",
            ENTITY_REF,
            "--as-of",
            "2024-02-30",
        ]
    )
    assert bad_code == 1
    assert "as_of" in capsys.readouterr().err


def test_emit_package_loads_reference_run_lazily() -> None:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "src")
    for snippet in (
        "import sys, doc_lineage.emit as emit; "
        "assert 'doc_lineage.emit.reference_run' not in sys.modules; "
        "assert callable(emit.emit_reference_run); "
        "assert 'doc_lineage.emit.reference_run' in sys.modules",
        "import doc_lineage.ingest",
        "import doc_lineage.extract.variables",
        "from doc_lineage.emit import emit_reference_run; assert callable(emit_reference_run)",
    ):
        result = subprocess.run(
            [sys.executable, "-c", snippet],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, f"{snippet!r} failed: {result.stderr}"


def test_reference_run_rejects_nonempty_destination_across_entities(tmp_path: Path) -> None:
    out_dir = tmp_path / "bundle"
    emit_reference_run(FIXTURE, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    original_facts = (out_dir / "facts.json").read_bytes()
    original_evidence = sorted(p.name for p in out_dir.glob("evidence-*.json"))
    assert len(original_evidence) == 2

    with pytest.raises(ValueError, match="empty"):
        emit_reference_run(FIXTURE, out_dir, entity_ref="fund:other_entity", as_of=AS_OF)

    assert (out_dir / "facts.json").read_bytes() == original_facts
    assert sorted(p.name for p in out_dir.glob("evidence-*.json")) == original_evidence


_SINGLE_RATE_FEE = (
    "1. MANAGEMENT FEE The Partnership shall pay the General Partner an annual "
    "management fee equal to 2.0% of aggregate Capital Commitments."
)


def _write_mixed_native_fee_pdf(path: Path) -> None:
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    image = Image.new("RGB", (240, 120), "white")
    ImageDraw.Draw(image).text((20, 50), "SYNTHETIC SCANNED CLAUSE", fill="black")
    pdf = canvas.Canvas(str(path), pageCompression=0)
    pdf.drawString(72, 750, _SINGLE_RATE_FEE)
    pdf.showPage()
    pdf.drawImage(ImageReader(image), 72, 600, width=240, height=120)
    pdf.showPage()
    pdf.save()


def _write_ocr_only_fee_pdf(path: Path) -> None:
    from PIL import Image, ImageDraw
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas

    image = Image.new("RGB", (400, 120), "white")
    ImageDraw.Draw(image).text((10, 50), "SCANNED FEE PAGE", fill="black")
    pdf = canvas.Canvas(str(path), pageCompression=0)
    pdf.drawImage(ImageReader(image), 72, 600, width=400, height=120)
    pdf.showPage()
    pdf.save()


def _load_run_summary(out_dir: Path) -> dict[str, object]:
    return json.loads((out_dir / "run.json").read_text(encoding="utf-8"))["inputs"]["summary"]


@pytest.mark.parametrize(
    ("fixture_factory", "ocr_recognizer", "expected_basis", "expected_pages", "fact_basis"),
    [
        pytest.param(
            lambda tmp: FIXTURE,
            None,
            "native",
            2,
            "native",
            id="native_only",
        ),
        pytest.param(
            lambda tmp: _write_ocr_only_fee_pdf(tmp / "ocr_fee.pdf") or tmp / "ocr_fee.pdf",
            lambda: _SINGLE_RATE_FEE,
            "ocr",
            1,
            "ocr",
            id="ocr_only",
        ),
        pytest.param(
            lambda tmp: _write_mixed_native_fee_pdf(tmp / "mixed_fee.pdf") or tmp / "mixed_fee.pdf",
            lambda: "Supplemental scanned paragraph",
            "mixed",
            2,
            "native",
            id="mixed",
        ),
    ],
)
def test_run_summary_records_document_basis(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fixture_factory: object,
    ocr_recognizer: object | None,
    expected_basis: str,
    expected_pages: int,
    fact_basis: str,
) -> None:
    from doc_lineage import ingest as ingest_module
    from doc_lineage.extract.ocr import CallableOCRBackend

    source = fixture_factory(tmp_path)
    assert isinstance(source, Path)

    if ocr_recognizer is not None:
        fee_text = ocr_recognizer()

        def recognize(image, *, rotation=0):
            return fee_text

        monkeypatch.setattr(
            ingest_module,
            "default_ocr_backend",
            lambda: CallableOCRBackend(recognize),
        )

    out_dir = tmp_path / "out"
    emit_reference_run(source, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    summary = _load_run_summary(out_dir)
    assert summary["text_basis"] == expected_basis
    assert summary["pages_with_text"] == expected_pages

    facts = json.loads((out_dir / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert len(facts) >= 1
    assert facts[0]["text_basis"] == fact_basis


def test_run_summary_partial_ingest_document_basis(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from doc_lineage import ingest as ingest_module
    from doc_lineage.extract.ocr import CallableOCRBackend
    from tests.ingest.test_ingest_synthetic_pdf import _write_ocr_ingest_pdf

    source = tmp_path / "partial.pdf"
    _write_ocr_ingest_pdf(source, native=True, scanned_pages=2)
    calls: list[int] = []

    def recognize(image, *, rotation=0):
        calls.append(1)
        return "Recovered page two" if len(calls) == 1 else None

    monkeypatch.setattr(
        ingest_module,
        "default_ocr_backend",
        lambda: CallableOCRBackend(recognize),
    )

    out_dir = tmp_path / "out"
    emit_reference_run(source, out_dir, entity_ref=ENTITY_REF, as_of=AS_OF)

    facts = json.loads((out_dir / "facts.json").read_text(encoding="utf-8"))["facts"]
    assert facts == []

    summary = _load_run_summary(out_dir)
    assert summary["text_basis"] == "mixed"
    assert summary["pages_with_text"] == 2


def test_reference_run_rejects_symlinked_parent_and_output_dirs(tmp_path: Path) -> None:
    external_dir = tmp_path / "external"
    external_dir.mkdir()
    sentinel_pdf = external_dir / FIXTURE.name
    sentinel_bytes = b"sentinel-external-pdf-bytes"
    sentinel_pdf.write_bytes(sentinel_bytes)

    out_with_symlink_source = tmp_path / "out-with-symlink-source"
    out_with_symlink_source.mkdir()
    (out_with_symlink_source / "source").symlink_to(external_dir, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        emit_reference_run(FIXTURE, out_with_symlink_source, entity_ref=ENTITY_REF, as_of=AS_OF)
    assert sentinel_pdf.read_bytes() == sentinel_bytes

    external_empty = tmp_path / "external-empty"
    external_empty.mkdir()
    symlink_out = tmp_path / "symlink-out"
    symlink_out.symlink_to(external_empty, target_is_directory=True)

    with pytest.raises(ValueError, match="symlink"):
        emit_reference_run(FIXTURE, symlink_out, entity_ref=ENTITY_REF, as_of=AS_OF)
    assert list(external_empty.iterdir()) == []
