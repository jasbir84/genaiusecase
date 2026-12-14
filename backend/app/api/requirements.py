"""Requirement and RFP summary routes (Req 3, 4)."""
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app.api.deps import require_action, require_project_member
from app.services.access_control import Action, User
from app.services.jobs import JobStatus
from app.services.projects import ProjectNotFound
from app.services.requirements import (
    InvalidOperation, RequirementDetail, RequirementNotFound, RequirementService, RequirementType,
)
from app.services.summary import (
    NOT_FOUND, InvalidSummaryEdit, SummaryItem, SummaryNotFound, SummaryService,
)

router = APIRouter()


def existing_member(project_id: UUID, request: Request,
                    user: Annotated[User, Depends(require_project_member)]) -> User:
    if request.app.state.project_repository.get_project(project_id) is None:
        raise HTTPException(404, "Project not found")
    return user


Member = Annotated[User, Depends(existing_member)]
Editor = Annotated[User, Depends(require_action(Action.EDIT_REQUIREMENTS))]


def get_requirement_service(request: Request) -> RequirementService:
    return request.app.state.requirement_service


def get_summary_service(request: Request) -> SummaryService:
    return request.app.state.summary_service


Reqs = Annotated[RequirementService, Depends(get_requirement_service)]
Summ = Annotated[SummaryService, Depends(get_summary_service)]


class SourceOut(BaseModel):
    section_id: UUID | None
    section_title: str | None
    source_file: str | None
    page_or_sheet: str | None


class RequirementOut(BaseModel):
    id: UUID
    project_id: UUID
    text: str
    type: RequirementType
    mandatory: bool
    user_edited: bool
    needs_review: bool
    assignee_id: UUID | None
    compliance_status: str
    source: SourceOut
    original_text: str  # RFP wording shown beside the Requirement (3.5)

    @classmethod
    def of(cls, d: RequirementDetail) -> "RequirementOut":
        r, s = d.requirement, d.section
        return cls(
            id=r.id, project_id=r.project_id, text=r.text, type=r.type, mandatory=r.mandatory,
            user_edited=r.user_edited, needs_review=r.needs_review, assignee_id=r.assignee_id,
            compliance_status=r.compliance_status, original_text=d.original_text,
            source=SourceOut(section_id=r.section_id, section_title=s.title if s else None,
                             source_file=s.source_file if s else None,
                             page_or_sheet=s.page_or_sheet if s else None))


class RequirementIn(BaseModel):
    text: str = Field(min_length=1)
    type: RequirementType
    mandatory: bool


class RequirementPatch(BaseModel):
    text: str | None = None
    type: RequirementType | None = None
    mandatory: bool | None = None


class MergeIn(BaseModel):
    ids: list[UUID] = Field(min_length=2)
    text: str | None = None
    type: RequirementType | None = None
    mandatory: bool | None = None


class AssigneeIn(BaseModel):
    assignee_id: UUID | None = None  # null clears the assignee
class SplitIn(BaseModel):
    parts: list[str] = Field(min_length=2)


def _guard(fn):
    try:
        return fn()
    except (RequirementNotFound, ProjectNotFound):
        raise HTTPException(404, "Requirement not found") from None
    except InvalidOperation as exc:
        raise HTTPException(422, str(exc)) from None


@router.get("/projects/{project_id}/requirements", response_model=list[RequirementOut])
def list_requirements(project_id: UUID, _: Member, service: Reqs, assignee_id: UUID | None = None):
    """``assignee_id`` keeps only the Requirements assigned to that user (9.7)."""
    return [RequirementOut.of(d) for d in service.list_for_project(project_id, assignee_id)]


@router.post("/projects/{project_id}/requirements", response_model=RequirementOut, status_code=201)
def add_requirement(project_id: UUID, body: RequirementIn, user: Editor, _: Member, service: Reqs):
    req = _guard(lambda: service.add(user.id, project_id, body.text, body.type, body.mandatory))
    return RequirementOut.of(service.detail(project_id, req.id))


@router.post("/projects/{project_id}/requirements/merge", response_model=RequirementOut)
def merge_requirements(project_id: UUID, body: MergeIn, user: Editor, _: Member, service: Reqs):
    req = _guard(lambda: service.merge(user.id, project_id, body.ids, body.text, body.type,
                                       body.mandatory))
    return RequirementOut.of(service.detail(project_id, req.id))


