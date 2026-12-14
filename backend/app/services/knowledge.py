"""Knowledge_Ingestor (Req 5): parse, chunk into Passages, embed and index knowledge documents.

Ingestion runs synchronously in the API request (not as a job): replace and delete must be single
transactions and the Administrator needs the result or the failure reason in the response (5.4).
Tokens are approximated as whitespace-separated words (no tokenizer dependency).

Chunking, per section from ``build_outline``: paragraphs (lines) are packed into Passages of at
most 500 new tokens. A line over 500 is split at sentence ends, then at 500 words. Every Passage
after the first in a section starts with the last 50 tokens of the previous one, so a Passage has at
most 550 tokens. A last chunk under 300 tokens is merged into the one before it when the result
stays at or under 500 new tokens. A section never shares a Passage with another section.
"""
import hashlib
import re
from dataclasses import dataclass, field, replace
from datetime import date
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from app.config import ConfigurationError, Settings
from app.infrastructure.providers.base import EmbeddingProvider, ProviderError
from app.services.knowledge_parser import KnowledgeParser
from app.services.rfp_parser import NoReadableContent, Section, StoredFile, build_outline
from app.services.uploads import MAX_UPLOAD_BYTES, FileTooLarge, UploadError

EMBEDDING_DIMENSIONS = 768  # vector(768) in the schema
EMBED_BATCH_SIZE = 64
MAX_NEW_TOKENS = 500
MIN_CHUNK_TOKENS = 300
OVERLAP_TOKENS = 50


class DocCategory(StrEnum):
    PAST_PROPOSAL = "past_proposal"
    SOLUTION_DOCUMENT = "solution_document"
    CASE_STUDY = "case_study"
    PRODUCT_DATASHEET = "product_datasheet"
    SECURITY_COMPLIANCE = "security_compliance"
    PRICING_GUIDELINE = "pricing_guideline"


class DocStatus(StrEnum):
    ACTIVE = "ACTIVE"
    EXPIRED = "EXPIRED"
    DEPRECATED = "DEPRECATED"
    FAILED = "FAILED"


SETTABLE_STATUSES = (DocStatus.ACTIVE, DocStatus.EXPIRED, DocStatus.DEPRECATED)


class DocumentNotFound(Exception):
    pass


class InvalidCategory(ValueError):
    def __init__(self, value: object) -> None:
        super().__init__(
            f"Category is required and must be one of: {', '.join(c.value for c in DocCategory)}.")


class InvalidOperation(Exception):
    """The request conflicts with the document's state. ``str(exc)`` is safe to show."""


class InvalidStatus(ValueError):
    def __init__(self) -> None:
        super().__init__("Status must be ACTIVE, EXPIRED or DEPRECATED.")


class HashConflict(Exception):
    """Raised by a repository when another non-failed document already has this content hash."""


class DuplicateDocument(Exception):
    """A replacement has the content of another document."""

    def __init__(self, other: "KnowledgeDocument") -> None:
        super().__init__(f"The file has the same content as the existing document '{other.name}'.")
        self.other = other


class IngestionFailed(Exception):
    """``str(exc)`` is the reason recorded on the document and shown to the user."""

    def __init__(self, reason: str, document: "KnowledgeDocument | None" = None) -> None:
        super().__init__(reason)
        self.reason, self.document = reason, document


@dataclass(frozen=True)
class DocMeta:
    industry: str | None = None
    technology: str | None = None
    owner: str | None = None
    effective_date: date | None = None


@dataclass(frozen=True)
class KnowledgeDocument:
    id: UUID
    name: str
    category: DocCategory
    industry: str | None
    technology: str | None
    owner: str | None
    effective_date: date | None
    status: DocStatus
    content_hash: str
    version: int = 1
    failure_reason: str | None = None


@dataclass(frozen=True)
class Passage:
    id: UUID
    document_id: UUID
    text: str
    location: str
    embedding: list[float] | None = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class PassageDraft:
    text: str
    location: str
    tokens: int  # words in ``text``, overlap included
    overlap: int  # leading words repeated from the previous Passage


