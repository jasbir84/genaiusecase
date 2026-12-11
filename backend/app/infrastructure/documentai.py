"""PDF extraction through Document AI, and a fake for tests.

``DocumentAIPdfExtractor`` uses a Layout Parser processor for the layout pass and an OCR processor
for pages that had no text (Req 2.4). It needs the ``gcp`` extra and is only tested with a fake
client: no Document AI call is made in tests. Settings: ``DOCAI_LOCATION`` (``eu`` or ``us``, a
Document AI multi-region, not the Cloud Run region), ``DOCAI_LAYOUT_PROCESSOR_ID`` and
``DOCAI_OCR_PROCESSOR_ID``. Online processing has page limits per request; see gaps.md.
"""
from app.config import ConfigurationError, Settings
from app.services.rfp_parser import BlockKind, PdfBlock, PdfExtractor, PdfPage


class FakePdfExtractor:
    """Returns prepared pages. ``ocr_pages`` is what the OCR pass finds; a page missing from it is
    unreadable. ``ocr_error`` makes the OCR pass raise."""

    def __init__(self, pages: list[PdfPage], ocr_pages: dict[int, PdfPage] | None = None,
                 ocr_error: Exception | None = None) -> None:
        self.pages, self.ocr_pages, self.ocr_error = pages, ocr_pages or {}, ocr_error
        self.ocr_calls: list[list[int]] = []

    def layout(self, data: bytes) -> list[PdfPage]:
        return list(self.pages)

    def ocr(self, data: bytes, page_numbers: list[int]) -> dict[int, PdfPage]:
        self.ocr_calls.append(list(page_numbers))
        if self.ocr_error is not None:
            raise self.ocr_error
        return {n: self.ocr_pages[n] for n in page_numbers if n in self.ocr_pages}


class DocumentAIPdfExtractor:
    def __init__(self, project_id: str, location: str, layout_processor_id: str,
                 ocr_processor_id: str, client=None) -> None:
        if client is None:
            from google.api_core.client_options import ClientOptions
            from google.cloud import documentai_v1

            client = documentai_v1.DocumentProcessorServiceClient(
                client_options=ClientOptions(api_endpoint=f"{location}-documentai.googleapis.com"))
        self._client = client
        self._name = lambda pid: client.processor_path(project_id, location, pid)
        self._layout_id, self._ocr_id = layout_processor_id, ocr_processor_id

    def _process(self, processor_id: str, data: bytes, page_numbers: list[int] | None = None):
        request = {
            "name": self._name(processor_id),
            "raw_document": {"content": data, "mime_type": "application/pdf"},
        }
        if page_numbers:
            request["process_options"] = {"individual_page_selector": {"pages": page_numbers}}
        return self._client.process_document(request=request).document

    def layout(self, data: bytes) -> list[PdfPage]:
        doc = self._process(self._layout_id, data)
        by_page: dict[int, list[PdfBlock]] = {
            i + 1: [] for i in range(len(getattr(doc, "pages", None) or []))
        }
        for block in getattr(getattr(doc, "document_layout", None), "blocks", None) or []:
            self._collect(block, by_page)
        return [PdfPage(n, blocks) for n, blocks in sorted(by_page.items())]

    def _collect(self, block, by_page: dict[int, list[PdfBlock]]) -> None:
        page = getattr(getattr(block, "page_span", None), "page_start", 0) or 1
        out = by_page.setdefault(page, [])
        if getattr(block, "text_block", None) and block.text_block.text:
            tb = block.text_block
            kind_name = (tb.type_ or "").lower()
            if kind_name.startswith("heading-"):
                out.append(PdfBlock(tb.text, BlockKind.HEADING, int(kind_name.split("-")[1] or 1)))
            else:
                out.append(PdfBlock(tb.text, BlockKind.PARAGRAPH))
            for child in tb.blocks or []:
                self._collect(child, by_page)
        elif getattr(block, "list_block", None) and block.list_block.list_entries:
            for entry in block.list_block.list_entries:
                text = " ".join(b.text_block.text for b in entry.blocks or [] if b.text_block.text)
                if text:
                    out.append(PdfBlock(text, BlockKind.LIST_ITEM))
        elif getattr(block, "table_block", None):
            rows = []
            for row in list(block.table_block.header_rows or []) + list(block.table_block.body_rows or []):
                cells = [" ".join(b.text_block.text for b in c.blocks or [] if b.text_block.text)
                         for c in row.cells]
                if any(cells):
                    rows.append(" | ".join(cells))
            if rows:
                out.append(PdfBlock("\n".join(rows), BlockKind.TABLE))

    def ocr(self, data: bytes, page_numbers: list[int]) -> dict[int, PdfPage]:
        doc = self._process(self._ocr_id, data, page_numbers)
        result: dict[int, PdfPage] = {}
        for page in doc.pages or []:
            blocks = []
            for para in page.paragraphs or []:
                segments = para.layout.text_anchor.text_segments or []
                text = "".join(doc.text[int(s.start_index or 0):int(s.end_index)] for s in segments)
                if text.strip():
                    blocks.append(PdfBlock(text.strip()))
            result[int(page.page_number)] = PdfPage(int(page.page_number), blocks)
        return result


class LazyPdfExtractor:
    """Builds the Document AI client on first use, so importing the app needs no cloud setup."""

    def __init__(self, settings: Settings) -> None:
        self._settings, self._real = settings, None

    def _get(self) -> PdfExtractor:
        if self._real is None:
            s = self._settings
            s.require_gcp()
            if s.docai_layout_processor_id.startswith("REPLACE_WITH") or \
                    s.docai_ocr_processor_id.startswith("REPLACE_WITH"):
                raise ConfigurationError(
                    "Set DOCAI_LAYOUT_PROCESSOR_ID and DOCAI_OCR_PROCESSOR_ID before parsing PDFs.")
            self._real = DocumentAIPdfExtractor(
                s.gcp_project_id, s.docai_location, s.docai_layout_processor_id,
                s.docai_ocr_processor_id)
        return self._real

    def layout(self, data: bytes) -> list[PdfPage]:
        return self._get().layout(data)

    def ocr(self, data: bytes, page_numbers: list[int]) -> dict[int, PdfPage]:
        return self._get().ocr(data, page_numbers)
