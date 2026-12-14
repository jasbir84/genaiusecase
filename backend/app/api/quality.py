"""Quality feedback routes (Req 15)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import get_audit_service, require_action
from app.api.drafts import _member_check
from app.services.access_control import Action, User
from app.services.audit import AuditService
from app.services.quality import (
    MAX_EVALUATION_ITEMS, EvalItem, PermissionDenied, QualityError, QualityService,
)
from app.services.response_generator import DraftNotFound

router = APIRouter()
Editor = Annotated[User, Depends(require_action(Action.EDIT_DRAFT))]
ReportViewer = Annotated[User, Depends(require_action(Action.VIEW_QUALITY_REPORT))]


def get_quality(request: Request) -> QualityService:
    return request.app.state.quality_service


Quality = Annotated[QualityService, Depends(get_quality)]


class RatingIn(BaseModel):
    rating: str


class EvalItemIn(BaseModel):
    requirement_text: str = Field(min_length=1)
    reference_answer: str = Field(min_length=1)
    source_passage_id: UUID


class EvaluationIn(BaseModel):
    items: list[EvalItemIn] = Field(min_length=1, max_length=MAX_EVALUATION_ITEMS)


def _run(fn):
    try:
        return fn()
    except DraftNotFound:
        raise HTTPException(404, "Draft not found") from None
    except PermissionDenied:
        raise HTTPException(403, "You do not have permission to perform this action") from None
    except QualityError as exc:
        raise HTTPException(422, str(exc)) from None


@router.post("/drafts/{draft_id}/rating")
def rate_draft(draft_id: UUID, body: RatingIn, user: Editor, request: Request, quality: Quality,
               audit: Annotated[AuditService, Depends(get_audit_service)]):
    """Save a helpful or not helpful rating with the draft (15.1)."""
    try:
        project_id = quality.project_of_draft(draft_id)
    except DraftNotFound:
        raise HTTPException(404, "Draft not found") from None
    _member_check(request, user, project_id, audit)
    return {"draft_id": str(draft_id), "rating": _run(lambda: quality.rate(user, draft_id, body.rating))}


@router.get("/quality")
def quality_report(user: ReportViewer, quality: Quality):
    """Helpful rate, unedited approval rate and confidence distribution (15.3)."""
    return _run(lambda: quality.report(user))


@router.post("/quality/evaluations")
def run_evaluation(body: EvaluationIn, user: ReportViewer, quality: Quality):
    """Answer the reference Requirements and report retrieval and answer quality (15.4).
    No draft is saved."""
    items = [EvalItem(i.requirement_text, i.reference_answer, i.source_passage_id)
             for i in body.items]
    return _run(lambda: quality.evaluate(user, items))
