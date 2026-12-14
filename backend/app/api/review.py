"""Draft review and citation routes (Req 8, 9)."""
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, get_audit_service, require_action
from app.api.drafts import DraftOut, _member_check
from app.services.access_control import Action, User
from app.services.audit import AuditService
from app.services.drafts import VersionConflict
from app.services.response_generator import DraftError, DraftNotFound
from app.services.review import (
    CitationNotFound, DraftView, InvalidTransition, PermissionDenied, ReviewService,
)

router = APIRouter()
Editor = Annotated[User, Depends(require_action(Action.EDIT_DRAFT))]
Commenter = Annotated[User, Depends(require_action(Action.COMMENT_DRAFT))]
Approver = Annotated[User, Depends(require_action(Action.APPROVE_DRAFT))]
Rejecter = Annotated[User, Depends(require_action(Action.REJECT_DRAFT))]
Audit = Annotated[AuditService, Depends(get_audit_service)]


def get_review(request: Request) -> ReviewService:
    return request.app.state.review_service


Review = Annotated[ReviewService, Depends(get_review)]


class CitationOut(BaseModel):
    id: UUID
    passage_id: UUID
    document_id: UUID | None


class CommentOut(BaseModel):
    id: UUID
    author_id: UUID
    author_name: str | None
    text: str
    created_at: datetime


class VersionOut(BaseModel):
    id: UUID
    text: str
    author_id: UUID | None
    created_at: datetime
    model_id: str | None


class DraftDetailOut(DraftOut):
    current_version_id: UUID | None
    citations: list[CitationOut]
    comments: list[CommentOut]
    stale_citation: bool  # a cited document is deleted or not ACTIVE (8.3)


class EditIn(BaseModel):
    text: str = Field(min_length=1)
    expected_version_id: UUID  # the version the editor started from (optimistic lock)


class RestoreIn(BaseModel):
    version_id: UUID
    expected_version_id: UUID


class StatusIn(BaseModel):
    expected_version_id: UUID | None = None


class CommentIn(BaseModel):
    text: str = Field(min_length=1)


class SourceDocumentOut(BaseModel):
    id: UUID
    name: str
    status: str


class CitationDetailOut(BaseModel):
    id: UUID
    draft_id: UUID
    passage_id: UUID
    passage_text: str | None
    passage_location: str | None
    source_document: SourceDocumentOut | None  # null when the document was deleted
    effective_date: date | None
    stale_citation: bool
    message: str | None


def _comment_out(request: Request, view_comment) -> CommentOut:
    author = request.app.state.user_repository.get_by_id(view_comment.author_id)
    return CommentOut(id=view_comment.id, author_id=view_comment.author_id,
                      author_name=author.name if author else None, text=view_comment.text,
                      created_at=view_comment.created_at)


def _detail(request: Request, v: DraftView) -> DraftDetailOut:
    base = DraftOut.of(v.draft)
    return DraftDetailOut(
        **base.model_dump(), current_version_id=v.draft.current_version_id,
        citations=[CitationOut(id=c.id, passage_id=c.passage_id, document_id=c.document_id)
                   for c in v.citations],
        comments=[_comment_out(request, c) for c in v.comments], stale_citation=v.stale_citation)


def _guarded(request: Request, user: User, audit: AuditService, review: ReviewService,
             draft_id: UUID) -> None:
    try:
        project_id = review.project_of_draft(draft_id)
    except DraftNotFound:
        raise HTTPException(404, "Draft not found") from None
    _member_check(request, user, project_id, audit)


def _run(fn):
    try:
        return fn()
    except DraftNotFound:
        raise HTTPException(404, "Draft not found") from None
    except CitationNotFound:
        raise HTTPException(404, "Citation not found") from None
    except PermissionDenied:
        raise HTTPException(403, "You do not have permission to perform this action") from None
    except InvalidTransition as exc:
        raise HTTPException(409, str(exc)) from None
    except DraftError as exc:
        raise HTTPException(422, str(exc)) from None


def _run_locked(fn):
    """HTTP 409 with the latest version id when the draft changed meanwhile."""
    try:
        return _run(fn)
    except VersionConflict as exc:
        raise HTTPException(409, {
            "message": "The draft was changed by someone else. Reload and try again.",
            "latest_version_id": str(exc.latest_version_id) if exc.latest_version_id else None,
        }) from None


