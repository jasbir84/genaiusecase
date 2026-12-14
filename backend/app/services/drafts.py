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


class DraftRepository(Protocol):
    def get(self, draft_id: UUID) -> DraftResponse | None: ...

    def get_for_requirement(self, requirement_id: UUID) -> DraftResponse | None: ...

    def list_versions(self, draft_id: UUID) -> list[DraftVersion]:
        """Oldest first."""

    def save(self, draft: DraftResponse, version: DraftVersion | None) -> None:
        """Insert or update the draft and its citations (``draft.citation_ids``) in one
        transaction. A ``version`` is appended and must be the draft's ``current_version_id``.
        Earlier versions are never changed."""
