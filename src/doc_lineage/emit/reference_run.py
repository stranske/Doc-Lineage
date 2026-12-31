"""Emit a fleet-layout reference run with typed management-fee facts."""

from __future__ import annotations

import importlib.metadata
import json
import os
import platform
import re
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

from doc_lineage.emit.evidence import emit_evidence_object
from doc_lineage.extract.variables import dump_json, load_ingest, validate
from doc_lineage.identity import sha256_bytes
from doc_lineage.ingest import (
    _FEE,
    _FEE_STAFF,
    Segment,
    _extract_verified,
    ingest_document,
)

FACT_SET_SCHEMA_VERSION = "fact-set/v1"
PRODUCER_REPO = "stranske/Doc-Lineage"
DICTIONARY_VERSION = "1"
REFERENCE_RUN_TOOL = "doc-lineage-reference-run"
REFERENCE_RUN_ISSUE = "stranske/Doc-Lineage#231"
RUN_ENVELOPE_ARTIFACT_ID = "run"
LOCAL_MANAGEMENT_FEE_KEY = "legal.fees.management_rate"
FLEET_MANAGEMENT_FEE_KEY = "fees.management_fee_rate"
CANONICAL_FEE_UNIT = "ratio_per_year"
REPORTED_FEE_UNIT = "percent_per_year"
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_HUNDRED = Decimal("100")


def _validate_as_of(as_of: str) -> str:
    if not isinstance(as_of, str) or not _ISO_DATE_RE.fullmatch(as_of):
        raise ValueError(f"as_of must be an ISO calendar date (YYYY-MM-DD), got {as_of!r}")
    try:
        parsed = date.fromisoformat(as_of)
    except ValueError as exc:
        raise ValueError(
            f"as_of must be a valid calendar date (YYYY-MM-DD), got {as_of!r}"
        ) from exc
    if parsed.isoformat() != as_of:
        raise ValueError(f"as_of must be a canonical ISO date (YYYY-MM-DD), got {as_of!r}")
    return as_of


def _canonical_json_bytes(payload: Any) -> bytes:
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        allow_nan=False,
    ).encode("utf-8")


def _tool_version() -> str:
    try:
        return importlib.metadata.version("doc-lineage")
    except importlib.metadata.PackageNotFoundError:
        return "0.1.0"


def _rate_texts_for_record(record: dict[str, Any]) -> list[str]:
    value_structured = record.get("value_structured")
    if not isinstance(value_structured, dict):
        raise ValueError("management fee record missing value_structured")
    if value_structured.get("unit") != "percent_per_annum":
        raise ValueError(f"unsupported management fee unit: {value_structured.get('unit')!r}")
    schedule = value_structured.get("schedule")
    if not isinstance(schedule, list) or not schedule:
        raise ValueError("management fee record missing non-empty schedule")

    value_text = record.get("value_text")
    if isinstance(value_text, str):
        match = _FEE.fullmatch(value_text)
        if match is not None:
            tokens = [token for token in (match.group(1), match.group(2)) if token is not None]
            if len(tokens) == len(schedule):
                return tokens
        staff = _FEE_STAFF.fullmatch(value_text)
        if staff is not None:
            tokens = [staff.group(1), staff.group(2)]
            if len(tokens) == len(schedule):
                return tokens

    return [str(entry["rate"]) for entry in schedule]


def _variable_id(
    *,
    source_sha256: str,
    entity_ref: str,
    ontology_key: str,
    segment_id: str,
    step: int | None,
) -> str:
    preimage = _canonical_json_bytes(
        {
            "entity_ref": entity_ref,
            "ontology_key": ontology_key,
            "segment_id": segment_id,
            "source_sha256": source_sha256,
            "step": step,
        }
    )
    return f"var:{sha256_bytes(preimage)}"


def _run_id(*, source_sha256: str, entity_ref: str, as_of: str) -> str:
    preimage = _canonical_json_bytes(
        {
            "as_of": as_of,
            "entity_ref": entity_ref,
            "source_sha256": source_sha256,
        }
    )
    return f"sha256:{sha256_bytes(preimage)}"


def _media_type_for(path: str) -> str:
    if path.endswith(".json"):
        return "application/json"
    if path.lower().endswith(".pdf"):
        return "application/pdf"
    return "application/octet-stream"


def _fact_sort_key(fact: dict[str, Any]) -> tuple[str, str, str, int]:
    step = fact.get("step")
    return (
        str(fact["entity_ref"]),
        str(fact["ontology_key"]),
        str(fact["document_id"]),
        step if isinstance(step, int) else -1,
    )


def _summary_pages_with_text(segments: tuple[Segment, ...]) -> int:
    return len({segment.page for segment in segments})


def _summary_text_basis(segments: tuple[Segment, ...]) -> str:
    if all(segment.method == "ocr" for segment in segments):
        return "ocr"
    if all(segment.method != "ocr" for segment in segments):
        return "native"
    return "mixed"