@router.get("/drafts/{draft_id}", response_model=DraftDetailOut)
def get_draft(draft_id: UUID, user: CurrentUser, request: Request, review: Review, audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    return _detail(request, _run(lambda: review.get(draft_id)))


@router.get("/drafts/{draft_id}/versions", response_model=list[VersionOut])
def list_versions(draft_id: UUID, user: CurrentUser, request: Request, review: Review,
                  audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    return [VersionOut(id=v.id, text=v.text, author_id=v.author_id, created_at=v.created_at,
                       model_id=v.model_id) for v in _run(lambda: review.versions(draft_id))]


def _status_response(request: Request, review: ReviewService, draft_id: UUID) -> DraftDetailOut:
    return _detail(request, review.get(draft_id))


@router.patch("/drafts/{draft_id}", response_model=DraftDetailOut)
def edit_draft(draft_id: UUID, body: EditIn, user: Editor, request: Request, review: Review,
               audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    _run_locked(lambda: review.edit(user, draft_id, body.text, body.expected_version_id))
    return _status_response(request, review, draft_id)


@router.post("/drafts/{draft_id}/restore", response_model=DraftDetailOut)
def restore_draft(draft_id: UUID, body: RestoreIn, user: Editor, request: Request,
                  review: Review, audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    _run_locked(lambda: review.restore(user, draft_id, body.version_id, body.expected_version_id))
    return _status_response(request, review, draft_id)


@router.post("/drafts/{draft_id}/submit", response_model=DraftDetailOut)
def submit_draft(draft_id: UUID, body: StatusIn, user: Editor, request: Request, review: Review,
                 audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    _run_locked(lambda: review.submit(user, draft_id, body.expected_version_id))
    return _status_response(request, review, draft_id)


@router.post("/drafts/{draft_id}/approve", response_model=DraftDetailOut)
def approve_draft(draft_id: UUID, body: StatusIn, user: Approver, request: Request,
                  review: Review, audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    _run_locked(lambda: review.approve(user, draft_id, body.expected_version_id))
    return _status_response(request, review, draft_id)


@router.post("/drafts/{draft_id}/reject", response_model=DraftDetailOut)
def reject_draft(draft_id: UUID, body: StatusIn, user: Rejecter, request: Request,
                 review: Review, audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    _run_locked(lambda: review.reject(user, draft_id, body.expected_version_id))
    return _status_response(request, review, draft_id)


@router.post("/drafts/{draft_id}/comments", response_model=CommentOut, status_code=201)
def add_comment(draft_id: UUID, body: CommentIn, user: Commenter, request: Request,
                review: Review, audit: Audit):
    _guarded(request, user, audit, review, draft_id)
    return _comment_out(request, _run(lambda: review.comment(user, draft_id, body.text)))


@router.delete("/drafts/{draft_id}/citations/{citation_id}", response_model=DraftDetailOut)
def remove_citation(draft_id: UUID, citation_id: UUID, user: Editor, request: Request,
                    review: Review, audit: Audit):
    """Removes the Citation and flags the draft as needing review (8.4)."""
    _guarded(request, user, audit, review, draft_id)
    _run_locked(lambda: review.remove_citation(user, draft_id, citation_id))
    return _status_response(request, review, draft_id)


@router.get("/citations/{citation_id}", response_model=CitationDetailOut)
def get_citation(citation_id: UUID, user: CurrentUser, request: Request, review: Review,
                 audit: Audit):
    """The cited Passage, its source document and effective date (8.1, 8.2). The original file is
    not kept, so there is no download link; the document id and name identify it."""
    view = _run(lambda: review.citation_detail(user, citation_id))
    _member_check(request, user, view.project_id, audit)
    c, doc = view.citation, view.document
    message = None
    if doc is None:
        message = "The source document has been deleted."
    elif view.stale:
        message = f"The source document is {doc.status.value}."
    elif view.passage is None:
        message = "The cited passage is no longer available (the document was replaced)."
    return CitationDetailOut(
        id=c.id, draft_id=c.draft_id, passage_id=c.passage_id,
        passage_text=view.passage.text if view.passage else None,
        passage_location=view.passage.location if view.passage else None,
        source_document=None if doc is None else SourceDocumentOut(
            id=doc.id, name=doc.name, status=doc.status.value),
        effective_date=view.effective_date, stale_citation=view.stale, message=message)