@dataclass(frozen=True)
class IngestResult:
    document: KnowledgeDocument
    duplicate: bool = False
    unreadable_pages: list[int] = field(default_factory=list)


# Chunking -----------------------------------------------------------------------------------------
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


def _split_line(line: str) -> list[list[str]]:
    """A line of at most 500 words stays whole; a longer one is cut at sentence ends, then at 500."""
    words = line.split()
    if len(words) <= MAX_NEW_TOKENS:
        return [words]
    pieces: list[list[str]] = []
    current: list[str] = []
    for sentence in _SENTENCE_END.split(line):
        sw = sentence.split()
        while len(sw) > MAX_NEW_TOKENS:
            if current:
                pieces.append(current)
                current = []
            pieces.append(sw[:MAX_NEW_TOKENS])
            sw = sw[MAX_NEW_TOKENS:]
        if len(current) + len(sw) > MAX_NEW_TOKENS:
            pieces.append(current)
            current = []
        current = current + sw
    if current:
        pieces.append(current)
    return pieces


def _location(section: Section) -> str:
    where = section.page_or_sheet
    if not where or where == section.title:
        return section.title
    return f"{section.title} ({where})"


def chunk_section(section: Section) -> list[PassageDraft]:
    units = [u for line in section.text.split("\n") if line.strip() for u in _split_line(line)]
    chunks: list[list[list[str]]] = []  # chunk -> lines -> words (new words only)
    sizes: list[int] = []
    for unit in units:
        if chunks and sizes[-1] + len(unit) <= MAX_NEW_TOKENS:
            chunks[-1].append(unit)
            sizes[-1] += len(unit)
        else:
            chunks.append([unit])
            sizes.append(len(unit))
    if len(chunks) > 1 and sizes[-1] < MIN_CHUNK_TOKENS and sizes[-2] + sizes[-1] <= MAX_NEW_TOKENS:
        chunks[-2].extend(chunks.pop())
        sizes[-2] += sizes.pop()
    location = _location(section)
    drafts: list[PassageDraft] = []
    previous: list[str] = []
    for lines in chunks:
        overlap = previous[-OVERLAP_TOKENS:] if previous else []
        rows = ([overlap] if overlap else []) + lines
        words = [w for row in rows for w in row]
        drafts.append(PassageDraft("\n".join(" ".join(r) for r in rows), location, len(words),
                                   len(overlap)))
        previous = words
    return drafts


def chunk_sections(sections: list[Section]) -> list[PassageDraft]:
    return [d for s in sections for d in chunk_section(s)]


@dataclass(frozen=True)
class CandidateFilters:
    """Exact-match filters, combined with AND (6.3)."""
    category: DocCategory | None = None
    industry: str | None = None
    technology: str | None = None
def query_words(query: str) -> list[str]:
    """Lower-case alphanumeric words of a query, without duplicates, in order."""
    return list(dict.fromkeys(re.findall(r"[A-Za-z0-9]+", query.lower())))
