"""Project, member and RFP upload routes (Req 1, 12.5)."""
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from app.api.deps import CurrentUser, _deny, get_audit_service, require_action, require_project_member
from app.services.access_control import Action, Role, User
from app.services.audit import AuditService
from app.services.projects import (
    Project, ProjectFile, ProjectNotFound, ProjectService, UserNotFound,
)
from app.services.uploads import (
    MAX_UPLOAD_BYTES, EncryptedFile, FileTooLarge, UnsupportedFormat, UploadError,
)

router = APIRouter()


class ProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=300, pattern=r"\S")
    customer_name: str = Field(min_length=1, max_length=300, pattern=r"\S")


class ProjectOut(BaseModel):
    id: UUID
    name: str
    customer_name: str
    created_by: UUID
    created_at: datetime | None

    @classmethod
    def of(cls, p: Project) -> "ProjectOut":
        return cls(id=p.id, name=p.name, customer_name=p.customer_name,
                   created_by=p.created_by, created_at=p.created_at)


class FileOut(BaseModel):
    id: UUID
    name: str
    format: str
    size_bytes: int
    parse_status: str
    failure_reason: str | None
    parse_job_id: UUID | None = None
    unreadable_pages: list[int] = []

    @classmethod
    def of(cls, f: ProjectFile) -> "FileOut":
        return cls(id=f.id, name=f.name, format=f.format, size_bytes=f.size_bytes,
                   parse_status=f.parse_status, failure_reason=f.failure_reason,
                   parse_job_id=f.parse_job_id,
                   unreadable_pages=list(f.unreadable_pages))


def get_project_service(request: Request) -> ProjectService:
    return request.app.state.project_service


Service = Annotated[ProjectService, Depends(get_project_service)]
Member = Annotated[User, Depends(require_project_member)]


def _not_found() -> HTTPException:
    return HTTPException(404, "Project not found")


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(body: ProjectIn, user: Annotated[User, Depends(require_action(Action.CREATE_PROJECT))],
                   service: Service):
    return ProjectOut.of(service.create(user.id, body.name.strip(), body.customer_name.strip()))


@router.get("/projects", response_model=list[ProjectOut])
def list_projects(user: CurrentUser, service: Service):
    """Projects the caller may open (12.5): all for an Administrator, otherwise those without a
    member list and those where the caller is a member. Newest first."""
    return [ProjectOut.of(p) for p in service.repo.list_projects(user)]
@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(project_id: UUID, _: Member, service: Service):
    try:
        return ProjectOut.of(service.get(project_id))
    except ProjectNotFound:
        raise _not_found() from None


@router.get("/projects/{project_id}/files", response_model=list[FileOut])
def list_files(project_id: UUID, _: Member, service: Service):
    try:
        service.get(project_id)
    except ProjectNotFound:
        raise _not_found() from None
    return [FileOut.of(f) for f in service.repo.list_files(project_id)]


class SectionOut(BaseModel):
    id: UUID
    title: str
    page_or_sheet: str
    order: int
    source_file: str
    extraction_failed: bool = False  # requirement extraction failed for this section
    children: list["SectionOut"] = []


class FileOutlineOut(BaseModel):
    file_id: UUID
    name: str
    parse_status: str
    failure_reason: str | None
    unreadable_pages: list[int]
    sections: list[SectionOut]


def _tree(sections) -> list[SectionOut]:
    nodes = {s.id: SectionOut(id=s.id, title=s.title, page_or_sheet=s.page_or_sheet, order=s.order,
                              source_file=s.source_file, extraction_failed=s.extraction_failed) for s in sections}
    roots = []
    for s in sorted(sections, key=lambda s: s.order):
        (nodes[s.parent_id].children if s.parent_id in nodes else roots).append(nodes[s.id])
    return roots


@router.get("/projects/{project_id}/outline", response_model=list[FileOutlineOut])
def get_outline(project_id: UUID, request: Request, _: Member, service: Service):
    """Section outline of every file in the project, with each file's parse status (2.5, 2.6)."""
    try:
        service.get(project_id)
    except ProjectNotFound:
        raise _not_found() from None
    sections = request.app.state.section_repository
    return [
        FileOutlineOut(file_id=f.id, name=f.name, parse_status=f.parse_status,
                       failure_reason=f.failure_reason, unreadable_pages=list(f.unreadable_pages),
                       sections=_tree(sections.list_for_file(f.id)))
        for f in service.repo.list_files(project_id)
    ]


@router.post("/projects/{project_id}/files", response_model=FileOut, status_code=202,
             responses={413: {}, 415: {}, 422: {}})
def upload_file(project_id: UUID, request: Request, file: Annotated[UploadFile, File()],
                user: Annotated[User, Depends(require_action(Action.UPLOAD_RFP))],
                _: Member, service: Service):
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES + 1024 * 1024:
        raise HTTPException(413, str(FileTooLarge()))
    data = file.file.read(MAX_UPLOAD_BYTES + 1)  # never hold more than the limit plus one byte
    try:
        record = service.upload(user.id, project_id, file.filename or "file", data)
    except ProjectNotFound:
        raise _not_found() from None
    except FileTooLarge as exc:
        raise HTTPException(413, str(exc)) from None
    except UnsupportedFormat as exc:
        raise HTTPException(415, str(exc)) from None
    except UploadError as exc:
        raise HTTPException(422, str(exc)) from None
    if record.parse_status == "FAILED":
        # 1.5: the upload is marked failed and the reason is shown.
        raise HTTPException(422, {"message": record.failure_reason, "file_id": str(record.id),
                                  "parse_status": "FAILED"})
    return FileOut.of(record)


class MemberIn(BaseModel):
    user_id: UUID


def _manager(project_id: UUID, user, request: Request, audit: AuditService, service: ProjectService):
    """Only the creator or an Administrator changes the member list (design.md is silent)."""
    try:
        project = service.get(project_id)
    except ProjectNotFound:
        raise _not_found() from None
    if user.role is not Role.ADMIN and user.id != project.created_by:
        _deny(audit, user, request, {"reason": "not project creator"}, project_id=project_id)


@router.get("/projects/{project_id}/members", response_model=list[UUID])
def list_members(project_id: UUID, _: Member, service: Service):
    return sorted(service.repo.member_ids(project_id), key=str)


@router.put("/projects/{project_id}/members", status_code=204)
def add_member(project_id: UUID, body: MemberIn, request: Request, user: CurrentUser, _: Member,
               service: Service, audit: Annotated[AuditService, Depends(get_audit_service)]):
    _manager(project_id, user, request, audit, service)
    if request.app.state.user_repository.get_by_id(body.user_id) is None:
        raise HTTPException(404, "User not found")
    service.add_member(user.id, project_id, body.user_id)


@router.delete("/projects/{project_id}/members/{user_id}", status_code=204)
def remove_member(project_id: UUID, user_id: UUID, request: Request, user: CurrentUser, _: Member,
                  service: Service, audit: Annotated[AuditService, Depends(get_audit_service)]):
    _manager(project_id, user, request, audit, service)
    service.remove_member(user.id, project_id, user_id)
