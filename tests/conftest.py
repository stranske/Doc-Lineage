"""Shared optional-Docling stub; production adapter and ingest stay real."""

from __future__ import annotations

import re
import sys
import types
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest


def patch_raw_byte_font_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate pre-fix object-stream routing that keys only on raw ``/Font`` markers."""
    import doc_lineage.adapters.docling_segmenter as seg

    real_offline = seg._offline_pages

    def raw_byte_only(data: bytes) -> tuple[object, ...]:
        font_markers = (b"/Font", b"/Encoding", b"/ToUnicode")
        if not any(marker in data for marker in font_markers):
            return seg._fontless_ascii_pages(data)
        return real_offline(data)

    monkeypatch.setattr(seg, "_offline_pages", raw_byte_only)


def patch_staff_fee_grammar_without_first_close_discount(monkeypatch: pytest.MonkeyPatch) -> None:
    """Simulate staff-fee grammar that omits the optional first-close discount clause."""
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


def write_synthetic_staff_memo_pdf(path: Path, bullets: Sequence[str]) -> Path:
    """Write a deterministic one-page synthetic staff memo PDF preserving Unicode bullets."""
    import reportlab
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen import canvas

    if "Vera" not in pdfmetrics.getRegisteredFontNames():
        vera_path = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
        pdfmetrics.registerFont(TTFont("Vera", str(vera_path)))

    pdf = canvas.Canvas(str(path), invariant=1)
    pdf.setFont("Vera", 10)
    pdf.drawString(40, 770, "FEES: Fees are aligned with industry standards.")
    y = 745
    for bullet in bullets:
        pdf.drawString(40, y, bullet)
        y -= 20
    pdf.showPage()
    pdf.save()
    return path


@pytest.fixture
def docling_items(monkeypatch: pytest.MonkeyPatch) -> Callable[[Sequence[tuple[int, str]]], None]:
    """Install a converter with explicit text-item/page provenance, without model downloads."""

    def install(items: Sequence[tuple[int, str]]) -> None:
        class Document:
            pages = {page: object() for page, _text in items}
            num_pages = max(pages, default=0)

            def iterate_items(self) -> list[tuple[types.SimpleNamespace, int]]:
                return [
                    (
                        types.SimpleNamespace(
                            text=text, prov=[types.SimpleNamespace(page_no=page)]
                        ),
                        0,
                    )
                    for page, text in items
                ]

        class Converter:
            def convert(self, source: str) -> types.SimpleNamespace:
                # Verify that the adapter supplies its immutable input snapshot.
                assert Path(source).read_bytes().startswith(b"%PDF")
                return types.SimpleNamespace(document=Document())

        converter = types.ModuleType("docling.document_converter")
        converter.DocumentConverter = Converter  # type: ignore[attr-defined]
        exceptions = types.ModuleType("docling.exceptions")
        exceptions.ConversionError = RuntimeError  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "docling", types.ModuleType("docling"))
        monkeypatch.setitem(sys.modules, "docling.document_converter", converter)
        monkeypatch.setitem(sys.modules, "docling.exceptions", exceptions)

    return install