def _validate_destination(out_dir: Path) -> Path:
    """Validate that ``out_dir`` is not a symlink and, if existing, is an empty directory."""
    raw_destination = Path(out_dir).expanduser()
    if raw_destination.is_symlink():
        raise ValueError("reference run output directory must not be a symlink")
    if raw_destination.exists():
        if not raw_destination.is_dir():
            raise ValueError("reference run output path must be a directory")
        entries = list(raw_destination.iterdir())
        for entry in entries:
            if entry.is_symlink():
                raise ValueError(
                    f"reference run output directory must not contain symlinks: {entry.name}"
                )
        if entries:
            raise ValueError("reference run output directory must be empty")
    return raw_destination


def _write_bundle_file(
    destination: Path,
    rel_path: str,
    data: bytes,
    *,
    created_dirs: set[Path],
) -> Path:
    parts = Path(rel_path).parts
    if not parts or any(part in {"", ".", ".."} for part in parts) or Path(rel_path).is_absolute():
        raise ValueError(f"reference run output path must be relative: {rel_path!r}")

    current = destination
    for part in parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError(
                f"reference run output directory component must not be a symlink: {part}"
            )
        if current not in created_dirs:
            current.mkdir(exist_ok=False)
            created_dirs.add(current)

    target = current / parts[-1]
    if target.is_symlink():
        raise ValueError(f"reference run output file must not be a symlink: {rel_path}")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(target, flags, 0o644)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
    return target


