"""Draft review workflow and citations (Req 8, 9), Properties 16 to 18.
Status machine (``ALLOWED``): DRAFT -> IN_REVIEW -> APPROVED | REJECTED. Editing or restoring an
APPROVED or REJECTED draft returns it to DRAFT (9.5); editing an IN_REVIEW draft leaves it IN_REVIEW.
A FAILED draft has no text and no allowed transition. Approve and reject need the Reviewer or
Administrator role.
Every edit and restore appends a ``DraftVersion``; earlier versions are never changed, so a restore
appends a copy of the old text (Property 16). Writes go through ``save_checked`` with the version the
caller saw, and a mismatch raises ``VersionConflict`` (HTTP 409).
A Citation is stale when its source document is deleted or not ACTIVE; this is computed at read time
(Property 18). Removing a Citation sets ``needs_review`` (8.4).
"""
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from typing import Callable
from uuid import UUID, uuid4

from app.services.access_control import Action, User, can_access_document, is_permitted
from app.services.audit import AuditService
from app.services.drafts import (
    Citation, Comment, DraftRepository, DraftResponse, DraftStatus, DraftVersion, VersionConflict,
)
from app.services.knowledge import DocStatus, KnowledgeDocument, KnowledgeRepository, Passage
from app.services.quality import normalized_edit_distance
from app.services.requirements import Requirement, RequirementRepository
from app.services.response_generator import DraftError, DraftNotFound

DRAFT_EDITED = "DRAFT_EDITED"
DRAFT_RESTORED = "DRAFT_RESTORED"
DRAFT_SUBMITTED = "DRAFT_SUBMITTED"
DRAFT_APPROVED = "DRAFT_APPROVED"
DRAFT_REJECTED = "DRAFT_REJECTED"
DRAFT_COMMENTED = "DRAFT_COMMENTED"
CITATION_REMOVED = "CITATION_REMOVED"

ALLOWED: dict[DraftStatus, frozenset[DraftStatus]] = {
    DraftStatus.DRAFT: frozenset({DraftStatus.IN_REVIEW}),
    DraftStatus.IN_REVIEW: frozenset({DraftStatus.APPROVED, DraftStatus.REJECTED}),
    DraftStatus.APPROVED: frozenset({DraftStatus.DRAFT}),
    DraftStatus.REJECTED: frozenset({DraftStatus.DRAFT}),
    DraftStatus.FAILED: frozenset(),
}


class InvalidTransition(ValueError):
    """``str(exc)`` is shown to the user (HTTP 409)."""


class PermissionDenied(Exception):
    pass


class CitationNotFound(Exception):
    pass


def status_after_edit(status: DraftStatus) -> DraftStatus:
    return DraftStatus.DRAFT if status in (DraftStatus.APPROVED, DraftStatus.REJECTED) else status


def is_stale(document_statuses: list[DocStatus | None]) -> bool:
    """One entry per Citation: the status of its document, or None when it is deleted."""
    return any(s is None or s is not DocStatus.ACTIVE for s in document_statuses)


@dataclass(frozen=True)
class DraftView:
    draft: DraftResponse
    project_id: UUID
    citations: list[Citation]
    comments: list[Comment]
    stale_citation: bool


@dataclass(frozen=True)
class CitationView:
    citation: Citation
    project_id: UUID
    passage: Passage | None  # None: deleted, replaced, or hidden by the access rule
    document: KnowledgeDocument | None  # None: deleted
    effective_date: date | None
    stale: bool


