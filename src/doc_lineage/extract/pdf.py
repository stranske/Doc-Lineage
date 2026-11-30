"""PDF extraction with per-page text-layer detection and OCR fallback."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from io import BytesIO
from typing import TYPE_CHECKING

from doc_lineage.extract.models import CoverageStats, Document, Span

if TYPE_CHECKING:
    from PIL.Image import Image

    from doc_lineage.extract.cache import ExtractCache, OCRMode
    from doc_lineage.extract.ocr import OCRBackend


_logger = logging.getLogger(__name__)


def extract_pdf(
    content: bytes,
    stable_id: str,
    *,
    cache: ExtractCache,
    ocr_backend: OCRBackend | None,
    ocr_enabled: bool,
) -> Document:
    from pypdf import PdfReader

    reader = PdfReader(BytesIO(content))
    spans: list[Span] = []
    pages_with_text_layer = 0
    pages_recognized = 0
    pages_unreadable = 0
    unreadable_pages: list[int] = []
    # The recognition mode is part of the cache identity: an empty result from a
    # run with OCR off must not be replayed to a later run with OCR on.
    mode: OCRMode = "ocr" if (ocr_enabled and ocr_backend is not None) else "off"

    for page_index, page in enumerate(reader.pages, start=1):
        cached = cache.get(stable_id, page_index, mode)
        if cached and any(
            span.source == "text_layer" and span.text_lines is None for span in cached
        ):
            # Old native-text entries have already lost their line boundaries.
            # Re-extract from the PDF rather than inventing lines from flat text.
            cached = None
        if cached and any(
            span.source == "text_layer" and not page_text_is_trustworthy(page, span.text)
            for span in cached
        ):
            # Entries written before untrusted fonts were rejected recorded
            # decoded garbage as a native read. Decide the page again.
            cached = None
        if cached is not None:
            spans.extend(cached)
            outcome = _page_outcome(cached)
        else:
            page_spans, outcome = _extract_pdf_page(page, page_index, ocr_backend, ocr_enabled)
            if outcome != "retryable":
                cache.put(stable_id, page_index, page_spans, mode)
            spans.extend(page_spans)
        pages_with_text_layer += int(outcome == "text_layer")
        pages_recognized += int(outcome == "ocr")
        if outcome in {"unreadable", "retryable"}:
            pages_unreadable += 1
            unreadable_pages.append(page_index)

    coverage = CoverageStats(
        pages_with_text_layer=pages_with_text_layer,
        pages_recognized=pages_recognized,
        pages_unreadable=pages_unreadable,
        unreadable_pages=tuple(unreadable_pages),
    )
    return Document(stable_id=stable_id, spans=spans, coverage=coverage)


def recover_pdf_pages(
    data: bytes,
    page_numbers: Sequence[int],
    *,
    ocr_backend: OCRBackend,
    use_text_layer: bool = True,
) -> tuple[Span, ...]:
    """Recover selected one-based pages from the caller's immutable snapshot.

    Reuse the extraction API's real rendering/recognition boundary without
    changing or populating its cache. Malformed PDFs and unavailable page
    recovery leave the caller's original unreadable-page finding intact.
    Set ``use_text_layer=False`` when the caller has already rejected native
    text, so an unchecked decoding retry cannot replace that finding.
    """
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(BytesIO(data))
    except (PdfReadError, OSError, ValueError) as exc:
        _logger.warning("PDF recovery parsing failed (%s)", type(exc).__name__)
        return ()
    spans: list[Span] = []
    for page_number in page_numbers:
        try:
            if not 1 <= page_number <= len(reader.pages):
                continue
            recovered, _outcome = _extract_pdf_page(
                reader.pages[page_number - 1],
                page_number,
                ocr_backend,
                True,
                use_text_layer=use_text_layer,
            )
        except (PdfReadError, OSError, ValueError, RuntimeError) as exc:
            _logger.warning("PDF recovery failed for page %s (%s)", page_number, type(exc).__name__)
            continue
        spans.extend(recovered)
    return tuple(spans)


def _page_outcome(spans: list[Span]) -> str:
    if not spans:
        return "unreadable"
    if any(span.source == "text_layer" for span in spans):
        return "text_layer"
    return "ocr"


def _extract_pdf_page(
    page: object,
    page_number: int,
    ocr_backend: OCRBackend | None,
    ocr_enabled: bool,
    *,
    use_text_layer: bool = True,
) -> tuple[list[Span], str]:
    from pypdf import PageObject

    assert isinstance(page, PageObject)
    raw_text = (page.extract_text() or "") if use_text_layer else ""
    text = raw_text.strip()
    if text and not page_text_is_trustworthy(page, text):
        # Text decoded through a font pypdf cannot map is not the page's text.
        # Treat the page as having no text layer so recognition decides it.
        raw_text = text = ""
    rotation = int(page.get("/Rotate", 0) or 0)

    if text:
        span = Span(
            text=_normalize_reading_order(text),
            page=page_number,
            bbox=None,
            source="text_layer",
            text_lines=tuple(raw_text.splitlines()),
        )
        return [span], "text_layer"

    if not ocr_enabled or ocr_backend is None:
        return [], "unreadable"

    image = _render_page_image(page)
    if image is None:
        # No page renderer available, so this page was never actually looked at.
        # Reporting it as unreadable is the whole point of the coverage contract.
        return [], "retryable"
    try:
        recognized = (ocr_backend.recognize(image, rotation=rotation) or "").strip()
    except (OSError, RuntimeError, ValueError) as exc:
        _logger.warning("OCR recognizer failed for page %s (%s)", page_number, type(exc).__name__)
        # An installed backend can still fail on one page. Keep that page
        # explicitly unreadable and allow other pages to make progress.
        return [], "retryable"
    if recognized:
        span = Span(
            text=recognized,
            page=page_number,
            bbox=None,
            source="ocr",
            text_lines=tuple(recognized.splitlines()),
        )
        return [span], "ocr"

    return [], "unreadable"


def page_text_is_trustworthy(page: object, text: str) -> bool:
    """Return whether ``text`` extracted from ``page`` is evidence of its content.

    pypdf decodes any font it is handed, guessing when it cannot map an
    encoding, so non-empty text alone does not prove the page was read. Trust
    it only when every page font is mapped by ``/ToUnicode`` or a known
    encoding whose ``/Differences`` name known glyphs, and nothing decoded to
    U+FFFD. A font dictionary that cannot be inspected is not trusted.
    """
    from pypdf.errors import PdfReadError

    if "\ufffd" in text:
        return False
    try:
        return _supported_page_fonts(page)
    except (PdfReadError, ValueError, KeyError, TypeError, AttributeError):
        return False


def _supported_page_fonts(page: object) -> bool:
    from pypdf import PageObject
    from pypdf._codecs import adobe_glyphs, charset_encoding

    assert isinstance(page, PageObject)
    resources = page.get("/Resources", {})
    if hasattr(resources, "get_object"):
        resources = resources.get_object()
    fonts = resources.get("/Font", {})
    if hasattr(fonts, "get_object"):
        fonts = fonts.get_object()
    for reference in fonts.values():
        font = reference.get_object()
        # ToUnicode is the authoritative font-to-Unicode map when present.
        if font.get("/ToUnicode") is not None:
            continue
        encoding = font.get("/Encoding", "/StandardEncoding")
        if hasattr(encoding, "get_object"):
            encoding = encoding.get_object()
        if isinstance(encoding, str):
            if encoding not in charset_encoding:
                return False
        elif isinstance(encoding, dict):
            if encoding.get("/BaseEncoding", "/StandardEncoding") not in charset_encoding:
                return False
            if any(
                isinstance(value, str) and value not in adobe_glyphs
                for value in encoding.get("/Differences", [])
            ):
                return False
        else:
            return False
    return True


def _normalize_reading_order(text: str) -> str:
    """Collapse the whitespace that rotated and watermarked layouts introduce.

    ``pypdf.PageObject.extract_text`` already applies the page's ``/Rotate``
    entry, so the text arrives in reading order; what it does not do is collapse
    the ragged runs of spaces and newlines that a rotated text matrix or a
    diagonal watermark leaves behind.
    """
    return " ".join(text.split())


def _render_page_image(page: object) -> Image | None:
    """Render one page to an image, or return ``None`` when that is impossible.

    A missing renderer is an unreadable page, not a blank one: returning a
    placeholder image here would let any supplied OCR backend "recognize" an
    empty page and report it as read.
    """
    from pypdf import PageObject

    assert isinstance(page, PageObject)
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return None

    import io

    from pypdf import PdfWriter

    buffer = io.BytesIO()
    writer = PdfWriter()
    writer.add_page(page)
    writer.write(buffer)
    try:
        doc = pdfium.PdfDocument(buffer.getvalue())
    except Exception:  # noqa: BLE001 - any pdfium failure is an unreadable page
        return None
    try:
        rendered: Image = doc[0].render(scale=2).to_pil()
    except Exception:  # noqa: BLE001 - see above
        return None
    finally:
        doc.close()
    return rendered