@router.post("/projects/{project_id}/requirements/reextract", status_code=202)
def reextract(project_id: UUID, user: Editor, _: Member, service: Reqs, request: Request):
    """Queue a re-extraction. User-edited Requirements are kept as they are (3.7)."""
    if not any(f.parse_status == "PARSED"
               for f in request.app.state.project_repository.list_files(project_id)):
        raise HTTPException(409, "The project has no parsed RFP file to extract from")
    job = service.reextract(user.id, project_id)
    return {"job_id": str(job.id), "status": JobStatus(job.status).value}


@router.get("/projects/{project_id}/requirements/{requirement_id}", response_model=RequirementOut)
def get_requirement(project_id: UUID, requirement_id: UUID, _: Member, service: Reqs):
    return RequirementOut.of(_guard(lambda: service.detail(project_id, requirement_id)))


@router.patch("/projects/{project_id}/requirements/{requirement_id}", response_model=RequirementOut)
def edit_requirement(project_id: UUID, requirement_id: UUID, body: RequirementPatch, user: Editor,
                     _: Member, service: Reqs):
    _guard(lambda: service.edit(user.id, project_id, requirement_id, text=body.text,
                                type=body.type, mandatory=body.mandatory))
    return RequirementOut.of(service.detail(project_id, requirement_id))


@router.put("/projects/{project_id}/requirements/{requirement_id}/assignee",
            response_model=RequirementOut)
def assign_requirement(project_id: UUID, requirement_id: UUID, body: AssigneeIn, user: Editor,
                       _: Member, service: Reqs, request: Request):
    if (body.assignee_id is not None
            and request.app.state.user_repository.get_by_id(body.assignee_id) is None):
        raise HTTPException(422, "The assignee is not a user of the platform")
    _guard(lambda: service.assign(user.id, project_id, requirement_id, body.assignee_id))
    return RequirementOut.of(service.detail(project_id, requirement_id))
@router.post("/projects/{project_id}/requirements/{requirement_id}/split",
             response_model=list[RequirementOut])
def split_requirement(project_id: UUID, requirement_id: UUID, body: SplitIn, user: Editor,
                      _: Member, service: Reqs):
    parts = _guard(lambda: service.split(user.id, project_id, requirement_id, body.parts))
    return [RequirementOut.of(service.detail(project_id, r.id)) for r in parts]


@router.delete("/projects/{project_id}/requirements/{requirement_id}", status_code=204)
def delete_requirement(project_id: UUID, requirement_id: UUID, user: Editor, _: Member,
                       service: Reqs):
    _guard(lambda: service.delete(user.id, project_id, requirement_id))


# --- RFP summary ---------------------------------------------------------------------------

class SummaryItemOut(BaseModel):
    key: str
    generated_value: str
    edited_value: str | None
    value: str  # what to show: the edited value when there is one
    found: bool  # false shows "Not found in RFP" (4.3)
    source: SourceOut | None  # link to the RFP location (4.4)


class SummaryPatch(BaseModel):
    items: dict[str, str | None] = Field(min_length=1)


def _summary_out(items: list[SummaryItem], request: Request, project_id: UUID) -> list[SummaryItemOut]:
    sections = {s.id: s for s in
                request.app.state.requirement_service.sections.sections_for_project(project_id)}
    out = []
    for i in items:
        s = sections.get(i.source_section_id) if i.source_section_id else None
        out.append(SummaryItemOut(
            key=i.key, generated_value=i.generated_value, edited_value=i.edited_value,
            value=i.value, found=i.value != NOT_FOUND,
            source=None if i.source_section_id is None else SourceOut(
                section_id=i.source_section_id, section_title=s.title if s else None,
                source_file=s.source_file if s else None,
                page_or_sheet=s.page_or_sheet if s else None)))
    return out


@router.get("/projects/{project_id}/summary", response_model=list[SummaryItemOut])
def get_summary(project_id: UUID, request: Request, _: Member, service: Summ):
    return _summary_out(service.get(project_id), request, project_id)


@router.patch("/projects/{project_id}/summary", response_model=list[SummaryItemOut])
def edit_summary(project_id: UUID, body: SummaryPatch, request: Request, user: Editor, _: Member,
                 service: Summ):
    try:
        items = service.edit(user.id, project_id, body.items)
    except InvalidSummaryEdit as exc:
        raise HTTPException(422, str(exc)) from None
    except SummaryNotFound as exc:
        raise HTTPException(404, str(exc)) from None
    return _summary_out(items, request, project_id)
