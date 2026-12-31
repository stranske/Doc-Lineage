"""Section-ID blackline pairing over flat ingest segments (B2-005)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from importlib.resources import files
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Any, Literal
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from jsonschema import ValidationError

from doc_lineage.compare.classify import (
    ClassifiedSegment,
    SegmentPair,
    classify_segment,
    load_class_catalog,
    load_tier_catalog,
)
from doc_lineage.compare.silence import apply_silence_invariant
from doc_lineage.identity import sha256_bytes
from doc_lineage.ingest import (
    MANIFEST_FILENAME,
    ORIGINAL_FILENAME,
    SEGMENTS_FILENAME,
    SEGMENTS_SCHEMA_VERSION,
    Segment,
    reject_duplicate_json_keys,
    validate_ingest_coverage,
    validate_ingest_segment_evidence,
)
from doc_lineage.persistence import publish_exclusive
from doc_lineage.schema.validation import validate_contract_record

LINEAGE_EDGES_SCHEMA_VERSION = "lineage-edges/v1"
DEFAULT_HEADER_CONFIDENCE_THRESHOLD = 0.8
SECTION_HEADER_RE = re.compile(r"^(\d+)\.\s+((?:[A-Z]{2,}(?:\s+[A-Z]{2,})*))(?:\s+(.*))?$")
# Bounded inline grammar (section-id/v2): `<int>. <ALL CAPS TITLE>` where every
# title word has 2+ uppercase letters, starting at a line start or right after a
# sentence end (`.`, `!`, `?` plus whitespace). Decimals (`1.75`), lowercase
# titles and mid-clause enumerations (`include 1. FEES`) do not match.
INLINE_SECTION_HEADER_RE = re.compile(
    r"(?:^[ \t]*|(?<=[.!?])\s+)(?P<id>\d+)\.[ \t]+"
    r"(?P<title>[A-Z]{2,}(?:[ \t]+[A-Z]{2,})*)(?![A-Za-z0-9])",
    re.MULTILINE,
)
SECTION_ENGINE = "section-id/v3"
RETIRED_SECTION_ENGINES = frozenset({"section-id/v1", "section-id/v2"})
PairingMethod = Literal["section_id", "manual_review"]
MANUAL_REVIEW_CONFIDENCE = 0.0


@dataclass(frozen=True)
class Section:
    section_id: str
    title: str
    header_confidence: float
    segment_ids: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class DocumentSections:
    source_sha256: str
    sections: tuple[Section, ...]
    # Whitespace-trimmed length of segment text before the first recognized heading.
    unassigned_char_count: int = 0
    unassigned_segment_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class SectionPair:
    section_id: str
    left: Section | None
    right: Section | None
    pairing_method: PairingMethod
    confidence: float
    manual_review_reason: str | None = None


def _finite_confidence(value: float) -> float:
    """Map non-finite header confidence to a safe manual-review floor."""
    if not math.isfinite(value):
        return MANUAL_REVIEW_CONFIDENCE
    return value


def _parse_section_header(text: str) -> tuple[str, str, float] | None:
    match = SECTION_HEADER_RE.match(text.strip())
    if not match:
        return None
    section_id, title = match.group(1), match.group(2).strip()
    if not title:
        return None
    return section_id, title, 1.0


def _split_inline_headers(text: str) -> tuple[str, list[tuple[str, str, str]]]:
    """Split one segment into (leading text, [(section_id, title, section text)])."""
    matches = list(INLINE_SECTION_HEADER_RE.finditer(text))
    if not matches:
        return text.strip(), []
    leading = text[: matches[0].start()].strip()
    pieces: list[tuple[str, str, str]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.start("id") : end].strip()
        pieces.append((match.group("id"), match.group("title"), body))
    return leading, pieces


def build_section_tree(
    segments: Sequence[Segment],
    *,
    source_sha256: str,
) -> DocumentSections:
    """Group flat ingest segments into numbered sections by header IDs.

    Headings inside a segment split it; each resulting section keeps the source
    segment ID. Text before the first heading is counted as unassigned.
    """
    sections: list[Section] = []
    current_id: str | None = None
    current_title = ""
    current_confidence = 0.0
    current_segment_ids: list[str] = []
    current_text_parts: list[str] = []
    unassigned_chars = 0
    unassigned_segment_ids: list[str] = []

    def flush() -> None:
        nonlocal current_id, current_title, current_confidence
        nonlocal current_segment_ids, current_text_parts
        if current_id is not None and current_segment_ids:
            sections.append(
                Section(
                    section_id=current_id,
                    title=current_title,
                    header_confidence=current_confidence,
                    segment_ids=tuple(current_segment_ids),
                    text="\n".join(current_text_parts),
                )
            )
        current_id = None
        current_title = ""
        current_confidence = 0.0
        current_segment_ids = []
        current_text_parts = []

    for segment in segments:
        leading, pieces = _split_inline_headers(segment.text)
        if leading:
            if current_id is None:
                unassigned_chars += len(leading)
                unassigned_segment_ids.append(segment.segment_id)
            else:
                current_segment_ids.append(segment.segment_id)
                current_text_parts.append(leading)
        for section_id, title, body in pieces:
            flush()
            current_id, current_title, current_confidence = section_id, title, 1.0
            current_segment_ids = [segment.segment_id]
            current_text_parts = [body]

    flush()
    return DocumentSections(
        source_sha256=source_sha256,
        sections=tuple(sections),
        unassigned_char_count=unassigned_chars,
        unassigned_segment_ids=tuple(unassigned_segment_ids),
    )


def _sections_by_id(sections: Sequence[Section]) -> dict[str, list[Section]]:
    grouped: dict[str, list[Section]] = {}
    for section in sections:
        grouped.setdefault(section.section_id, []).append(section)
    return grouped


def _normalize_section_title(title: str) -> str:
    return " ".join(title.split()).casefold()


def align_sections(
    doc_a: DocumentSections,
    doc_b: DocumentSections,
    *,
    threshold: float = DEFAULT_HEADER_CONFIDENCE_THRESHOLD,
) -> list[SectionPair]:
    """Pair sections by stable section IDs before any semantic fallback."""
    effective_threshold = threshold if math.isfinite(threshold) else float("inf")
    left_groups = _sections_by_id(doc_a.sections)
    right_groups = _sections_by_id(doc_b.sections)
    ordered_ids = sorted(
        set(left_groups) | set(right_groups),
        key=lambda value: int(value),
    )
    pairs: list[SectionPair] = []

    for section_id in ordered_ids:
        left_list = left_groups.get(section_id, [])
        right_list = right_groups.get(section_id, [])
        duplicate_ambiguity = len(left_list) > 1 or len(right_list) > 1
        pair_count = max(len(left_list), len(right_list), 1)

        for index in range(pair_count):
            left = left_list[index] if index < len(left_list) else None
            right = right_list[index] if index < len(right_list) else None
            left_conf = left.header_confidence if left is not None else 1.0
            right_conf = right.header_confidence if right is not None else 1.0
            confidence = min(_finite_confidence(left_conf), _finite_confidence(right_conf))
            title_mismatch = (
                left is not None
                and right is not None
                and _normalize_section_title(left.title) != _normalize_section_title(right.title)
            )
            if (
                left is None
                or right is None
                or duplicate_ambiguity
                # Sanitizing for serialization must not make invalid confidence
                # eligible for automatic pairing at a zero threshold.
                or not math.isfinite(left_conf)
                or not math.isfinite(right_conf)
                or confidence < effective_threshold
                or title_mismatch
            ):
                pairing_method: PairingMethod = "manual_review"
                manual_review_reason = "section_title_mismatch" if title_mismatch else None
            else:
                pairing_method = "section_id"
                manual_review_reason = None
            pairs.append(
                SectionPair(
                    section_id=section_id,
                    left=left,
                    right=right,
                    pairing_method=pairing_method,
                    confidence=confidence,
                    manual_review_reason=manual_review_reason,
                )
            )
    return pairs


def lineage_edge_for(pair: SectionPair) -> dict[str, Any]:
    """Serialize one pairing decision as a lineage-edges/v1 record."""
    confidence = _finite_confidence(pair.confidence)
    edge: dict[str, Any] = {
        "schema_version": LINEAGE_EDGES_SCHEMA_VERSION,
        "section_id": pair.section_id,
        "left_section_id": pair.left.section_id if pair.left is not None else None,
        "right_section_id": pair.right.section_id if pair.right is not None else None,
        "pairing_method": pair.pairing_method,
        "confidence": confidence,
        "left_title": pair.left.title if pair.left is not None else None,
        "right_title": pair.right.title if pair.right is not None else None,
    }
    if pair.manual_review_reason is not None:
        edge["manual_review_reason"] = pair.manual_review_reason
    return edge


def emit_lineage_edges_ndjson(pairs: Iterable[SectionPair]) -> str:
    """Render aligned pairs as newline-delimited lineage edge records."""
    return "\n".join(json.dumps(lineage_edge_for(pair), sort_keys=True) for pair in pairs)


# Repo-owned envelope: same opaque ID syntax as the independently developed
# DOCX scope (#110 / PR #127), with a separate schema and explicit fidelity mode.
SECTION_COMPARISON_SCHEMA = "section-pairing-comparison/v2"
RETIRED_SECTION_COMPARISON_SCHEMAS = frozenset({"section-pairing-comparison/v1"})
SECTION_COMPARISON_ID_RE = re.compile(r"cmp_[0-9a-f]{32}")
SECTION_PAIRING_MODE = "extracted-pdf-sections"


def _canonical_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
    ).encode()


def _json_object(
    raw: bytes, description: str, *, reject_duplicate_keys: bool = False
) -> dict[str, Any]:
    try:
        value = json.loads(
            raw, object_pairs_hook=reject_duplicate_json_keys if reject_duplicate_keys else None
        )
        if not isinstance(value, dict):
            raise ValueError("expected object")
        _canonical_bytes(value)
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"invalid {description}") from exc
    return value


def _run_file(run: Path, relative: str) -> bytes:
    path = PurePosixPath(relative)
    if (
        not relative
        or path.is_absolute()
        or "\\" in relative
        or ":" in relative
        or any(part in {"", ".", ".."} for part in relative.split("/"))
        or any((run / Path(*path.parts[:i])).is_symlink() for i in range(1, len(path.parts) + 1))
    ):
        raise ValueError("unsafe ingest artifact path")
    try:
        return (run / relative).read_bytes()
    except OSError as exc:
        raise ValueError(f"missing or unreadable ingest artifact: {relative}") from exc


def load_section_ingest(
    run_dir: Path,
) -> tuple[dict[str, str], DocumentSections, dict[str, Segment], dict[str, Any]]:
    """Validate a persisted PDF ingest, including every manifested artifact.

    No parsing, OCR, network or native helper runs here. Legacy runs without a
    retained original must be ingested again into a new directory.
    """
    run = run_dir.expanduser().resolve()
    manifest_bytes = _run_file(run, MANIFEST_FILENAME)
    manifest = _json_object(manifest_bytes, "ingest manifest")
    try:
        validate_contract_record("artifact-manifest-v1", manifest)
    except (ValueError, ValidationError) as exc:
        raise ValueError("invalid ingest manifest") from exc
    if manifest.get("tool") != "doc-lineage-ingest":
        raise ValueError("not a doc-lineage ingest manifest")
    source = manifest.get("source")
    if not isinstance(source, dict) or not isinstance(source.get("sha256"), str):
        raise ValueError("missing original source binding")
    digest = source["sha256"]
    if re.fullmatch(r"[0-9a-f]{64}", digest) is None:
        raise ValueError("invalid original source digest")
    artifacts: dict[str, bytes] = {}
    ids: set[str] = set()
    for artifact in manifest["artifacts"]:
        relative = artifact["path"]
        if relative in artifacts or artifact["artifact_id"] in ids:
            raise ValueError("duplicate ingest artifact binding")
        raw = _run_file(run, relative)
        if sha256_bytes(raw) != artifact["sha256"] or len(raw) != artifact.get("bytes"):
            raise ValueError(f"ingest artifact hash/size mismatch: {relative}")
        artifacts[relative] = raw
        ids.add(artifact["artifact_id"])
    original_name = ORIGINAL_FILENAME.format(sha256=digest)
    if original_name not in artifacts:
        raise ValueError("missing retained original source; re-ingest into a new run directory")
    original = artifacts[original_name]
    if sha256_bytes(original) != digest or len(original) != source.get("bytes"):
        raise ValueError("original source binding mismatch")
    if not original.startswith(b"%PDF-"):
        raise ValueError("section pairing requires PDF ingests; native DOCX is a separate mode")
    if SEGMENTS_FILENAME not in artifacts:
        raise ValueError("missing segments artifact binding")
    segment_bytes = artifacts[SEGMENTS_FILENAME]
    payload = _json_object(segment_bytes, "segments payload", reject_duplicate_keys=True)
    if (
        payload.get("schema_version") != SEGMENTS_SCHEMA_VERSION
        or payload.get("source_sha256") != digest
    ):
        raise ValueError("segments source/schema binding mismatch")
    rows = payload.get("segments")
    if not isinstance(rows, list) or not rows:
        raise ValueError("invalid empty segments payload")
    segments: list[Segment] = []
    segment_index: dict[str, Segment] = {}
    last_page = 1
    for order, row in enumerate(rows, start=1):
        try:
            segment = Segment(**row)
        except (TypeError, ValueError) as exc:
            raise ValueError("invalid segment record") from exc
        if (
            type(segment.page) is not int
            or segment.page < last_page
            or type(segment.order) is not int
            or segment.order != order
            or segment.segment_id != f"{digest[:16]}-p{segment.page:04d}-s{order:04d}"
            or not isinstance(segment.text, str)
            or not segment.text.strip()
            or segment.char_count != len(segment.text)
            or segment.word_count != len(segment.text.split())
            or segment.method not in {"text", "parser", "ocr", None}
        ):
            raise ValueError("invalid segment content/order binding")
        last_page = segment.page
        segments.append(segment)
        segment_index[segment.segment_id] = segment
    validate_ingest_coverage(payload, segments)
    validate_ingest_segment_evidence(
        digest,
        payload,
        segments,
        artifacts,
        retained_original=original_name,
    )
    binding = {
        "source_sha256": digest,
        "segments_sha256": sha256_bytes(segment_bytes),
        "manifest_sha256": sha256_bytes(manifest_bytes),
    }
    coverage = {
        "status": str(payload["coverage"]["status"]),
        "unreadable_pages": sorted(payload["unreadable_pages"]),
    }
    return binding, build_section_tree(segments, source_sha256=digest), segment_index, coverage


def unassigned_diagnostics(doc: DocumentSections) -> dict[str, Any]:
    """Serialize text that no recognized heading claimed (e.g. a preamble)."""
    return {
        "unassigned_char_count": doc.unassigned_char_count,
        "unassigned_segment_ids": list(doc.unassigned_segment_ids),
    }


def _section_comparison(
    original_run: Path, modified_run: Path, threshold: float
) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    if isinstance(threshold, bool) or not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("threshold must be finite and between 0 and 1")
    original, left, _, original_coverage = load_section_ingest(original_run)
    modified, right, _, modified_coverage = load_section_ingest(modified_run)
    identity = {
        "schema_version": "comparison-identity/v1",
        "mode": SECTION_PAIRING_MODE,
        "original": original,
        "modified": modified,
        "options": {"header_confidence_threshold": float(threshold), "engine": SECTION_ENGINE},
    }
    decisions = [
        lineage_edge_for(pair) for pair in align_sections(left, right, threshold=threshold)
    ]
    unassigned = {
        "original": unassigned_diagnostics(left),
        "modified": unassigned_diagnostics(right),
    }
    coverage = {
        "original": original_coverage,
        "modified": modified_coverage,
    }
    return identity, decisions, unassigned, coverage


def create_section_comparison(
    original_run: Path,
    modified_run: Path,
    *,
    store: Path,
    threshold: float = DEFAULT_HEADER_CONFIDENCE_THRESHOLD,
) -> str:
    """Publish an immutable section-pair artifact after validating both inputs."""
    identity, decisions, unassigned, coverage = _section_comparison(
        original_run, modified_run, threshold
    )
    directory = store.expanduser().resolve()
    record = {
        "schema_version": SECTION_COMPARISON_SCHEMA,
        "comparison_id": f"cmp_{uuid4().hex}",
        "identity": identity,
        "identity_sha256": sha256_bytes(_canonical_bytes(identity)),
        # Relative locators allow moving the complete local bundle together.
        "runs": {
            "original": os.path.relpath(original_run.expanduser().resolve(), directory),
            "modified": os.path.relpath(modified_run.expanduser().resolve(), directory),
        },
        "decisions": decisions,
        "unassigned": unassigned,
        "coverage": coverage,
    }
    record["record_sha256"] = sha256_bytes(_canonical_bytes(record))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    publish_exclusive(
        directory / f"{record['comparison_id']}.json",
        _canonical_bytes(record),
        prefix=".section-",
    )
    return str(record["comparison_id"])


def load_section_comparison(
    comparison_id: str,
    *,
    store: Path,
    original_run: Path | None = None,
    modified_run: Path | None = None,
    threshold: float | None = None,
) -> dict[str, Any]:
    """Lookup and replay from persisted bytes; return nothing until validated.

    Optional input arguments assert the caller's intended source order/options.
    Hashes detect corruption, not a malicious actor rewriting all local records.
    """
    if SECTION_COMPARISON_ID_RE.fullmatch(comparison_id) is None:
        raise ValueError("not a comparison ID; expected cmp_<32 lowercase hex>, never a path")
    directory = store.expanduser().resolve()
    target = directory / f"{comparison_id}.json"
    if target.is_symlink():
        raise ValueError("comparison artifact must not be a symlink")
    try:
        raw = target.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"unknown comparison ID: {comparison_id}") from exc
    record = _json_object(raw, "comparison artifact")
    checksum = record.pop("record_sha256", None)
    if checksum != sha256_bytes(_canonical_bytes(record)):
        raise ValueError("comparison artifact tamper: record hash mismatch")
    record["record_sha256"] = checksum
    try:
        schema_version = record["schema_version"]
        if schema_version in RETIRED_SECTION_COMPARISON_SCHEMAS:
            raise ValueError(
                f"comparison schema {schema_version} is retired and is not replayed by "
                f"{SECTION_COMPARISON_SCHEMA}; run pair-sections again to create a new comparison"
            )
        if schema_version != SECTION_COMPARISON_SCHEMA or record["comparison_id"] != comparison_id:
            raise ValueError("comparison schema/mode/ID mismatch")
        identity = record["identity"]
        if not isinstance(identity, dict) or identity.get("mode") != SECTION_PAIRING_MODE:
            raise ValueError("comparison schema/mode/ID mismatch")
        engine = identity["options"]["engine"]
        if engine in RETIRED_SECTION_ENGINES:
            raise ValueError(
                f"comparison engine {engine} is retired and is not replayed by "
                f"{SECTION_ENGINE}; run pair-sections again to create a new comparison"
            )
        if engine != SECTION_ENGINE:
            raise ValueError(f"unsupported comparison engine: {engine!r}")
        recorded_threshold = identity["options"]["header_confidence_threshold"]
        if threshold is not None and threshold != recorded_threshold:
            raise ValueError("pairing options mismatch")
        if (original_run is None) != (modified_run is None):
            raise ValueError("provide both ordered ingest runs or neither")
        runs = record["runs"]
        if any(
            not isinstance(runs[role], str) or not runs[role] for role in ("original", "modified")
        ):
            raise ValueError("invalid ingest run locators")
        left = original_run if original_run is not None else directory / runs["original"]
        right = modified_run if modified_run is not None else directory / runs["modified"]
        current_identity, decisions, unassigned, coverage = _section_comparison(
            left, right, recorded_threshold
        )
        if (
            current_identity["original"] == identity["modified"]
            and current_identity["modified"] == identity["original"]
            and identity["original"] != identity["modified"]
        ):
            raise ValueError("source order mismatch")
        if (
            current_identity != identity
            or sha256_bytes(_canonical_bytes(identity)) != record["identity_sha256"]
        ):
            raise ValueError("comparison input tamper: source/segments/manifest/options mismatch")
        if decisions != record["decisions"]:
            raise ValueError("comparison decisions tamper or unsupported engine version")
        if unassigned != record["unassigned"]:
            raise ValueError("comparison unassigned-text diagnostics tamper")
        if _canonical_bytes(coverage) != _canonical_bytes(record["coverage"]):
            raise ValueError("comparison coverage tamper")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("invalid comparison artifact structure") from exc
    return record


SECTION_CLASSIFIED_SCHEMA = "section-classified-comparison/v2"
RETIRED_SECTION_CLASSIFIED_SCHEMAS = frozenset({"section-classified-comparison/v1"})
SECTION_CLASSIFIED_MODE = "classified-extracted-pdf-sections"
CLASSIFICATION_ENGINE = "segment-classify/v2"
RETIRED_CLASSIFICATION_ENGINES = frozenset({"segment-classify/v1"})
CLASSIFIED_ROW_SCHEMA = "section-classification/v1"
UNRESOLVED_ROW_SCHEMA = "section-classification-unresolved/v1"
_COMPARE_DATA = files("doc_lineage.compare").joinpath("data")


def _catalog_bindings() -> dict[str, str]:
    classes_bytes = _COMPARE_DATA.joinpath("segment_classes.json").read_bytes()
    tiers_bytes = _COMPARE_DATA.joinpath("segment_tiers.json").read_bytes()
    return {
        "segment_classes_sha256": sha256_bytes(classes_bytes),
        "segment_tiers_sha256": sha256_bytes(tiers_bytes),
    }


def _evidence_pages(segment_ids: Sequence[str], segments: Mapping[str, Segment]) -> list[int]:
    return sorted({segments[segment_id].page - 1 for segment_id in segment_ids})


def _duplicate_section_id(section_id: str, left: DocumentSections, right: DocumentSections) -> bool:
    left_count = sum(1 for section in left.sections if section.section_id == section_id)
    right_count = sum(1 for section in right.sections if section.section_id == section_id)
    return left_count > 1 or right_count > 1


def _provenance_for_pair(
    pair: SectionPair,
    left_segments: Mapping[str, Segment],
    right_segments: Mapping[str, Segment],
) -> dict[str, Any]:
    left_ids = list(pair.left.segment_ids) if pair.left is not None else []
    right_ids = list(pair.right.segment_ids) if pair.right is not None else []
    return {
        "section_id": pair.section_id,
        "pairing_method": pair.pairing_method,
        "confidence": _finite_confidence(pair.confidence),
        "left_segment_ids": left_ids,
        "right_segment_ids": right_ids,
        "left_evidence_pages": _evidence_pages(left_ids, left_segments),
        "right_evidence_pages": _evidence_pages(right_ids, right_segments),
    }


def _classify_pair(
    pair: SectionPair,
    *,
    tiers: Any,
    classes: Any,
) -> ClassifiedSegment:
    segment_pair = SegmentPair(
        section_id=pair.section_id,
        prior_text=pair.left.text if pair.left is not None else None,
        current_text=pair.right.text if pair.right is not None else None,
        explicit_removal=False,
    )
    classified = classify_segment(segment_pair, tiers=tiers, classes=classes)
    prior_mentions = 1 if pair.left is not None else 0
    current_mentions = 1 if pair.right is not None else 0
    return apply_silence_invariant(
        classified,
        prior_mentions=prior_mentions,
        current_mentions=current_mentions,
        explicit_removal=False,
    )


def classified_row_for(
    pair: SectionPair, classified: ClassifiedSegment, provenance: dict[str, Any]
) -> dict[str, Any]:
    """Serialize one successful section classification row."""
    return {
        "schema_version": CLASSIFIED_ROW_SCHEMA,
        "section_id": pair.section_id,
        "pairing_method": pair.pairing_method,
        "confidence": provenance["confidence"],
        "change_type": classified.change_type,
        "tier": classified.tier,
        "tier_label": classified.tier_label,
        "class_label": classified.class_label,
        "similarity": classified.similarity,
        "left_segment_ids": provenance["left_segment_ids"],
        "right_segment_ids": provenance["right_segment_ids"],
        "left_evidence_pages": provenance["left_evidence_pages"],
        "right_evidence_pages": provenance["right_evidence_pages"],
    }


def unresolved_row_for(
    pair: SectionPair, provenance: dict[str, Any], *, reason: str
) -> dict[str, Any]:
    """Serialize one pairing row that does not receive automatic classification."""
    row: dict[str, Any] = {
        "schema_version": UNRESOLVED_ROW_SCHEMA,
        **provenance,
        "reason": reason,
    }
    if pair.manual_review_reason == "section_title_mismatch":
        row["section_title_mismatch"] = True
    return row


def _section_pages(section: Section, segments: Mapping[str, Segment]) -> tuple[int, int]:
    """Return inclusive one-based (first_page, last_page) span for a section."""
    pages = [segments[segment_id].page for segment_id in section.segment_ids]
    return min(pages), max(pages)


def _unread_page_affects_two_sided_pair(
    pair: SectionPair,
    left_segments: Mapping[str, Segment],
    right_segments: Mapping[str, Segment],
    left_unread: set[int],
    right_unread: set[int],
) -> bool:
    """Return True when differing unread pages fall inside or directly after a section."""
    if pair.left is None or pair.right is None:
        return False
    differing_unread = left_unread ^ right_unread
    if not differing_unread:
        return False
    left_start, left_end = _section_pages(pair.left, left_segments)
    right_start, right_end = _section_pages(pair.right, right_segments)
    return any(
        left_start <= page <= left_end + 1 or right_start <= page <= right_end + 1
        for page in differing_unread
    )


def _section_classified(
    original_run: Path, modified_run: Path, threshold: float
) -> tuple[
    dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], dict[str, Any], dict[str, Any]
]:
    if isinstance(threshold, bool) or not math.isfinite(threshold) or not 0 <= threshold <= 1:
        raise ValueError("threshold must be finite and between 0 and 1")
    original, left, left_segments, original_coverage = load_section_ingest(original_run)
    modified, right, right_segments, modified_coverage = load_section_ingest(modified_run)
    left_unread = set(original_coverage["unreadable_pages"])
    right_unread = set(modified_coverage["unreadable_pages"])
    identity = {
        "schema_version": "comparison-identity/v1",
        "mode": SECTION_CLASSIFIED_MODE,
        "original": original,
        "modified": modified,
        "catalogs": _catalog_bindings(),
        "options": {
            "header_confidence_threshold": float(threshold),
            "pairing_engine": SECTION_ENGINE,
            "classification_engine": CLASSIFICATION_ENGINE,
        },
    }
    tiers = load_tier_catalog()
    classes = load_class_catalog(tiers=tiers)
    pairs = align_sections(left, right, threshold=threshold)
    duplicate_ids = {
        section_id
        for section_id in {section.section_id for section in left.sections}
        | {section.section_id for section in right.sections}
        if _duplicate_section_id(section_id, left, right)
    }
    classifications: list[dict[str, Any]] = []
    unresolved: list[dict[str, Any]] = []
    for pair in pairs:
        provenance = _provenance_for_pair(pair, left_segments, right_segments)
        if pair.section_id in duplicate_ids:
            unresolved.append(unresolved_row_for(pair, provenance, reason="duplicate_section_id"))
            continue
        if pair.manual_review_reason == "section_title_mismatch":
            unresolved.append(unresolved_row_for(pair, provenance, reason="section_title_mismatch"))
            continue
        if (
            pair.pairing_method == "manual_review"
            and pair.left is not None
            and pair.right is not None
        ):
            unresolved.append(unresolved_row_for(pair, provenance, reason="low_header_confidence"))
            continue
        if pair.pairing_method == "manual_review" and ((pair.left is None) ^ (pair.right is None)):
            if (pair.left is None and left_unread) or (pair.right is None and right_unread):
                unresolved.append(
                    unresolved_row_for(pair, provenance, reason="incomplete_ingest_coverage")
                )
                continue
            classified = _classify_pair(pair, tiers=tiers, classes=classes)
            classifications.append(classified_row_for(pair, classified, provenance))
            continue
        if pair.pairing_method == "manual_review":
            unresolved.append(unresolved_row_for(pair, provenance, reason="unmatched_section"))
            continue
        classified = _classify_pair(pair, tiers=tiers, classes=classes)
        if classified.change_type != "VERBATIM" and _unread_page_affects_two_sided_pair(
            pair, left_segments, right_segments, left_unread, right_unread
        ):
            unresolved.append(
                unresolved_row_for(pair, provenance, reason="incomplete_ingest_coverage")
            )
            continue
        classifications.append(classified_row_for(pair, classified, provenance))
    unassigned = {
        "original": unassigned_diagnostics(left),
        "modified": unassigned_diagnostics(right),
    }
    coverage = {
        "original": original_coverage,
        "modified": modified_coverage,
    }
    return identity, classifications, unresolved, unassigned, coverage


def create_classified_section_comparison(
    original_run: Path,
    modified_run: Path,
    *,
    store: Path,
    threshold: float = DEFAULT_HEADER_CONFIDENCE_THRESHOLD,
) -> str:
    """Publish a content-bound classified section comparison."""
    identity, classifications, unresolved, unassigned, coverage = _section_classified(
        original_run, modified_run, threshold
    )
    directory = store.expanduser().resolve()
    record = {
        "schema_version": SECTION_CLASSIFIED_SCHEMA,
        "comparison_id": f"cmp_{uuid4().hex}",
        "identity": identity,
        "identity_sha256": sha256_bytes(_canonical_bytes(identity)),
        "runs": {
            "original": os.path.relpath(original_run.expanduser().resolve(), directory),
            "modified": os.path.relpath(modified_run.expanduser().resolve(), directory),
        },
        "classifications": classifications,
        "unresolved": unresolved,
        "unassigned": unassigned,
        "coverage": coverage,
    }
    record["record_sha256"] = sha256_bytes(_canonical_bytes(record))
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    publish_exclusive(
        directory / f"{record['comparison_id']}.json",
        _canonical_bytes(record),
        prefix=".section-",
    )
    return str(record["comparison_id"])


def load_classified_section_comparison(
    comparison_id: str,
    *,
    store: Path,
    original_run: Path | None = None,
    modified_run: Path | None = None,
    threshold: float | None = None,
) -> dict[str, Any]:
    """Lookup and replay a classified section comparison from persisted bytes."""
    if SECTION_COMPARISON_ID_RE.fullmatch(comparison_id) is None:
        raise ValueError("not a comparison ID; expected cmp_<32 lowercase hex>, never a path")
    directory = store.expanduser().resolve()
    target = directory / f"{comparison_id}.json"
    if target.is_symlink():
        raise ValueError("comparison artifact must not be a symlink")
    try:
        raw = target.read_bytes()
    except FileNotFoundError as exc:
        raise ValueError(f"unknown comparison ID: {comparison_id}") from exc
    record = _json_object(raw, "comparison artifact")
    checksum = record.pop("record_sha256", None)
    if checksum != sha256_bytes(_canonical_bytes(record)):
        raise ValueError("comparison artifact tamper: record hash mismatch")
    record["record_sha256"] = checksum
    try:
        schema_version = record["schema_version"]
        if schema_version in RETIRED_SECTION_CLASSIFIED_SCHEMAS:
            raise ValueError(
                f"comparison schema {schema_version} is retired and is not replayed by "
                f"{SECTION_CLASSIFIED_SCHEMA}; run classify-sections again to create a new comparison"
            )
        if schema_version != SECTION_CLASSIFIED_SCHEMA or record["comparison_id"] != comparison_id:
            raise ValueError("comparison schema/mode/ID mismatch")
        identity = record["identity"]
        if not isinstance(identity, dict) or identity.get("mode") != SECTION_CLASSIFIED_MODE:
            raise ValueError("comparison schema/mode/ID mismatch")
        pairing_engine = identity["options"]["pairing_engine"]
        if pairing_engine in RETIRED_SECTION_ENGINES:
            raise ValueError(
                f"comparison engine {pairing_engine} is retired and is not replayed by "
                f"{SECTION_ENGINE}; run classify-sections again to create a new comparison"
            )
        if pairing_engine != SECTION_ENGINE:
            raise ValueError(f"unsupported pairing engine: {pairing_engine!r}")
        classification_engine = identity["options"]["classification_engine"]
        if classification_engine in RETIRED_CLASSIFICATION_ENGINES:
            raise ValueError(
                f"classification engine {classification_engine} is retired and is not replayed by "
                f"{CLASSIFICATION_ENGINE}; run classify-sections again to create a new comparison"
            )
        if classification_engine != CLASSIFICATION_ENGINE:
            raise ValueError(f"unsupported classification engine: {classification_engine!r}")
        if identity["catalogs"] != _catalog_bindings():
            raise ValueError("comparison catalog tamper: catalog inputs mismatch")
        recorded_threshold = identity["options"]["header_confidence_threshold"]
        if threshold is not None and threshold != recorded_threshold:
            raise ValueError("pairing options mismatch")
        if (original_run is None) != (modified_run is None):
            raise ValueError("provide both ordered ingest runs or neither")
        runs = record["runs"]
        if any(
            not isinstance(runs[role], str) or not runs[role] for role in ("original", "modified")
        ):
            raise ValueError("invalid ingest run locators")
        left = original_run if original_run is not None else directory / runs["original"]
        right = modified_run if modified_run is not None else directory / runs["modified"]
        current_identity, classifications, unresolved, unassigned, coverage = _section_classified(
            left, right, recorded_threshold
        )
        if (
            current_identity["original"] == identity["modified"]
            and current_identity["modified"] == identity["original"]
            and identity["original"] != identity["modified"]
        ):
            raise ValueError("source order mismatch")
        if (
            current_identity != identity
            or sha256_bytes(_canonical_bytes(identity)) != record["identity_sha256"]
        ):
            raise ValueError("comparison input tamper: source/segments/manifest/options mismatch")
        if _canonical_bytes(classifications) != _canonical_bytes(record["classifications"]):
            raise ValueError("comparison classification tamper or unsupported engine version")
        if _canonical_bytes(unresolved) != _canonical_bytes(record["unresolved"]):
            raise ValueError("comparison unresolved pairing tamper")
        if _canonical_bytes(unassigned) != _canonical_bytes(record["unassigned"]):
            raise ValueError("comparison unassigned-text diagnostics tamper")
        if _canonical_bytes(coverage) != _canonical_bytes(record["coverage"]):
            raise ValueError("comparison coverage tamper")
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError("invalid comparison artifact structure") from exc
    return record


COMPARISON_SCHEMA_VERSION = "docx-comparison/v1"
COMPARISON_ID_RE = re.compile(r"cmp_[0-9a-f]{32}")


@dataclass(frozen=True)
class ComparisonRecord:
    comparison_id: str
    original_path: Path
    modified_path: Path
    original_sha256: str
    modified_sha256: str


def comparison_store_path(store: Path | None = None) -> Path:
    """Local records are independent of the invoking process's working directory."""
    return store if store is not None else Path.home() / ".doc-lineage" / "comparisons"


