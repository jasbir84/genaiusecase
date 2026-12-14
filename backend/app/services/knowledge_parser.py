"""Knowledge base file parsing (Req 5.1): PDF, DOCX, PPTX, XLSX and Markdown.

PDF, DOCX and XLSX go through ``RFPParser`` (same encrypted, corrupt and size checks as RFP upload).
PPTX and Markdown are detected here, before ``validate_upload``, which only knows the RFP formats.
Every handler returns ``Block`` objects, so ``build_outline`` gives the section tree for all five.
"""
import io
import re
import zipfile

from app.services.rfp_parser import Block, BlockKind, NoReadableContent, ParsedDocument, RFPParser, StoredFile
from app.services.uploads import (
    MAX_UPLOAD_BYTES, CorruptFile, EncryptedFile, FileTooLarge, UnsupportedFormat, UploadError,
    validate_upload,
)

KB_FORMATS = ("PDF", "DOCX", "PPTX", "XLSX", "Markdown")
_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_MARKDOWN_SUFFIXES = (".md", ".markdown")


class KbUnsupportedFormat(UnsupportedFormat):
    def __init__(self) -> None:
        UploadError.__init__(
            self, "Unsupported file format. Supported formats: " + ", ".join(KB_FORMATS) + ".")


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_LIST = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+\S")


def parse_markdown(text: str) -> list[Block]:
    """``#`` lines are headings (level = number of ``#``). The location of every block is the text of
    the nearest heading above it, or ``Top of document``. Text inside code fences is kept as is."""
    blocks: list[Block] = []
    where = "Top of document"
    para: list[str] = []
    in_fence = False

    def flush() -> None:
        if para:
            blocks.append(Block(BlockKind.PARAGRAPH, " ".join(para), where))
            para.clear()

    for raw in text.splitlines():
        line = raw.rstrip()
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        m = None if in_fence else _HEADING.match(line)
        if m and m.group(2):
            flush()
            where = m.group(2)
            blocks.append(Block(BlockKind.HEADING, where, where, len(m.group(1))))
        elif not line.strip():
            flush()
        elif not in_fence and _LIST.match(line):
            flush()
            blocks.append(Block(BlockKind.LIST_ITEM, line.strip(), where))
        elif in_fence:
            flush()
            if line.strip():
                blocks.append(Block(BlockKind.PARAGRAPH, line.strip(), where))
        else:
            para.append(line.strip())
    flush()
    return blocks


def _pptx_blocks(data: bytes) -> list[Block]:
    from pptx import Presentation

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception:  # noqa: BLE001 - python-pptx raises many types for bad packages
        raise CorruptFile() from None
    blocks: list[Block] = []
    try:
        for n, slide in enumerate(prs.slides, start=1):
            where = f"Slide {n}"
            title_shape = slide.shapes.title
            title = title_shape.text_frame.text.strip() if title_shape is not None else ""
            blocks.append(Block(BlockKind.HEADING, title or where, where, 1))
            for shape in slide.shapes:
                if title_shape is not None and shape.shape_id == title_shape.shape_id:
                    continue
                if shape.has_text_frame:
                    for para in shape.text_frame.paragraphs:
                        text = "".join(r.text for r in para.runs).strip()
                        if text:
                            blocks.append(Block(BlockKind.PARAGRAPH, text, where))
                elif getattr(shape, "has_table", False) and shape.has_table:
                    rows = []
                    for row in shape.table.rows:
                        cells = [c.text.strip().replace("\n", " ") for c in row.cells]
                        if any(cells):
                            rows.append(" | ".join(cells))
                    if rows:
                        blocks.append(Block(BlockKind.TABLE, "\n".join(rows), where))
    except Exception:  # noqa: BLE001
        raise CorruptFile() from None
    return blocks


def _is_pptx(data: bytes, filename: str) -> bool:
    """True for a PPTX package. Raises ``EncryptedFile`` or ``CorruptFile`` for a broken one."""
    if data.startswith(_OLE):
        if filename.lower().endswith(".pptx"):  # Office wraps encrypted OOXML in an OLE container
            raise EncryptedFile()
        return False
    if not data.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            if "ppt/presentation.xml" not in names or "[Content_Types].xml" not in names:
                return False
            if any(i.flag_bits & 0x1 for i in infos):
                raise EncryptedFile()
            if z.testzip() is not None:
                raise CorruptFile()
            return True
    except (zipfile.BadZipFile, EOFError, OSError, ValueError, NotImplementedError):
        raise CorruptFile() from None


class KnowledgeParser:
    def __init__(self, rfp_parser: RFPParser) -> None:
        self._rfp = rfp_parser

    def parse(self, file: StoredFile) -> ParsedDocument:
        """Raises ``FileTooLarge``, ``KbUnsupportedFormat``, ``EncryptedFile``, ``CorruptFile`` or
        ``NoReadableContent``. ``str(exc)`` is safe to show."""
        if len(file.data) > MAX_UPLOAD_BYTES:
            raise FileTooLarge()
        if file.name.lower().endswith(_MARKDOWN_SUFFIXES):
            try:
                if b"\x00" in file.data:
                    raise UnicodeDecodeError("utf-8", b"", 0, 1, "NUL")
                text = file.data.decode("utf-8-sig")
            except UnicodeDecodeError:
                raise KbUnsupportedFormat() from None
            blocks = parse_markdown(text)
            if not blocks:
                raise NoReadableContent()
            return ParsedDocument(file.name, "Markdown", blocks)
        if _is_pptx(file.data, file.name):
            blocks = _pptx_blocks(file.data)
            if not any(b.kind is not BlockKind.HEADING or b.text != b.location for b in blocks):
                raise NoReadableContent()
            return ParsedDocument(file.name, "PPTX", blocks)
        try:
            return self._rfp.parse(file)
        except UnsupportedFormat:
            raise KbUnsupportedFormat() from None