class ReviewService:
    def __init__(self, drafts: DraftRepository, requirements: RequirementRepository,
                 knowledge: KnowledgeRepository, audit: AuditService,
                 access: Callable[[User], bool] = can_access_document) -> None:
        self.drafts, self.requirements, self.knowledge = drafts, requirements, knowledge
        self.audit, self.access = audit, access

    # -- helpers ------------------------------------------------------------------------------
    def _draft(self, draft_id: UUID) -> tuple[DraftResponse, Requirement]:
        draft = self.drafts.get(draft_id)
        req = None if draft is None else self.requirements.get(draft.requirement_id)
        if draft is None or req is None:
            raise DraftNotFound(str(draft_id))
        return draft, req

    def _doc_status(self, citation: Citation) -> DocStatus | None:
        doc = None if citation.document_id is None else self.knowledge.get(citation.document_id)
        return None if doc is None else doc.status

    def _write(self, draft: DraftResponse, version: DraftVersion | None,
               expected: UUID | None) -> None:
        self.drafts.save_checked(draft, version, expected)

    def _audit(self, user: User, action: str, draft: DraftResponse, req: Requirement,
               **details) -> None:
        self.audit.record(user.id, action, ("draft", str(draft.id)),
                          {"requirement_id": str(req.id), **details}, project_id=req.project_id)

    def project_of_draft(self, draft_id: UUID) -> UUID:
        return self._draft(draft_id)[1].project_id

    def _transition(self, draft: DraftResponse, new: DraftStatus) -> None:
        if new not in ALLOWED[draft.status]:
            raise InvalidTransition(f"A {draft.status.value} draft cannot become {new.value}")

    # -- read ---------------------------------------------------------------------------------
    def get(self, draft_id: UUID) -> DraftView:
        draft, req = self._draft(draft_id)
        cites = self.drafts.list_citations(draft_id)
        return DraftView(draft, req.project_id, cites, self.drafts.list_comments(draft_id),
                         is_stale([self._doc_status(c) for c in cites]))

    def versions(self, draft_id: UUID) -> list[DraftVersion]:
        self._draft(draft_id)
        return self.drafts.list_versions(draft_id)

    def citation_detail(self, user: User, citation_id: UUID) -> CitationView:
        citation = self.drafts.get_citation(citation_id)
        if citation is None:
            raise CitationNotFound(str(citation_id))
        _, req = self._draft(citation.draft_id)
        doc = None if citation.document_id is None else self.knowledge.get(citation.document_id)
        passage = self.knowledge.get_passage(citation.passage_id) if self.access(user) else None
        return CitationView(citation, req.project_id, passage, doc,
                            None if doc is None else doc.effective_date,
                            is_stale([None if doc is None else doc.status]))

    # -- edit and restore (9.1, 9.5, 9.6) -----------------------------------------------------
    def _new_version(self, user: User, draft: DraftResponse, req: Requirement, text: str,
                     expected: UUID | None, action: str, **details) -> DraftResponse:
        if draft.status is DraftStatus.FAILED:
            raise DraftError("A failed draft has no text to change; retry the generation")
        version = DraftVersion(uuid4(), draft.id, text, user.id, datetime.now(UTC),
                               edit_distance=normalized_edit_distance(draft.text, text))
        new = replace(draft, current_version_id=version.id, text=text,
                      status=status_after_edit(draft.status))
        self._write(new, version, draft.current_version_id if expected is None else expected)
        self._audit(user, action, draft, req, version_id=str(version.id),
                    status=new.status.value, **details)
        return new

    def edit(self, user: User, draft_id: UUID, text: str,
             expected_version_id: UUID | None = None) -> DraftResponse:
        if not is_permitted(user.role, Action.EDIT_DRAFT):
            raise PermissionDenied()
        if not text.strip():
            raise DraftError("The response text must not be empty")
        draft, req = self._draft(draft_id)
        return self._new_version(user, draft, req, text, expected_version_id, DRAFT_EDITED)

    def restore(self, user: User, draft_id: UUID, version_id: UUID,
                expected_version_id: UUID | None = None) -> DraftResponse:
        if not is_permitted(user.role, Action.EDIT_DRAFT):
            raise PermissionDenied()
        draft, req = self._draft(draft_id)
        old = next((v for v in self.drafts.list_versions(draft_id) if v.id == version_id), None)
        if old is None:
            raise DraftError("That version does not belong to this draft")
        return self._new_version(user, draft, req, old.text, expected_version_id, DRAFT_RESTORED,
                                 restored_version_id=str(old.id))

    # -- status (9.2, 9.4) --------------------------------------------------------------------
    def _set_status(self, user: User, draft_id: UUID, new: DraftStatus, action: Action,
                    audit_action: str, expected: UUID | None, **changes) -> DraftResponse:
        if not is_permitted(user.role, action):
            raise PermissionDenied()
        draft, req = self._draft(draft_id)
        self._transition(draft, new)
        updated = replace(draft, status=new, **changes)
        self._write(updated, None, draft.current_version_id if expected is None else expected)
        self._audit(user, audit_action, draft, req, from_status=draft.status.value,
                    to_status=new.value, version_id=str(draft.current_version_id))
        return updated

    def submit(self, user: User, draft_id: UUID, expected: UUID | None = None) -> DraftResponse:
        return self._set_status(user, draft_id, DraftStatus.IN_REVIEW, Action.EDIT_DRAFT,
                                DRAFT_SUBMITTED, expected)

    def approve(self, user: User, draft_id: UUID, expected: UUID | None = None) -> DraftResponse:
        """Recorded in the Audit_Log (9.4). Approving clears ``needs_review``: the Reviewer has
        looked at the draft."""
        return self._set_status(user, draft_id, DraftStatus.APPROVED, Action.APPROVE_DRAFT,
                                DRAFT_APPROVED, expected, needs_review=False)

    def reject(self, user: User, draft_id: UUID, expected: UUID | None = None) -> DraftResponse:
        return self._set_status(user, draft_id, DraftStatus.REJECTED, Action.REJECT_DRAFT,
                                DRAFT_REJECTED, expected)

    # -- comments (9.3) -----------------------------------------------------------------------
    def comment(self, user: User, draft_id: UUID, text: str) -> Comment:
        if not is_permitted(user.role, Action.COMMENT_DRAFT):
            raise PermissionDenied()
        if not text.strip():
            raise DraftError("The comment must not be empty")
        draft, req = self._draft(draft_id)
        c = Comment(uuid4(), draft_id, user.id, text.strip(), datetime.now(UTC))
        self.drafts.add_comment(c)
        self._audit(user, DRAFT_COMMENTED, draft, req, comment_id=str(c.id))
        return c

    # -- citations (8.4) ----------------------------------------------------------------------
    def remove_citation(self, user: User, draft_id: UUID, citation_id: UUID) -> DraftResponse:
        if not is_permitted(user.role, Action.EDIT_DRAFT):
            raise PermissionDenied()
        draft, req = self._draft(draft_id)
        citation = next((c for c in self.drafts.list_citations(draft_id) if c.id == citation_id),
                        None)
        if citation is None:
            raise CitationNotFound(str(citation_id))
        new = replace(draft, needs_review=True,
                      citation_ids=tuple(p for p in draft.citation_ids if p != citation.passage_id))
        self._write(new, None, draft.current_version_id)
        self._audit(user, CITATION_REMOVED, draft, req, citation_id=str(citation_id),
                    passage_id=str(citation.passage_id))
        return new
