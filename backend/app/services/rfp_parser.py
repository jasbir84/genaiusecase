"""RFP_Parser: text, headings, lists and tables from PDF, DOCX and XLSX, then a section outline
(Req 2.1 to 2.4).

``RFPParser.parse`` picks the format handler from the file's bytes (``validate_upload``), so an
encrypted, corrupt or unsupported file raises the same errors as at upload. Handlers return a flat
list of ``Block`` objects in source order. ``build_outline`` turns that list into a ``Section``
tree: a heading opens a section, deeper headings nest under it, and every other block is appended
to the text of the section it follows. Sections are numbered in source order (``order``).

PDF text comes from a ``PdfExtractor`` (Document AI behind an interface). A page with no text after
the layout pass goes to the OCR pass (2.4); if OCR also yields nothing, or fails, the page is
recorded in ``unreadable_pages`` and the rest of the file is still parsed.
"""
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from app.services.uploads import CorruptFile, FileFormat, UploadError, validate_upload


class BlockKind(StrEnum):
    HEADING = "HEADING"
    PARAGRAPH = "PARAGRAPH"
    LIST_ITEM = "LIST_ITEM"
    TABLE = "TABLE"


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    location: str  # "Page 3" or "Sheet: Pricing"
    level: int = 0  # headings only, 1 is the top level


@dataclass(frozen=True)
class StoredFile:
    name: str
    data: bytes


@dataclass
class ParsedDocument:
    source_file: str
    format: FileFormat | str  # the knowledge base adds "PPTX" and "Markdown"
    blocks: list[Block]
    unreadable_pages: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class Section:
    id: UUID
    file_id: UUID
    parent_id: UUID | None
    title: str
    text: str
    page_or_sheet: str
    order: int
    source_file: str
    extraction_failed: bool = False  # set by requirement extraction (task 5)


class NoReadableContent(UploadError):
    """Parsing found nothing to extract. ``str(exc)`` is shown to the user."""

    def __init__(self, unreadable_pages: list[int] | None = None) -> None:
        extra = f" Unreadable pages: {', '.join(map(str, unreadable_pages))}." if unreadable_pages else ""
        super().__init__("No readable text could be extracted from the file." + extra)


# PDF extraction interface (Document AI sits behind it) ------------------------------------------


@dataclass(frozen=True)
class PdfBlock:
    text: str
    kind: BlockKind | None = None  # None: the extractor did not classify it
    level: int = 0  # headings classified by the extractor
    font_size: float | None = None


@dataclass(frozen=True)
class PdfPage:
    number: int  # 1-based
    blocks: list[PdfBlock]

    @property
    def has_text(self) -> bool:
        return any(b.text.strip() for b in self.blocks)


class PdfExtractor(Protocol):
    def layout(self, data: bytes) -> list[PdfPage]:
        """Layout pass over the whole file. Every page is returned, with no blocks if it has no text."""

    def ocr(self, data: bytes, page_numbers: list[int]) -> dict[int, PdfPage]:
        """OCR pass for the given pages. A page it cannot read is absent or has no text."""


_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)[.)]?\s+\S")
_LIST_MARK = re.compile(r"^(?:[-\u2022*\u25cf\u25aa]|\d+[.)]|\(?[a-zA-Z][.)])\s+\S")
_MAX_HEADING_CHARS = 120


def _looks_like_heading_text(text: str) -> bool:
    return len(text) <= _MAX_HEADING_CHARS and "\n" not in text and not text.endswith((".", ";", ","))


class PdfHandler:
    def __init__(self, extractor: PdfExtractor) -> None:
        self.extractor = extractor

    def parse(self, file: StoredFile) -> tuple[list[Block], list[int]]:
        pages = {p.number: p for p in self.extractor.layout(file.data)}
        empty = sorted(n for n, p in pages.items() if not p.has_text)
        unreadable: list[int] = []
        if empty:
            try:
                ocr = self.extractor.ocr(file.data, empty)
            except Exception:  # noqa: BLE001 - an OCR outage must not fail the whole file (2.4)
                ocr = {}
            for n in empty:
                page = ocr.get(n)
                if page is not None and page.has_text:
                    pages[n] = page
                else:
                    unreadable.append(n)
        blocks = self._classify([pages[n] for n in sorted(pages) if n not in unreadable])
        return blocks, unreadable

    def _classify(self, pages: list[PdfPage]) -> list[Block]:
        sized = Counter()
        for p in pages:
            for b in p.blocks:
                if b.font_size and b.kind in (None, BlockKind.PARAGRAPH):
                    sized[b.font_size] += len(b.text)
        body = sized.most_common(1)[0][0] if sized else None
        larger = sorted({s for s in sized if body and s > body * 1.1}, reverse=True)
        out: list[Block] = []
        for page in pages:
            where = f"Page {page.number}"
            for b in page.blocks:
                text = b.text.strip()
                if not text:
                    continue
                if b.kind is BlockKind.HEADING:
                    out.append(Block(BlockKind.HEADING, text, where, max(b.level, 1)))
                    continue
                if b.kind in (BlockKind.TABLE, BlockKind.LIST_ITEM):
                    out.append(Block(b.kind, text, where))
                    continue
                level = self._heading_level(text, b.font_size, larger)
                if level:
                    out.append(Block(BlockKind.HEADING, text, where, level))
                elif _LIST_MARK.match(text):
                    out.append(Block(BlockKind.LIST_ITEM, text, where))
                else:
                    out.append(Block(BlockKind.PARAGRAPH, text, where))
        return out

    @staticmethod
    def _heading_level(text: str, size: float | None, larger: list[float]) -> int:
        """Numbering wins (``2.1`` is level 2); otherwise a font size above the body size."""
        if not _looks_like_heading_text(text):
            return 0
        m = _NUMBERED.match(text)
        if m:
            return len(m.group(1).split("."))
        if size is not None and size in larger:
            return larger.index(size) + 1
        return 0


