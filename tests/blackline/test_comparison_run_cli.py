"""Actual PDFs and independent CLI processes; no substituted ingest/parser output."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal

import pytest
from reportlab.pdfgen import canvas

from doc_lineage.blackline import (
    DocumentSections,
    Section,
    align_sections,
    build_section_tree,
    create_section_comparison,
    lineage_edge_for,
    load_section_comparison,
    load_section_ingest,
)
from doc_lineage.extract.variables import load_ingest
from doc_lineage.identity import sha256_bytes
from doc_lineage.ingest import Segment

ROOT = Path(__file__).resolve().parents[2]

HashConsistentMalformation = Literal[
    "page_beyond_coverage",
    "unreadable_page",
    "duplicate_segment_page",
    "missing_segment_evidence",
    "shifted_locator",
    "boolean_locator_order",
]

MALFORMATION_DIAGNOSTICS: dict[HashConsistentMalformation, str] = {
    "page_beyond_coverage": "ingest coverage provenance mismatch",
    "unreadable_page": "ingest coverage provenance mismatch",
    "duplicate_segment_page": "invalid segments payload",
    "missing_segment_evidence": "missing segment evidence reference",
    "shifted_locator": "segment/evidence provenance mismatch",
    "boolean_locator_order": "segment/evidence provenance mismatch",
}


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


def make_runs(root: Path) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    for name, fee, headings in [
        ("before", "two", ["1. FEES", "2. TERM", "2. TERM", "3. NOTICE"]),
        ("after", "three", ["1. FEES", "2. TERM", "4. TAXES"]),
    ]:
        source = root / f"{name}.pdf"
        pdf = canvas.Canvas(str(source), invariant=1)
        # One section per page gives real backend-independent segment boundaries.
        for header in headings:
            pdf.drawString(72, 720, header)
            pdf.drawString(72, 700, f"The fee is {fee} percent.")
            pdf.showPage()
        pdf.save()
        before = source.read_bytes()
        result = cli(
            "ingest", source, "--output", root / name, "--no-docling", "--no-ocr", cwd=root
        )
        assert result.returncode == 0, result.stderr
        assert source.read_bytes() == before, "INGEST_PRESERVES_ORIGINAL"
        manifest = json.loads((root / name / "artifact-manifest.json").read_bytes())
        snapshot = root / name / f"source-{manifest['source']['sha256']}.bin"
        assert snapshot.read_bytes() == before
        source.unlink()  # Comparison has only persisted run directories.
    return root / "before", root / "after"


@pytest.fixture
def runs(tmp_path: Path) -> tuple[Path, Path]:
    return make_runs(tmp_path)


def make_partial_gap_runs(root: Path) -> tuple[Path, Path]:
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


def _section_by_id(sections: DocumentSections, section_id: str) -> Section:
    for section in sections.sections:
        if section.section_id == section_id:
            return section
    raise AssertionError(f"missing section {section_id}")


def _evidence_locator_pages(run: Path) -> list[int]:
    pages: list[int] = []
    for path in sorted((run / "evidence").glob("*.json")):
        pages.append(int(json.loads(path.read_bytes())["locator"]["page"]))
    return pages


def _sync_manifest_artifact(run: Path, relative: str, raw: bytes) -> None:
    manifest_path = run / "artifact-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    for entry in manifest["artifacts"]:
        if entry["path"] == relative:
            entry.update(sha256=sha256_bytes(raw), bytes=len(raw))
    manifest_path.write_bytes(json.dumps(manifest, indent=2).encode())


def _rewrite_ingest_json(
    run: Path,
    relative: str,
    change: Callable[[dict[str, Any]], None],
    *,
    rehash: bool = True,
) -> None:
    target = run / relative
    payload = json.loads(target.read_bytes())
    change(payload)
    raw = json.dumps(payload, indent=2).encode()
    target.write_bytes(raw)
    if rehash:
        _sync_manifest_artifact(run, relative, raw)


def apply_hash_consistent_malformation(run: Path, kind: HashConsistentMalformation) -> None:
    """Mutate a persisted ingest so manifest digests still match on-disk bytes."""
    if kind == "page_beyond_coverage":
        _rewrite_ingest_json(
            run,
            "segments.json",
            lambda payload: payload["coverage"].update(pages_total=1),
        )
    elif kind == "unreadable_page":
        coverage = json.loads((run / "segments.json").read_bytes())["coverage"]

        def _mark_first_page_unreadable(payload: dict[str, Any]) -> None:
            payload["unreadable_pages"] = [1]
            payload["coverage"] = {
                **coverage,
                "status": "partial",
                "pages_unreadable": 1,
                "pages_with_text_layer": coverage["pages_with_text_layer"] - 1,
            }

        _rewrite_ingest_json(run, "segments.json", _mark_first_page_unreadable)
    elif kind == "duplicate_segment_page":
        target = run / "segments.json"
        # Keep the valid page last so a last-key-wins decoder misses the conflict.
        raw, replacements = re.subn(
            rb'"page"\s*:', b'"page": 0, "page":', target.read_bytes(), count=1
        )
        assert replacements == 1
        target.write_bytes(raw)
        _sync_manifest_artifact(run, "segments.json", raw)
    elif kind == "missing_segment_evidence":
        manifest_path = run / "artifact-manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["artifacts"] = [
            entry
            for entry in manifest["artifacts"]
            if entry["path"] == "segments.json" or entry["path"].startswith("source-")
        ]
        manifest_path.write_bytes(json.dumps(manifest, indent=2).encode())
    else:
        evidence_path = next(
            path
            for path in (run / "evidence").glob("*.json")
            if json.loads(path.read_bytes())["locator"]["order"] == 1
        )

        def _change_locator(payload: dict[str, Any]) -> None:
            if kind == "boolean_locator_order":
                payload["locator"]["order"] = True
            else:
                segments = json.loads((run / "segments.json").read_bytes())["segments"]
                other_page = segments[-1]["page"] - 1
                assert other_page != payload["locator"]["page"]
                payload["locator"]["page"] = other_page

        _rewrite_ingest_json(run, evidence_path.relative_to(run).as_posix(), _change_locator)


def test_independent_ingest_compare_lookup_replay(runs: tuple[Path, Path], tmp_path: Path) -> None:
    left, right = runs
    store = tmp_path / "store"
    result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stderr == ""
    cid = result.stdout.strip()
    assert re.fullmatch(r"cmp_[0-9a-f]{32}", cid)
    artifact = store / f"{cid}.json"
    raw = artifact.read_bytes()
    record = json.loads(raw)
    assert record["coverage"] == {
        "original": {"status": "complete", "unreadable_pages": []},
        "modified": {"status": "complete", "unreadable_pages": []},
    }
    trees = []
    for role, run in [("original", left), ("modified", right)]:
        payload_bytes = (run / "segments.json").read_bytes()
        manifest_bytes = (run / "artifact-manifest.json").read_bytes()
        payload = json.loads(payload_bytes)
        manifest = json.loads(manifest_bytes)
        binding = record["identity"][role]
        assert binding == {
            "source_sha256": manifest["source"]["sha256"],
            "segments_sha256": hashlib.sha256(payload_bytes).hexdigest(),
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        }
        trees.append(
            build_section_tree(
                [Segment(**s) for s in payload["segments"]], source_sha256=binding["source_sha256"]
            )
        )
    assert (
        record["identity"]["original"]["source_sha256"]
        != record["identity"]["modified"]["source_sha256"]
    )
    expected = [lineage_edge_for(p) for p in align_sections(*trees)]
    assert record["decisions"] == expected, "PERSISTED_SECTION_DECISIONS_MATCH_ENGINE"
    assert [d["pairing_method"] for d in expected] == [
        "section_id",
        "manual_review",
        "manual_review",
        "manual_review",
        "manual_review",
    ]
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    replay = cli("lookup-section-pairing", cid, "--store", store, cwd=elsewhere)
    assert replay.returncode == 0, replay.stderr
    assert json.loads(replay.stdout) == record
    assert artifact.read_bytes() == raw, "LOOKUP_MUST_NOT_REWRITE"
    relocated = tmp_path / "moved"
    relocated.mkdir()
    for directory in [left, right, store]:
        shutil.move(str(directory), relocated / directory.name)
    assert load_section_comparison(cid, store=relocated / "store") == record


def test_partial_ingest_gap_pair_sections_lookup_replay(tmp_path: Path) -> None:
    left, right = make_partial_gap_runs(tmp_path)
    left_segments = json.loads((left / "segments.json").read_bytes())["segments"]
    right_segments = json.loads((right / "segments.json").read_bytes())["segments"]
    _, left_tree, _, left_coverage = load_section_ingest(left)
    _, right_tree, _, right_coverage = load_section_ingest(right)
    assert left_coverage == {"status": "partial", "unreadable_pages": [2]}
    assert right_coverage == {"status": "partial", "unreadable_pages": [2]}

    fees_left = _section_by_id(left_tree, "1")
    term_left = _section_by_id(left_tree, "2")
    assert fees_left.segment_ids == (left_segments[0]["segment_id"],)
    assert term_left.segment_ids == (left_segments[1]["segment_id"],)
    fees_right = _section_by_id(right_tree, "1")
    term_right = _section_by_id(right_tree, "2")
    assert fees_right.segment_ids == (right_segments[0]["segment_id"],)
    assert term_right.segment_ids == (right_segments[1]["segment_id"],)
    assert sorted(_evidence_locator_pages(left)) == [0, 2]
    assert sorted(_evidence_locator_pages(right)) == [0, 2]

    store = tmp_path / "store"
    result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "original run has partial ingest coverage with unreadable page(s) 2" in result.stderr
    assert "modified run has partial ingest coverage with unreadable page(s) 2" in result.stderr
    cid = result.stdout.strip()
    record = json.loads((store / f"{cid}.json").read_bytes())
    assert record["coverage"] == {
        "original": {"status": "partial", "unreadable_pages": [2]},
        "modified": {"status": "partial", "unreadable_pages": [2]},
    }

    relocated = tmp_path / "moved"
    relocated.mkdir()
    for directory in [left, right, store]:
        shutil.move(str(directory), relocated / directory.name)
    assert load_section_comparison(cid, store=relocated / "store") == record

    _, left_reload, _, left_reload_coverage = load_section_ingest(relocated / "before")
    _, right_reload, _, right_reload_coverage = load_section_ingest(relocated / "after")
    assert left_reload_coverage == {"status": "partial", "unreadable_pages": [2]}
    assert right_reload_coverage == {"status": "partial", "unreadable_pages": [2]}
    assert _section_by_id(left_reload, "1").segment_ids == (left_segments[0]["segment_id"],)
    assert _section_by_id(right_reload, "2").segment_ids == (right_segments[1]["segment_id"],)
    assert sorted(_evidence_locator_pages(relocated / "before")) == [0, 2]
    assert sorted(_evidence_locator_pages(relocated / "after")) == [0, 2]

    apply_hash_consistent_malformation(relocated / "before", "shifted_locator")
    with pytest.raises(ValueError, match="^segment/evidence provenance mismatch$"):
        load_section_comparison(cid, store=relocated / "store")


def test_pair_sections_records_and_warns_on_unreadable_pages(tmp_path: Path) -> None:
    from doc_lineage.blackline import _canonical_bytes

    runs_root = tmp_path / "runs"
    runs_root.mkdir()
    before_pdf = runs_root / "before.pdf"
    pdf = canvas.Canvas(str(before_pdf), invariant=1)
    pdf.drawString(72, 720, "1. FEES")
    pdf.drawString(72, 700, "The management fee is two percent.")
    pdf.showPage()
    pdf.drawString(72, 720, "2. KEY PERSON")
    pdf.drawString(72, 700, "Key person terms apply.")
    pdf.showPage()
    pdf.save()

    after_pdf = runs_root / "after.pdf"
    pdf = canvas.Canvas(str(after_pdf), invariant=1)
    pdf.drawString(72, 720, "1. FEES")
    pdf.drawString(72, 700, "The management fee is two percent.")
    pdf.showPage()
    pdf.showPage()  # page 2: unreadable on modified side only
    pdf.save()

    for name, source in [("before", before_pdf), ("after", after_pdf)]:
        ingested = cli(
            "ingest", source, "--output", runs_root / name, "--no-docling", "--no-ocr", cwd=tmp_path
        )
        assert ingested.returncode == 0, ingested.stderr
        source.unlink()

    left, right = runs_root / "before", runs_root / "after"
    store = tmp_path / "store"
    result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "modified run has partial ingest coverage with unreadable page(s) 2" in result.stderr
    assert "original" not in result.stderr
    cid = result.stdout.strip()

    replay = cli("lookup-section-pairing", cid, "--store", store, cwd=tmp_path)
    assert replay.returncode == 0, replay.stderr
    record = json.loads(replay.stdout)
    assert record["schema_version"] == "section-pairing-comparison/v2"
    assert record["coverage"] == {
        "original": {"status": "complete", "unreadable_pages": []},
        "modified": {"status": "partial", "unreadable_pages": [2]},
    }

    # Changing recorded coverage and recomputing record_sha256 must fail lookup.
    artifact = store / f"{cid}.json"
    tampered = json.loads(artifact.read_bytes())
    tampered["coverage"]["modified"] = {"status": "complete", "unreadable_pages": []}
    tampered.pop("record_sha256")
    tampered["record_sha256"] = sha256_bytes(_canonical_bytes(tampered))
    artifact.write_bytes(_canonical_bytes(tampered))
    snapshot = {p.name: p.read_bytes() for p in store.iterdir()}
    failed = cli("lookup-section-pairing", cid, "--store", store, cwd=tmp_path)
    assert failed.returncode == 1
    assert failed.stdout == ""
    assert "comparison coverage tamper" in failed.stderr
    assert {p.name: p.read_bytes() for p in store.iterdir()} == snapshot

    # Retired v1 schema records are rejected explicitly.
    retired = json.loads(_canonical_bytes(record))
    retired.pop("record_sha256")
    retired.pop("coverage")
    retired["schema_version"] = "section-pairing-comparison/v1"
    retired["record_sha256"] = sha256_bytes(_canonical_bytes(retired))
    artifact.write_bytes(_canonical_bytes(retired))
    with pytest.raises(ValueError, match="section-pairing-comparison/v1 is retired"):
        load_section_comparison(cid, store=store)


@pytest.mark.parametrize(
    "failure",
    [
        "unknown",
        "path",
        "order",
        "options",
        "missing",
        "segment",
        "source",
        "manifest",
        "record",
        "decisions",
    ],
)
def test_lookup_fails_before_output(runs: tuple[Path, Path], tmp_path: Path, failure: str) -> None:
    left, right = runs
    store = tmp_path / "store"
    cid = create_section_comparison(left, right, store=store)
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
    elif failure == "missing":
        (left / "segments.json").unlink()
        expected = "missing or unreadable ingest artifact"
    elif failure == "segment":
        with (left / "segments.json").open("ab") as out:
            out.write(b" ")
        expected = "hash/size mismatch"
    elif failure == "source":
        source = next(left.glob("source-*.bin"))
        source.write_bytes(source.read_bytes() + b"\n")
        expected = "hash/size mismatch"
    elif failure == "manifest":
        with (left / "artifact-manifest.json").open("ab") as out:
            out.write(b" ")
        expected = "input tamper"
    else:
        record = json.loads(artifact.read_bytes())
        if failure == "record":
            record["identity"]["mode"] = "native-docx"
        else:
            record["decisions"] = []
        artifact.write_text(json.dumps(record))
        expected = "artifact tamper"
    snapshot = {p.name: p.read_bytes() for p in store.iterdir()}
    result = cli("lookup-section-pairing", selection, "--store", store, *extra, cwd=tmp_path)
    assert result.returncode == 1, result.stdout
    assert result.stdout == ""
    assert expected in result.stderr
    assert "Traceback" not in result.stderr
    assert {p.name: p.read_bytes() for p in store.iterdir()} == snapshot


@pytest.mark.parametrize(
    "failure",
    [
        "segments",
        "manifest",
        "original",
        "legacy",
        "unsafe",
        "symlink",
        "duplicate",
        "schema",
        "binding",
        "row",
        "options",
    ],
)
def test_creation_rejects_invalid_ingest_without_publication(
    runs: tuple[Path, Path], tmp_path: Path, failure: str
) -> None:
    left, right = runs
    manifest_path = left / "artifact-manifest.json"
    manifest = json.loads(manifest_path.read_bytes())
    if failure in {"segments", "manifest", "original"}:
        path = {
            "segments": left / "segments.json",
            "manifest": manifest_path,
            "original": next(left.glob("source-*.bin")),
        }[failure]
        path.unlink()
    elif failure == "legacy":
        manifest["artifacts"] = [
            a for a in manifest["artifacts"] if not a["path"].startswith("source-")
        ]
    elif failure == "unsafe":
        manifest["artifacts"][0]["path"] = "../source.bin"
    elif failure == "symlink":
        path = left / "segments.json"
        backup = left / "backup.json"
        path.rename(backup)
        path.symlink_to(backup)
    elif failure == "duplicate":
        manifest["artifacts"].append(manifest["artifacts"][0])
    elif failure == "schema":
        manifest["tool"] = "other"
    elif failure == "binding":
        manifest["source"]["sha256"] = "0" * 64
    elif failure == "row":
        path = left / "segments.json"
        payload = json.loads(path.read_bytes())
        payload["segments"][0]["order"] = 99
        path.write_text(json.dumps(payload))
        for a in manifest["artifacts"]:
            if a["path"] == "segments.json":
                a.update(
                    sha256=hashlib.sha256(path.read_bytes()).hexdigest(), bytes=path.stat().st_size
                )
    if failure not in {"segments", "manifest", "original"}:
        manifest_path.write_text(json.dumps(manifest))
    store = tmp_path / "never-published"
    args: list[object] = ["--threshold", "nan"] if failure == "options" else []
    result = cli("pair-sections", left, right, "--store", store, *args, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert "Traceback" not in result.stderr
    assert not store.exists(), "INVALID_INPUT_MUST_NOT_PUBLISH"


def test_options_and_order_bind_new_comparison_identity(
    runs: tuple[Path, Path], tmp_path: Path
) -> None:
    left, right = runs
    store = tmp_path / "store"
    records: list[dict[str, Any]] = []
    for a, b, threshold in [(left, right, 0.8), (right, left, 0.8), (left, right, 0.5)]:
        cid = create_section_comparison(a, b, store=store, threshold=threshold)
        records.append(load_section_comparison(cid, store=store))
    assert len({r["comparison_id"] for r in records}) == 3
    assert len({r["identity_sha256"] for r in records}) == 3


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_partial_ingest_fails_creation_without_publication(
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, right = make_partial_gap_runs(tmp_path)
    apply_hash_consistent_malformation(left, malformation)
    store = tmp_path / "never-published"
    result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert MALFORMATION_DIAGNOSTICS[malformation] in result.stderr
    assert "Traceback" not in result.stderr
    assert not store.exists(), "INVALID_INPUT_MUST_NOT_PUBLISH"


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_ingest_fails_creation_without_publication(
    runs: tuple[Path, Path],
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, right = runs
    apply_hash_consistent_malformation(left, malformation)
    store = tmp_path / "never-published"
    result = cli("pair-sections", left, right, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert MALFORMATION_DIAGNOSTICS[malformation] in result.stderr
    assert "Traceback" not in result.stderr
    assert not store.exists(), "INVALID_INPUT_MUST_NOT_PUBLISH"


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_ingest_fails_lookup_after_valid_creation(
    runs: tuple[Path, Path],
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, right = runs
    store = tmp_path / "store"
    cid = create_section_comparison(left, right, store=store)
    apply_hash_consistent_malformation(left, malformation)
    snapshot = {p.name: p.read_bytes() for p in store.iterdir()}
    result = cli("lookup-section-pairing", cid, "--store", store, cwd=tmp_path)
    assert result.returncode == 1
    assert result.stdout == ""
    assert MALFORMATION_DIAGNOSTICS[malformation] in result.stderr
    assert "Traceback" not in result.stderr
    assert {p.name: p.read_bytes() for p in store.iterdir()} == snapshot


@pytest.mark.parametrize("malformation", list(MALFORMATION_DIAGNOSTICS))
def test_hash_consistent_malformed_ingest_fails_load_section_ingest(
    runs: tuple[Path, Path],
    tmp_path: Path,
    malformation: HashConsistentMalformation,
) -> None:
    left, _ = runs
    shifted = tmp_path / f"shifted-{malformation}"
    shutil.copytree(left, shifted)
    apply_hash_consistent_malformation(shifted, malformation)
    with pytest.raises(ValueError, match=rf"^{MALFORMATION_DIAGNOSTICS[malformation]}$"):
        load_section_ingest(shifted)


def test_section_ingest_rejects_non_string_backend(runs: tuple[Path, Path], tmp_path: Path) -> None:
    left, right = runs
    _rewrite_ingest_json(left, "segments.json", lambda payload: payload.update(backend=[]))
    result = cli("pair-sections", left, right, "--store", tmp_path / "store", cwd=tmp_path)
    assert result.returncode == 1
    assert "segments backend binding mismatch" in result.stderr
    assert "Traceback" not in result.stderr
    with pytest.raises(ValueError, match="^segments backend binding mismatch$"):
        load_section_ingest(left)


def test_ingest_readers_reject_duplicate_evidence_locator(runs: tuple[Path, Path]) -> None:
    left, _ = runs
    evidence = next((left / "evidence").glob("*.json"))
    content = evidence.read_bytes()
    # Keep the valid locator last so a last-key-wins decoder sees intact evidence.
    raw = b'{"locator": null,' + content[1:]
    evidence.write_bytes(raw)
    _sync_manifest_artifact(left, evidence.relative_to(left).as_posix(), raw)
    source = next(left.glob("source-*.bin"))

    with pytest.raises(ValueError, match="^duplicate JSON key: locator$"):
        load_section_ingest(left)
    with pytest.raises(ValueError, match="^duplicate JSON key: locator$"):
        load_ingest(left, source)


def _validate_ingest_evidence_without_locator_compare(
    digest: str,
    payload: dict[str, Any],
    segments: list[Segment],
    artifacts: dict[str, bytes],
    *,
    retained_original: str | None = None,
) -> None:
    """Mirror omitting ``persisted != evidence`` in ``validate_ingest_segment_evidence``."""
    from doc_lineage.ingest import SEGMENTS_FILENAME, build_evidence_objects

    backend = payload.get("backend")
    expected = build_evidence_objects(segments, source_id=digest, backend=backend)
    expected_paths = {SEGMENTS_FILENAME}
    if retained_original is not None and retained_original in artifacts:
        expected_paths.add(retained_original)
    for evidence in expected:
        path = f"evidence/{evidence['evidence_id']}.json"
        expected_paths.add(path)
        if path not in artifacts:
            raise ValueError("missing segment evidence reference")
    if set(artifacts) != expected_paths:
        raise ValueError("unexpected or unreferenced ingest evidence artifact")


def test_deliberate_break_shifted_locator_requires_evidence_compare(
    runs: tuple[Path, Path],
) -> None:
    """Hash-consistent locator drift must fail before publication (see issue #263)."""
    left, _ = runs
    apply_hash_consistent_malformation(left, "shifted_locator")
    with pytest.raises(ValueError, match=r"^segment/evidence provenance mismatch$"):
        load_section_ingest(left)


def test_deliberate_break_omitted_locator_compare_accepts_shifted_locator(
    runs: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression guard: without persisted-vs-expected evidence equality, drift loads."""
    import doc_lineage.blackline as blackline_mod
    import doc_lineage.ingest as ingest_mod

    stub = _validate_ingest_evidence_without_locator_compare
    monkeypatch.setattr(ingest_mod, "validate_ingest_segment_evidence", stub)
    monkeypatch.setattr(blackline_mod, "validate_ingest_segment_evidence", stub)
    left, _ = runs
    apply_hash_consistent_malformation(left, "shifted_locator")
    load_section_ingest(left)
