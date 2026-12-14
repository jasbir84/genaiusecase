"""Compliance matrix, template and proposal routes (Req 10, 11)."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, get_audit_service, require_action, require_project_member
from app.api.drafts import _member_check
from app.infrastructure.providers.base import ProviderError
from app.services.access_control import Action, User
from app.services.audit import AuditService
from app.services.compliance import (
    ComplianceService, InvalidStatus, MatrixRow, count_mandatory_not_compliant, export_matrix_xlsx,
)
from app.services.proposal import (
    ConversionFailed, ConverterUnavailable, InvalidTemplate, PendingConfirmationRequired,
    ProposalAssembler, ProposalDraft, ProposalNotFound, ProposalService, SECTION_KEYS, STYLES,
    Template, TemplateNotFound, TemplateService,
)
from app.services.requirements import RequirementNotFound

router = APIRouter()
Member = Annotated[User, Depends(require_project_member)]
Admin = Annotated[User, Depends(require_action(Action.MANAGE_TEMPLATES))]
Audit = Annotated[AuditService, Depends(get_audit_service)]
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _compliance(request: Request) -> ComplianceService:
    return request.app.state.compliance_service


def _assembler(request: Request) -> ProposalAssembler:
    return request.app.state.proposal_assembler


def _proposals(request: Request) -> ProposalService:
    return request.app.state.proposal_service


def _templates(request: Request) -> TemplateService:
    return request.app.state.template_service


Compliance = Annotated[ComplianceService, Depends(_compliance)]
Assembler = Annotated[ProposalAssembler, Depends(_assembler)]
Proposals = Annotated[ProposalService, Depends(_proposals)]
Templates = Annotated[TemplateService, Depends(_templates)]


# --- Compliance matrix (10) ---------------------------------------------------------------------
class MatrixOut(BaseModel):
    rows: list[MatrixRow]
    non_compliant_mandatory_count: int


class StatusIn(BaseModel):
    status: str


class DashboardOut(BaseModel):
    requirements_total: int
    non_compliant_mandatory_count: int  # mandatory Requirements whose status is not COMPLIANT (10.6)


@router.get("/projects/{project_id}/matrix", response_model=MatrixOut)
def get_matrix(project_id: UUID, _: Member, svc: Compliance):
    rows = svc.matrix(project_id)
    return MatrixOut(rows=rows, non_compliant_mandatory_count=count_mandatory_not_compliant(rows))


@router.get("/projects/{project_id}/matrix.xlsx")
def get_matrix_xlsx(project_id: UUID, _: Member, svc: Compliance):
    return Response(export_matrix_xlsx(svc.matrix(project_id)), media_type=XLSX, headers={
        "Content-Disposition": f'attachment; filename="compliance-matrix-{project_id}.xlsx"'})


@router.get("/projects/{project_id}/dashboard", response_model=DashboardOut)
def get_dashboard(project_id: UUID, _: Member, svc: Compliance):
    rows = svc.matrix(project_id)
    return DashboardOut(requirements_total=len(rows),
                        non_compliant_mandatory_count=count_mandatory_not_compliant(rows))


@router.put("/projects/{project_id}/requirements/{requirement_id}/compliance", response_model=MatrixOut)
def set_compliance(project_id: UUID, requirement_id: UUID, body: StatusIn, user: Member,
                   svc: Compliance):
    try:
        svc.set_status(user.id, project_id, requirement_id, body.status)
    except RequirementNotFound:
        raise HTTPException(404, "Requirement not found") from None
    except InvalidStatus as exc:
        raise HTTPException(422, str(exc)) from None
    rows = svc.matrix(project_id)
    return MatrixOut(rows=rows, non_compliant_mandatory_count=count_mandatory_not_compliant(rows))


# --- Templates (11.3), Administrator only to change ---------------------------------------------
class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=300)
    section_order: list[str] = []
    style_ref: str | None = None
    standard_content: dict[str, str] = {}


class TemplateOut(BaseModel):
    id: UUID
    name: str
    section_order: list[str]
    style_ref: str | None
    standard_content: dict[str, str]
    allowed_sections: list[str] = list(SECTION_KEYS)
    allowed_styles: list[str] = list(STYLES)

    @classmethod
    def of(cls, t: Template) -> "TemplateOut":
        return cls(id=t.id, name=t.name, section_order=list(t.section_order),
                   style_ref=t.style_ref, standard_content=t.standard_content)


def _save_template(user: User, svc: TemplateService, body: TemplateIn, template_id=None):
    try:
        return TemplateOut.of(svc.save(user.id, body.name, body.section_order, body.style_ref,
                                       body.standard_content, template_id))
    except InvalidTemplate as exc:
        raise HTTPException(422, str(exc)) from None
    except TemplateNotFound:
        raise HTTPException(404, "Template not found") from None


@router.get("/templates", response_model=list[TemplateOut])
def list_templates(_: CurrentUser, svc: Templates):
    return [TemplateOut.of(t) for t in svc.list_all()]


@router.post("/templates", response_model=TemplateOut, status_code=201)
def create_template(body: TemplateIn, user: Admin, svc: Templates):
    return _save_template(user, svc, body)


@router.put("/templates/{template_id}", response_model=TemplateOut)
def update_template(template_id: UUID, body: TemplateIn, user: Admin, svc: Templates):
    return _save_template(user, svc, body, template_id)


# --- Proposal (11) ------------------------------------------------------------------------------
class AssembleIn(BaseModel):
    template_id: UUID | None = None


class ExportIn(BaseModel):
    format: Literal["docx", "pdf"] = "docx"
    confirm_pending: bool = False


class ProposalOut(BaseModel):
    id: UUID
    project_id: UUID
    template_id: UUID | None
    sections: list[dict]
    pending_requirement_ids: list[str]

    @classmethod
    def of(cls, p: ProposalDraft) -> "ProposalOut":
        return cls(id=p.id, project_id=p.project_id, template_id=p.template_id,
                   sections=p.sections, pending_requirement_ids=p.pending_requirement_ids)


def _proposal_guard(request: Request, user: User, audit: AuditService, svc: ProposalService,
                    proposal_id: UUID) -> ProposalDraft:
    try:
        proposal = svc.get(proposal_id)
    except ProposalNotFound:
        raise HTTPException(404, "Proposal not found") from None
    _member_check(request, user, proposal.project_id, audit)
    return proposal


@router.post("/projects/{project_id}/proposal", response_model=ProposalOut, status_code=201)
def assemble_proposal(project_id: UUID, body: AssembleIn, user: Member, assembler: Assembler):
    try:
        return ProposalOut.of(assembler.assemble(user.id, project_id, body.template_id))
    except TemplateNotFound:
        raise HTTPException(404, "Template not found") from None


@router.get("/proposals/{proposal_id}", response_model=ProposalOut)
def get_proposal(proposal_id: UUID, user: CurrentUser, request: Request, svc: Proposals,
                 audit: Audit):
    return ProposalOut.of(_proposal_guard(request, user, audit, svc, proposal_id))


@router.post("/proposals/{proposal_id}/executive-summary", response_model=ProposalOut)
def regenerate_executive_summary(proposal_id: UUID, user: CurrentUser, request: Request,
                                 svc: Proposals, assembler: Assembler, audit: Audit):
    _proposal_guard(request, user, audit, svc, proposal_id)
    try:
        return ProposalOut.of(assembler.regenerate_executive_summary(user.id, proposal_id))
    except ProviderError:
        raise HTTPException(502, "The executive summary could not be generated. Try again.") from None


@router.post("/proposals/{proposal_id}/export")
def export_proposal(proposal_id: UUID, body: ExportIn, user: CurrentUser, request: Request,
                    svc: Proposals, audit: Audit):
    """409 with ``requires_confirmation`` and the pending list until ``confirm_pending`` is true (11.6)."""
    _proposal_guard(request, user, audit, svc, proposal_id)
    try:
        f = svc.export(user.id, proposal_id, body.format, body.confirm_pending)
    except PendingConfirmationRequired as exc:
        raise HTTPException(409, {
            "message": "The proposal has pending requirements. Send confirm_pending=true to export.",
            "requires_confirmation": True,
            "pending": [{"requirement_id": i, "text": t} for i, t in exc.pending]}) from None
    except ConverterUnavailable as exc:
        raise HTTPException(503, str(exc)) from None
    except ConversionFailed as exc:
        raise HTTPException(502, str(exc)) from None
    return Response(f.data, media_type=f.content_type, headers={
        "Content-Disposition": f'attachment; filename="{f.filename}"'})