# DOCX ---------------------------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


class DocxHandler:
    """Heading styles give headings (``Title`` and ``Heading N``). Page numbers are counted from page
    breaks stored in the file, so they are approximate (Word does not store layout pages)."""

    def parse(self, file: StoredFile) -> tuple[list[Block], list[int]]:
        import docx
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        try:
            document = docx.Document(io.BytesIO(file.data))
        except Exception:  # noqa: BLE001 - python-docx raises many types for bad packages
            raise CorruptFile() from None
        blocks: list[Block] = []
        page = 1
        for child in document.element.body.iterchildren():
            if child.tag == f"{_W}p":
                para = Paragraph(child, document)
                page += self._page_breaks(child)
                text = para.text.strip()
                if not text:
                    continue
                where = f"Page {page}"
                level = self._heading_level(para)
                if level:
                    blocks.append(Block(BlockKind.HEADING, text, where, level))
                elif self._is_list(para, child):
                    blocks.append(Block(BlockKind.LIST_ITEM, text, where))
                else:
                    blocks.append(Block(BlockKind.PARAGRAPH, text, where))
            elif child.tag == f"{_W}tbl":
                rows = []
                for row in Table(child, document).rows:
                    cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                    if any(cells):
                        rows.append(" | ".join(cells))
                if rows:
                    blocks.append(Block(BlockKind.TABLE, "\n".join(rows), f"Page {page}"))
        return blocks, []

    @staticmethod
    def _page_breaks(p) -> int:
        hard = sum(1 for br in p.iter(f"{_W}br") if br.get(f"{_W}type") == "page")
        soft = sum(1 for _ in p.iter(f"{_W}lastRenderedPageBreak"))
        return max(hard, soft)

    @staticmethod
    def _heading_level(para) -> int:
        name = (para.style.name if para.style is not None else "") or ""
        if name == "Title":
            return 1
        m = re.fullmatch(r"Heading\s+(\d+)", name)
        return int(m.group(1)) if m else 0

    @staticmethod
    def _is_list(para, element) -> bool:
        name = (para.style.name if para.style is not None else "") or ""
        return name.startswith("List") or element.find(f"{_W}pPr/{_W}numPr") is not None


# XLSX ---------------------------------------------------------------------------------------------


class XlsxHandler:
    """Each sheet is a top-level section named after the sheet. Its first non-empty row is the header
    row; the rows are kept as one table, cells joined by `` | ``."""

    def parse(self, file: StoredFile) -> tuple[list[Block], list[int]]:
        import openpyxl

        try:
            wb = openpyxl.load_workbook(io.BytesIO(file.data), read_only=True, data_only=True)
        except Exception:  # noqa: BLE001
            raise CorruptFile() from None
        blocks: list[Block] = []
        try:
            for ws in wb.worksheets:
                where = f"Sheet: {ws.title}"
                blocks.append(Block(BlockKind.HEADING, ws.title, where, 1))
                rows = []
                for row in ws.iter_rows(values_only=True):
                    cells = ["" if v is None else str(v).strip().replace("\n", " ") for v in row]
                    while cells and not cells[-1]:
                        cells.pop()
                    if cells:
                        rows.append(" | ".join(cells))
                if rows:
                    blocks.append(Block(BlockKind.TABLE, "\n".join(rows), where))
        except Exception:  # noqa: BLE001
            raise CorruptFile() from None
        finally:
            wb.close()
        return blocks, []


# Parser and outline -------------------------------------------------------------------------------


class RFPParser:
    def __init__(self, pdf_extractor: PdfExtractor) -> None:
        self._handlers = {
            FileFormat.PDF: PdfHandler(pdf_extractor),
            FileFormat.DOCX: DocxHandler(),
            FileFormat.XLSX: XlsxHandler(),
        }

    def parse(self, file: StoredFile) -> ParsedDocument:
        """Raises ``UnsupportedFormat``, ``FileTooLarge``, ``EncryptedFile``, ``CorruptFile`` or
        ``NoReadableContent``."""
        fmt = validate_upload(file.data, filename=file.name)
        blocks, unreadable = self._handlers[fmt].parse(file)
        if not blocks:
            raise NoReadableContent(unreadable)
        return ParsedDocument(file.name, fmt, blocks, unreadable)


def build_outline(doc: ParsedDocument, file_id: UUID) -> list[Section]:
    """Sections in source order (pre-order of the tree). ``order`` is 0, 1, 2, ... in that order."""
    has_heading = any(b.kind is BlockKind.HEADING for b in doc.blocks)
    sections: list[Section] = []
    stack: list[tuple[int, UUID]] = []  # (heading level, section id)
    current: dict | None = None

    def close() -> None:
        if current is not None:
            sections.append(Section(
                current["id"], file_id, current["parent"], current["title"],
                "\n".join(current["lines"]), current["where"], len(sections), doc.source_file))

    for b in doc.blocks:
        if b.kind is BlockKind.HEADING:
            close()
            while stack and stack[-1][0] >= b.level:
                stack.pop()
            sid = uuid4()
            current = {"id": sid, "parent": stack[-1][1] if stack else None, "title": b.text,
                       "where": b.location, "lines": []}
            stack.append((b.level, sid))
        else:
            if current is None:  # text before the first heading
                current = {"id": uuid4(), "parent": None, "where": b.location, "lines": [],
                           "title": "Preamble" if has_heading else doc.source_file}
            current["lines"].append(f"- {b.text}" if b.kind is BlockKind.LIST_ITEM and not _LIST_MARK.match(b.text) else b.text)
    close()
    return sections