# Repository ---------------------------------------------------------------------------------------
class KnowledgeRepository(Protocol):
    def find_by_hash(self, content_hash: str) -> KnowledgeDocument | None:
        """A document that is not FAILED with this hash."""

    def get(self, doc_id: UUID) -> KnowledgeDocument | None: ...

    def list_all(self) -> list[KnowledgeDocument]: ...

    def add_document_with_passages(self, doc: KnowledgeDocument, passages: list[Passage]) -> None:
        """One transaction. Raises ``HashConflict``."""

    def add_failed(self, doc: KnowledgeDocument) -> None: ...

    def replace_passages(self, doc_id: UUID, content_hash: str,
                         passages: list[Passage]) -> KnowledgeDocument | None:
        """One transaction: delete the old Passages, insert the new ones, ``version + 1``, new hash,
        clear ``failure_reason``. None if the document is gone. Raises ``HashConflict``."""

    def set_failure_reason(self, doc_id: UUID, reason: str | None) -> None: ...

    def set_status(self, doc_id: UUID, status: DocStatus) -> KnowledgeDocument | None: ...

    def delete(self, doc_id: UUID) -> bool:
        """Removes the document and its Passages in one transaction."""

    def passages_for(self, doc_id: UUID) -> list[Passage]: ...
    def get_passage(self, passage_id: UUID) -> Passage | None: ...
    def vector_candidates(self, embedding: list[float], filters: "CandidateFilters",
                          limit: int) -> list[tuple[Passage, KnowledgeDocument]]:
        """Passages of ACTIVE documents matching ``filters``, nearest (cosine) first."""
    def text_candidates(self, query: str, filters: "CandidateFilters",
                        limit: int) -> list[tuple[Passage, KnowledgeDocument]]:
        """Passages of ACTIVE documents matching ``filters`` and any word of ``query``, best first."""


def _clean(value: str | None) -> str | None:
    value = (value or "").strip()
    return value or None


