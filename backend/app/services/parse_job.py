"""The ``parse`` job: read the stored RFP file, parse it, store the section outline (Req 2.2, 2.3, 2.5).

One job parses one file (one item). ``rfp_files.parse_status`` moves PENDING, PARSING, then PARSED
or FAILED, which is what the UI shows (2.5). Storing the outline replaces any earlier outline of the
file, so a repeated delivery or a resume after a crash leaves one outline (handlers must be
idempotent, see jobs.py). A failure marks the file FAILED with the reason, then re-raises so the job
is FAILED too and can be resumed.
"""
from collections.abc import Callable
from typing import Any, Protocol
from uuid import UUID

from app.config import Settings
from app.infrastructure.object_store import ObjectStore
from app.services.projects import FAILED, PARSED, PARSING, ProjectRepository
from app.services.rfp_parser import RFPParser, Section, StoredFile, build_outline
from app.services.uploads import UploadError


class SectionRepository(Protocol):
    def replace_for_file(self, file_id: UUID, sections: list[Section]) -> None: ...
    def list_for_file(self, file_id: UUID) -> list[Section]: ...


class RfpParseHandler:
    def __init__(self, files: ProjectRepository, store: ObjectStore, parser: RFPParser,
                 sections: SectionRepository,
                 on_parsed: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.files, self.store, self.parser, self.sections = files, store, parser, sections
        # Called with the job payload once the file is PARSED. Extraction (3.1) hooks in here.
        # If it raises, the parse job fails and a resume parses again (idempotent) and retries it.
        self.on_parsed = on_parsed

    def total(self, payload: dict[str, Any]) -> int:
        return 1

    def process_item(self, index: int, payload: dict[str, Any]) -> None:
        file_id = UUID(payload["file_id"])
        record = self.files.get_file(file_id)
        if record is None:
            raise LookupError(f"RFP file {file_id} not found")
        self.files.set_parse_state(file_id, PARSING, None)
        try:
            doc = self.parser.parse(StoredFile(record.name, self.store.get(record.storage_key)))
            self.sections.replace_for_file(file_id, build_outline(doc, file_id))
        except UploadError as exc:  # message is written for the user
            self.files.set_parse_state(file_id, FAILED, str(exc))
            raise
        except Exception as exc:  # noqa: BLE001
            self.files.set_parse_state(file_id, FAILED, f"Parsing failed: {type(exc).__name__}")
            raise
        self.files.set_parse_state(file_id, PARSED, None, tuple(doc.unreadable_pages))
        if self.on_parsed is not None:
            self.on_parsed(payload)


def build_parse_handler(settings: Settings) -> RfpParseHandler:
    """Real collaborators. Nothing connects until the handler runs (the Document AI client is lazy)."""
    from app.infrastructure.documentai import LazyPdfExtractor
    from app.infrastructure.object_store import build_object_store
    from app.infrastructure.repositories import PostgresProjectRepository, PostgresSectionRepository

    class _LazyStore:  # the bucket setting is only checked when a file is read
        _store = None

        def get(self, key: str) -> bytes:
            if self._store is None:
                self._store = build_object_store(settings)
            return self._store.get(key)

    return RfpParseHandler(
        PostgresProjectRepository(settings.database_url), _LazyStore(),  # type: ignore[arg-type]
        RFPParser(LazyPdfExtractor(settings)), PostgresSectionRepository(settings.database_url))
