"""Draft_Response model and repository interface (Req 7, 9). Shared by generation and review."""
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Protocol
from uuid import UUID


class DraftStatus(StrEnum):
    DRAFT = "DRAFT"
    IN_REVIEW = "IN_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


class Confidence(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class ComplianceStatus(StrEnum):
    COMPLIANT = "COMPLIANT"
    PARTIAL = "PARTIAL"
    NON_COMPLIANT = "NON_COMPLIANT"
    NOT_ASSESSED = "NOT_ASSESSED"


@dataclass(frozen=True)
class DraftResponse:
    """``text`` is the text of the current version ("" while FAILED). ``citation_ids`` are Passage ids."""
    id: UUID
    requirement_id: UUID
    status: DraftStatus
    current_version_id: UUID | None
    confidence: Confidence | None
    suggested_compliance: ComplianceStatus = ComplianceStatus.NOT_ASSESSED
    unsupported_claims: tuple[str, ...] = ()
    needs_review: bool = False
    rating: str | None = None
    text: str = ""
    citation_ids: tuple[UUID, ...] = field(default=())


@dataclass(frozen=True)
class DraftVersion:
    id: UUID
    draft_id: UUID
    text: str
    author_id: UUID | None
    created_at: datetime
    model_id: str | None = None
    edit_distance: float | None = None


@dataclass(frozen=True)
class Citation:
    """``document_id`` is kept after the Passage or its document is deleted (Req 8.3)."""
    id: UUID
    draft_id: UUID
    passage_id: UUID
    document_id: UUID | None


@dataclass(frozen=True)
class Comment:
    id: UUID
    draft_id: UUID
    author_id: UUID
    text: str
    created_at: datetime


@dataclass(frozen=True)
class QualityRecord:
    """Raw per-draft data for the quality report (Req 15.3). ``edited`` is True when any version
    has a recorded edit distance above 0."""
    draft_id: UUID
    status: DraftStatus
    confidence: Confidence | None
    rating: str | None
    edited: bool


class VersionConflict(Exception):
    """The draft's current version is not the one the caller expected (HTTP 409)."""
    def __init__(self, latest_version_id: UUID | None) -> None:
        super().__init__("the draft was changed by someone else")
        self.latest_version_id = latest_version_id


class DraftRepository(Protocol):
    def get(self, draft_id: UUID) -> DraftResponse | None: ...

    def get_for_requirement(self, requirement_id: UUID) -> DraftResponse | None: ...

    def list_versions(self, draft_id: UUID) -> list[DraftVersion]:
        """Oldest first."""

    def save(self, draft: DraftResponse, version: DraftVersion | None) -> None:
        """Insert or update the draft and its citations (``draft.citation_ids``) in one
        transaction. A ``version`` is appended and must be the draft's ``current_version_id``.
        Earlier versions are never changed."""
    def save_checked(self, draft: DraftResponse, version: DraftVersion | None,
                     expected_version_id: UUID | None) -> None:
        """Like ``save``, but raises ``VersionConflict`` unless the stored draft's
        ``current_version_id`` equals ``expected_version_id`` (optimistic lock, checked and
        written in one transaction)."""
    def set_rating(self, draft_id: UUID, rating: str) -> None:
        """Change only ``rating`` ("helpful" or "not_helpful"); does not touch versions."""

    def quality_records(self) -> list[QualityRecord]:
        """One record per draft, for the quality report."""

    def list_citations(self, draft_id: UUID) -> list[Citation]: ...
    def get_citation(self, citation_id: UUID) -> Citation | None: ...
    def add_comment(self, comment: Comment) -> None: ...
    def list_comments(self, draft_id: UUID) -> list[Comment]:
        """Oldest first."""
