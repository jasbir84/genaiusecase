"""Draft generation routes (Req 7)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import _deny, get_audit_service, require_action, require_project_member
from app.services.access_control import Action, User, can_access_project
from app.services.audit import AuditService
from app.services.drafts import DraftResponse
from app.services.response_generator import (
    DraftError, DraftExists, DraftNotFound, GenerationFailed, GenOptions, Length,
    ResponseGenerator, Tone,
)

router = APIRouter()
Generator = Annotated[User, Depends(require_action(Action.GENERATE_DRAFT))]


def get_generator(request: Request) -> ResponseGenerator:
    return request.app.state.response_generator


Gen = Annotated[ResponseGenerator, Depends(get_generator)]


class GenOptionsIn(BaseModel):
    tone: Tone = Tone.FORMAL
    length: Length = Length.STANDARD

    def options(self) -> GenOptions:
        return GenOptions(self.tone, self.length)


class RefineIn(GenOptionsIn):
    instruction: str


class DraftOut(BaseModel):
    id: UUID
    requirement_id: UUID
    status: str
    text: str
    confidence: str | None
    suggested_compliance: str
    unsupported_claims: list[str]
    citation_passage_ids: list[UUID]
    needs_review: bool
    can_retry: bool  # a FAILED draft is retried with POST /requirements/{id}/draft (7.8)

    @classmethod
    def of(cls, d: DraftResponse) -> "DraftOut":
        return cls(
            id=d.id, requirement_id=d.requirement_id, status=d.status.value, text=d.text,
            confidence=d.confidence.value if d.confidence else None,
            suggested_compliance=d.suggested_compliance.value,
            unsupported_claims=list(d.unsupported_claims), citation_passage_ids=list(d.citation_ids),
            needs_review=d.needs_review, can_retry=d.status.value == "FAILED")


def _member_check(request: Request, user: User, project_id: UUID, audit: AuditService) -> None:
    members = request.app.state.project_repository.member_ids(project_id)
    if not can_access_project(user, members):
        _deny(audit, user, request, {"reason": "not a project member"}, project_id=project_id)


@router.post("/requirements/{requirement_id}/draft", response_model=DraftOut, status_code=201)
def generate_draft(requirement_id: UUID, body: GenOptionsIn, user: Generator, request: Request,
                   gen: Gen, audit: Annotated[AuditService, Depends(get_audit_service)]):
    """Generate the draft of one Requirement, or retry a FAILED one (7.1, 7.5, 7.8)."""
    req = request.app.state.requirement_repository.get(requirement_id)
    if req is None:
        raise HTTPException(404, "Requirement not found")
    _member_check(request, user, req.project_id, audit)
    try:
        return DraftOut.of(gen.generate(user, requirement_id, body.options()))
    except DraftExists:
        raise HTTPException(409, "The requirement already has a draft; refine it instead") from None
    except DraftNotFound:
        raise HTTPException(404, "Requirement not found") from None


@router.post("/projects/{project_id}/drafts/batch", status_code=202)
def generate_batch(project_id: UUID, body: GenOptionsIn, user: Generator,
                   _: Annotated[User, Depends(require_project_member)], request: Request,
                   gen: Gen):
    """Queue drafts for every Requirement that has none (7.6). Progress: ``GET /jobs/{id}``."""
    if request.app.state.project_repository.get_project(project_id) is None:
        raise HTTPException(404, "Project not found")
    job = gen.start_batch(user, project_id, body.options())
    return {"job_id": str(job.id), "status": job.status.value, "total": job.total}


@router.post("/drafts/{draft_id}/refine", response_model=DraftOut)
def refine_draft(draft_id: UUID, body: RefineIn, user: Generator, request: Request, gen: Gen,
                 audit: Annotated[AuditService, Depends(get_audit_service)]):
    """Revise a draft by instruction. The earlier version is kept (7.7)."""
    draft = request.app.state.draft_repository.get(draft_id)
    if draft is None:
        raise HTTPException(404, "Draft not found")
    req = request.app.state.requirement_repository.get(draft.requirement_id)
    if req is None:
        raise HTTPException(404, "Draft not found")
    _member_check(request, user, req.project_id, audit)
    try:
        return DraftOut.of(gen.refine(user, draft_id, body.instruction, body.options()))
    except DraftNotFound:
        raise HTTPException(404, "Draft not found") from None
    except DraftError as exc:
        raise HTTPException(422, str(exc)) from None
    except GenerationFailed:
        raise HTTPException(502, "The draft could not be revised; it is unchanged. Try again.") from None
