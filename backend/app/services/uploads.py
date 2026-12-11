"""Upload validation (Req 1.3 to 1.5). The format comes from the file's bytes, not its extension.

``validate_upload`` raises one of four errors whose ``str()`` is the message shown to the user.
Order: size, then format, then password protection, then corruption.
"""
import io
import re
import zipfile
from enum import StrEnum

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UPLOAD_MB = 50


class FileFormat(StrEnum):
    PDF = "PDF"
    DOCX = "DOCX"
    XLSX = "XLSX"


SUPPORTED_FORMATS = tuple(f.value for f in FileFormat)


class UploadError(Exception):
    """Base class; ``str(exc)`` is safe to show to the user."""


class UnsupportedFormat(UploadError):
    def __init__(self) -> None:
        super().__init__(
            "Unsupported file format. Supported formats: " + ", ".join(SUPPORTED_FORMATS) + "."
        )


class FileTooLarge(UploadError):
    def __init__(self) -> None:
        super().__init__(f"The file is larger than the maximum allowed size of {MAX_UPLOAD_MB} MB.")


class EncryptedFile(UploadError):
    def __init__(self) -> None:
        super().__init__(
            "The file is password-protected. Remove the password and upload it again."
        )


class CorruptFile(UploadError):
    def __init__(self) -> None:
        super().__init__("The file is corrupted or cannot be read. Check it and upload it again.")


_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # legacy container; Office wraps encrypted OOXML in it
_ZIP = (b"PK\x03\x04", b"PK\x05\x06")
_PDF_ENCRYPT = re.compile(rb"/Encrypt\b")


def validate_upload(data: bytes, size_bytes: int | None = None, filename: str = "") -> FileFormat:
    """Return the detected format, or raise. ``size_bytes`` defaults to ``len(data)``."""
    size = len(data) if size_bytes is None else size_bytes
    if size > MAX_UPLOAD_BYTES:
        raise FileTooLarge()
    if data.startswith(_OLE):
        # An encrypted .docx/.xlsx is an OLE file; a legacy .doc/.xls is not a supported format.
        if filename.lower().endswith((".docx", ".xlsx")):
            raise EncryptedFile()
        raise UnsupportedFormat()
    if b"%PDF-" in data[:1024]:
        _check_pdf(data)
        return FileFormat.PDF
    if data.startswith(_ZIP):
        return _check_ooxml(data)
    raise UnsupportedFormat()


def _check_pdf(data: bytes) -> None:
    if _PDF_ENCRYPT.search(data):
        raise EncryptedFile()
    if b"%%EOF" not in data[-1024:]:
        raise CorruptFile()


def _check_ooxml(data: bytes) -> FileFormat:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            if "word/document.xml" in names and "[Content_Types].xml" in names:
                fmt = FileFormat.DOCX
            elif "xl/workbook.xml" in names and "[Content_Types].xml" in names:
                fmt = FileFormat.XLSX
            else:
                raise UnsupportedFormat()  # a valid zip of some other kind
            if any(i.flag_bits & 0x1 for i in infos):
                raise EncryptedFile()
            if z.testzip() is not None:
                raise CorruptFile()
            return fmt
    except (zipfile.BadZipFile, EOFError, OSError, ValueError, NotImplementedError):
        raise CorruptFile() from None
