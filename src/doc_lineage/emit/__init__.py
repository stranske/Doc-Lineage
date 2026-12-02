"""Emitters for the backplane contracts this repo produces."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from doc_lineage.emit.evidence import (
    EVIDENCE_DIRNAME,
    EVIDENCE_METHODS,
    EVIDENCE_SCHEMA_NAME,
    EVIDENCE_SCHEMA_VERSION,
    EXCERPT_MAX_CHARS,
    Span,
    bound_excerpt,
    emit_evidence_object,
    evidence_id_for,
)

if TYPE_CHECKING:
    from doc_lineage.emit.reference_run import emit_reference_run

__all__ = [
    "EVIDENCE_DIRNAME",
    "EVIDENCE_METHODS",
    "EVIDENCE_SCHEMA_NAME",
    "EVIDENCE_SCHEMA_VERSION",
    "EXCERPT_MAX_CHARS",
    "Span",
    "bound_excerpt",
    "emit_evidence_object",
    "emit_reference_run",
    "evidence_id_for",
]


def __getattr__(name: str) -> Any:
    if name == "emit_reference_run":
        from doc_lineage.emit.reference_run import emit_reference_run

        return emit_reference_run
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