def emit_reference_run(
    source: Path,
    out_dir: Path,
    *,
    entity_ref: str,
    as_of: str,
) -> dict[str, Any]:
    """Ingest ``source``, extract management-fee steps, and write a fleet-layout run folder."""
    validated_as_of = _validate_as_of(as_of)
    raw_destination = _validate_destination(out_dir)
    source_path = Path(source).expanduser().resolve()

    with tempfile.TemporaryDirectory(prefix="doc-lineage-ref-") as tmp_dir:
        ingest_dir = Path(tmp_dir) / "ingest"
        ingest_document(
            source_path,
            output_dir=ingest_dir,
            allow_docling=False,
        )
        verified = load_ingest(ingest_dir, source_path)

    extracted = _extract_verified(verified, entity_ref=entity_ref)
    segments_by_id = {segment.segment_id: segment for segment in verified.segments}

    facts: list[dict[str, Any]] = []
    evidence_by_id: dict[str, dict[str, Any]] = {}

    for record in extracted["records"]:
        if record.get("ontology_key") != LOCAL_MANAGEMENT_FEE_KEY:
            continue

        segment_evidence = record["evidence"]
        segment_ref = str(segment_evidence["fact_ref"])
        if not segment_ref.startswith("segment:"):
            raise ValueError(f"unexpected segment evidence fact_ref: {segment_ref!r}")
        segment_id = segment_ref.removeprefix("segment:")
        segment = segments_by_id.get(segment_id)
        if segment is None:
            raise ValueError(f"segment not found in verified ingest: {segment_id!r}")

        schedule = record["value_structured"]["schedule"]
        rate_texts = _rate_texts_for_record(record)
        is_stepped = len(schedule) > 1
        text_basis = "ocr" if segment_evidence["method"] == "ocr" else "native"

        for index, (step_entry, rate_text) in enumerate(zip(schedule, rate_texts, strict=True)):
            rate_decimal = Decimal(rate_text)
            canonical_value = float(rate_decimal / _HUNDRED)
            reported_value = float(rate_decimal)
            step_key: int | None = index if is_stepped else None

            var_id = _variable_id(
                source_sha256=verified.digest,
                entity_ref=entity_ref,
                ontology_key=FLEET_MANAGEMENT_FEE_KEY,
                segment_id=segment_id,
                step=step_key,
            )
            evidence_obj = emit_evidence_object(
                segment,
                source_id=verified.digest,
                method=segment_evidence["method"],
                fact_ref=var_id,
                excerpt=segment_evidence["excerpt"],
            )
            fact: dict[str, Any] = {
                "schema_version": "tracked-variable/v1",
                "variable_id": var_id,
                "ontology_key": FLEET_MANAGEMENT_FEE_KEY,
                "ontology_family": "clause",
                "entity_ref": entity_ref,
                "document_id": f"document:{verified.digest}",
                "status": "asserted",
                "value": canonical_value,
                "unit": CANONICAL_FEE_UNIT,
                "as_reported_value": reported_value,
                "as_reported_unit": REPORTED_FEE_UNIT,
                "as_of": validated_as_of,
                "text_basis": text_basis,
                "value_text": record["value_text"],
                "evidence": evidence_obj,
                "provenance": {
                    "document": {
                        "source_id": verified.digest,
                        "locator": dict(evidence_obj["locator"]),
                    },
                    "mirror": {
                        "mirror_root": ".",
                        "blob_path": f"source/{verified.source_name}",
                        "page_anchor": f"#page={segment.page}",
                    },
                },
            }
            if is_stepped:
                fact["step"] = index
                fact["step_label"] = str(step_entry["period"])

            validate("tracked-variable-v1", fact)
            facts.append(fact)
            evidence_by_id[evidence_obj["evidence_id"]] = evidence_obj

    facts.sort(key=_fact_sort_key)

    facts_payload: dict[str, Any] = {
        "schema_version": FACT_SET_SCHEMA_VERSION,
        "producer": PRODUCER_REPO,
        "dictionary_version": DICTIONARY_VERSION,
        "facts": facts,
    }

    run_id = _run_id(
        source_sha256=verified.digest,
        entity_ref=entity_ref,
        as_of=validated_as_of,
    )

    files: dict[str, bytes] = {
        "facts.json": dump_json(facts_payload),
        f"source/{verified.source_name}": verified.source,
    }
    for evidence_id in sorted(evidence_by_id):
        files[f"evidence-{evidence_id}.json"] = dump_json(evidence_by_id[evidence_id])

    artifacts: list[dict[str, Any]] = []
    for rel_path, data in sorted(files.items()):
        if rel_path == "facts.json":
            artifact_id = "facts"
            kind = "tracked_variables"
        elif rel_path.startswith("evidence-") and rel_path.endswith(".json"):
            artifact_id = Path(rel_path).stem
            kind = "evidence"
        else:
            artifact_id = f"source-{verified.digest[:16]}"
            kind = "data"
        artifacts.append(
            {
                "artifact_id": artifact_id,
                "name": Path(rel_path).name,
                "kind": kind,
                "path": rel_path,
                "sha256": sha256_bytes(data),
                "bytes": len(data),
                "media_type": _media_type_for(rel_path),
            }
        )

    unresolved = extracted["unresolved"]
    warnings = [
        {
            "code": str(item.get("reason", "unresolved")),
            "severity": "warning",
            "message": f"unresolved {item.get('ontology_key', LOCAL_MANAGEMENT_FEE_KEY)}: {item.get('reason', 'unknown')}",
        }
        for item in unresolved
    ]
    evidence_ids = sorted(evidence_by_id)
    document_text_basis = _summary_text_basis(verified.segments)
    pages_with_text = _summary_pages_with_text(verified.segments)

    run_record: dict[str, Any] = {
        "schema_version": "run-contract/v1",
        "repo": PRODUCER_REPO,
        "tool": REFERENCE_RUN_TOOL,
        "run_id": run_id,
        "status": "partial" if unresolved else "success",
        "github_issue": REFERENCE_RUN_ISSUE,
        "actor": {
            "kind": "recipe",
            "id": REFERENCE_RUN_TOOL,
            "intent": "emit fleet-layout reference run with typed management fee facts",
        },
        "inputs": {
            "validated": True,
            "refs": [f"sha256:{verified.digest}"],
            "summary": {
                "as_of": validated_as_of,
                "entity_ref": entity_ref,
                "source_filename": verified.source_name,
                "text_basis": document_text_basis,
                "pages_with_text": pages_with_text,
            },
        },
        "outputs": {
            "manifest_ref": "manifest.json",
            "artifact_ids": [
                *[artifact["artifact_id"] for artifact in artifacts],
                RUN_ENVELOPE_ARTIFACT_ID,
            ],
            "summary": {
                "evidence_count": len(evidence_ids),
                "fact_count": len(facts),
                "unresolved_count": len(unresolved),
            },
        },
        "provenance": {
            "tool_version": _tool_version(),
            "git_sha": None,
            "python_version": platform.python_version(),
            "platform": sys.platform,
        },
        "warnings": warnings,
        "evidence_refs": evidence_ids,
        "identity_refs": [entity_ref],
    }
    validate("run-contract-v1", run_record)
    run_bytes = dump_json(run_record)

    artifacts.append(
        {
            "artifact_id": RUN_ENVELOPE_ARTIFACT_ID,
            "name": "run.json",
            "kind": "envelope",
            "path": "run.json",
            "sha256": sha256_bytes(run_bytes),
            "bytes": len(run_bytes),
            "media_type": "application/json",
        }
    )
    artifacts.sort(key=lambda artifact: artifact["path"])

    manifest: dict[str, Any] = {
        "schema_version": "artifact-manifest/v1",
        "run_id": run_id,
        "tool": REFERENCE_RUN_TOOL,
        "git_sha": None,
        "artifacts": artifacts,
    }
    validate("artifact-manifest-v1", manifest)

    raw_destination = _validate_destination(raw_destination)
    raw_destination.mkdir(parents=True, exist_ok=True)
    destination = raw_destination.resolve()
    created_dirs: set[Path] = {destination}

    for rel_path, data in sorted(files.items()):
        _write_bundle_file(destination, rel_path, data, created_dirs=created_dirs)

    manifest_path = _write_bundle_file(
        destination, "manifest.json", dump_json(manifest), created_dirs=created_dirs
    )
    run_path = _write_bundle_file(destination, "run.json", run_bytes, created_dirs=created_dirs)

    return {
        "run_id": run_id,
        "out_dir": str(destination),
        "run_path": str(run_path),
        "manifest_path": str(manifest_path),
        "facts_path": str(destination / "facts.json"),
        "fact_count": len(facts),
        "evidence_ids": evidence_ids,
        "facts": facts_payload,
        "manifest": manifest,
        "run": run_record,
    }