def _validate_docx(content: bytes, path: Path) -> None:
    try:
        with ZipFile(BytesIO(content)) as package:
            if not {"[Content_Types].xml", "word/document.xml"} <= set(package.namelist()):
                raise ValueError(f"Not a DOCX package: {path}")
            if package.testzip() is not None:
                raise ValueError(f"Corrupt DOCX package: {path}")
    except BadZipFile as exc:
        raise ValueError(f"Not a DOCX package: {path}") from exc
    except (zlib.error, EOFError, NotImplementedError, RuntimeError) as exc:
        raise ValueError(f"Corrupt DOCX package: {path}") from exc


def write_comparison_record(original: Path, modified: Path, *, store: Path | None = None) -> str:
    """Bind ordered DOCX inputs to their exact bytes without modifying sources."""
    record = {"schema_version": COMPARISON_SCHEMA_VERSION, "comparison_id": f"cmp_{uuid4().hex}"}
    for role, source in (("original", original), ("modified", modified)):
        path = source.resolve(strict=True)
        content = path.read_bytes()
        _validate_docx(content, path)
        record[f"{role}_path"] = str(path)
        record[f"{role}_sha256"] = hashlib.sha256(content).hexdigest()
    directory = comparison_store_path(store)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Exclusive creation never replaces an earlier record, even on an ID collision.
    target = directory / f"{record['comparison_id']}.json"
    descriptor = os.open(
        target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        output.write(json.dumps(record, indent=2, sort_keys=True) + "\n")
    return record["comparison_id"]


def load_comparison_record(comparison_id: str, *, store: Path | None = None) -> ComparisonRecord:
    """Resolve an opaque ID only; a path is never interpreted as a record location."""
    if COMPARISON_ID_RE.fullmatch(comparison_id) is None:
        raise ValueError(f"Not a comparison ID: {comparison_id!r}; expected cmp_<32 lowercase hex>")
    path = comparison_store_path(store) / f"{comparison_id}.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ValueError(f"Unknown comparison ID: {comparison_id}") from exc
    except (ValueError, UnicodeError) as exc:
        raise ValueError(f"Invalid comparison record: {comparison_id}") from exc
    if (
        not isinstance(record, dict)
        or record.get("schema_version") != COMPARISON_SCHEMA_VERSION
        or record.get("comparison_id") != comparison_id
        or any(
            not isinstance(record.get(f"{role}_path"), str)
            or not Path(record[f"{role}_path"]).is_absolute()
            or not isinstance(record.get(f"{role}_sha256"), str)
            or re.fullmatch(r"[0-9a-f]{64}", record[f"{role}_sha256"]) is None
            for role in ("original", "modified")
        )
    ):
        raise ValueError(f"Invalid comparison record: {comparison_id}")
    return ComparisonRecord(
        comparison_id=comparison_id,
        original_path=Path(record["original_path"]),
        modified_path=Path(record["modified_path"]),
        original_sha256=record["original_sha256"],
        modified_sha256=record["modified_sha256"],
    )