# Ingestor -----------------------------------------------------------------------------------------
class KnowledgeIngestor:
    def __init__(self, repo: KnowledgeRepository, parser: KnowledgeParser,
                 embedder: EmbeddingProvider) -> None:
        self.repo, self.parser, self.embedder = repo, parser, embedder

    # reads
    def get_document(self, doc_id: UUID) -> KnowledgeDocument:
        doc = self.repo.get(doc_id)
        if doc is None:
            raise DocumentNotFound()
        return doc

    def list_documents(self) -> list[KnowledgeDocument]:
        return self.repo.list_all()

    # ingest (5.1 to 5.5)
    def ingest(self, file: StoredFile, category: DocCategory | str, meta: DocMeta | None = None
               ) -> IngestResult:
        """Raises ``InvalidCategory`` and ``FileTooLarge`` (nothing is stored), ``ConfigurationError``.
        Any other failure is stored as a FAILED document with its reason and returned (5.4)."""
        try:
            category = DocCategory(category)
        except ValueError:
            raise InvalidCategory(category) from None
        self._check_ready(file)
        content_hash = hashlib.sha256(file.data).hexdigest()
        existing = self.repo.find_by_hash(content_hash)
        if existing is not None:
            return IngestResult(existing, duplicate=True)
        meta = meta or DocMeta()
        doc = KnowledgeDocument(
            uuid4(), file.name, category, _clean(meta.industry), _clean(meta.technology),
            _clean(meta.owner), meta.effective_date, DocStatus.ACTIVE, content_hash)
        try:
            passages, unreadable = self._build_passages(doc.id, file)
        except IngestionFailed as exc:
            failed = replace(doc, status=DocStatus.FAILED, failure_reason=exc.reason)
            self.repo.add_failed(failed)
            return IngestResult(failed)
        try:
            self.repo.add_document_with_passages(doc, passages)
        except HashConflict:  # another request stored the same content first (5.5)
            existing = self.repo.find_by_hash(content_hash)
            if existing is None:
                raise
            return IngestResult(existing, duplicate=True)
        return IngestResult(doc, unreadable_pages=unreadable)

    # replace (5.7)
    def replace_version(self, doc_id: UUID, file: StoredFile) -> IngestResult:
        """Raises ``DocumentNotFound``, ``InvalidOperation``, ``DuplicateDocument``, ``FileTooLarge``,
        ``IngestionFailed`` (the old version stays as it was; only ``failure_reason`` is set)."""
        doc = self.get_document(doc_id)
        if doc.status is DocStatus.FAILED:
            raise InvalidOperation("A failed document cannot be replaced. Delete it and ingest again.")
        self._check_ready(file)
        content_hash = hashlib.sha256(file.data).hexdigest()
        if content_hash == doc.content_hash:
            return IngestResult(doc, duplicate=True)
        other = self.repo.find_by_hash(content_hash)
        if other is not None:
            raise DuplicateDocument(other)
        try:
            passages, unreadable = self._build_passages(doc.id, file)
        except IngestionFailed as exc:
            self.repo.set_failure_reason(doc.id, exc.reason)
            raise IngestionFailed(exc.reason, replace(doc, failure_reason=exc.reason)) from None
        try:
            updated = self.repo.replace_passages(doc.id, content_hash, passages)
        except HashConflict:
            other = self.repo.find_by_hash(content_hash)
            if other is None:
                raise
            raise DuplicateDocument(other) from None
        if updated is None:
            raise DocumentNotFound()
        return IngestResult(updated, unreadable_pages=unreadable)

    # delete and status (5.6, 5.8)
    def delete(self, doc_id: UUID) -> KnowledgeDocument:
        doc = self.get_document(doc_id)
        if not self.repo.delete(doc_id):
            raise DocumentNotFound()
        return doc

    def set_status(self, doc_id: UUID, status: DocStatus | str) -> KnowledgeDocument:
        try:
            status = DocStatus(status)
        except ValueError:
            raise InvalidStatus() from None
        if status not in SETTABLE_STATUSES:
            raise InvalidStatus()
        doc = self.get_document(doc_id)
        if doc.status is DocStatus.FAILED:
            raise InvalidOperation("A failed document cannot change status.")
        updated = self.repo.set_status(doc_id, status)
        if updated is None:
            raise DocumentNotFound()
        return updated

    # internals
    def _check_ready(self, file: StoredFile) -> None:
        if len(file.data) > MAX_UPLOAD_BYTES:
            raise FileTooLarge()
        if getattr(self.embedder, "dimensions", EMBEDDING_DIMENSIONS) != EMBEDDING_DIMENSIONS:
            raise ConfigurationError(
                f"The embedding provider returns {self.embedder.dimensions} dimensions; "
                f"the schema needs {EMBEDDING_DIMENSIONS}.")

    def _build_passages(self, doc_id: UUID, file: StoredFile) -> tuple[list[Passage], list[int]]:
        """Parse, chunk and embed before any transaction opens. Raises ``IngestionFailed``."""
        try:
            parsed = self.parser.parse(file)
            drafts = chunk_sections(build_outline(parsed, uuid4()))
            if not drafts:
                raise NoReadableContent(parsed.unreadable_pages)
            vectors: list[list[float]] = []
            for i in range(0, len(drafts), EMBED_BATCH_SIZE):
                batch = [d.text for d in drafts[i:i + EMBED_BATCH_SIZE]]
                out = self.embedder.embed(batch, task="document")
                if len(out) != len(batch) or any(len(v) != EMBEDDING_DIMENSIONS for v in out):
                    raise ConfigurationError(
                        f"The embedding provider must return {EMBEDDING_DIMENSIONS}-dimension vectors.")
                vectors.extend(out)
        except ConfigurationError:
            raise
        except UploadError as exc:
            raise IngestionFailed(str(exc)) from None
        except ProviderError:
            raise IngestionFailed(
                "The embedding service failed. Try again later.") from None
        except Exception as exc:  # noqa: BLE001 - recorded as the failure reason, no message leaked
            raise IngestionFailed(f"Ingestion failed: {type(exc).__name__}") from None
        passages = [Passage(uuid4(), doc_id, d.text, d.location, v) for d, v in zip(drafts, vectors)]
        return passages, list(parsed.unreadable_pages)


def build_knowledge_ingestor(settings: Settings) -> KnowledgeIngestor:
    """Real collaborators. Nothing connects until the first call (Document AI and Vertex are lazy)."""
    from app.infrastructure.documentai import LazyPdfExtractor
    from app.infrastructure.providers import build_embedding_provider
    from app.infrastructure.repositories import PostgresKnowledgeRepository
    from app.services.rfp_parser import RFPParser

    return KnowledgeIngestor(
        PostgresKnowledgeRepository(settings.database_url),
        KnowledgeParser(RFPParser(LazyPdfExtractor(settings))),
        build_embedding_provider(settings))
