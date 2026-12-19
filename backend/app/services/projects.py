"""Projects, project members and RFP file upload (Req 1, 12.5).

``ProjectService.upload`` validates the bytes, stores the original in object storage, records an
``rfp_files`` row and enqueues a parse job. A password-protected or corrupted file is recorded as
FAILED with the reason and is not stored (1.5). Unsupported and oversized files are rejected
without a record (1.3, 1.4).
"""
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from app.infrastructure.object_store import ObjectStore
from app.services.access_control import User
from app.services.audit import AuditService
from app.services.jobs import JobService
from app.services.uploads import CorruptFile, EncryptedFile, FileFormat, UploadError, validate_upload

PROJECT_CREATED = "PROJECT_CREATED"
MEMBER_ADDED = "PROJECT_MEMBER_ADDED"
MEMBER_REMOVED = "PROJECT_MEMBER_REMOVED"
FILE_UPLOADED = "RFP_FILE_UPLOADED"
FILE_REJECTED = "RFP_FILE_FAILED"

PARSE_JOB = "parse"
PENDING, PARSING, PARSED, FAILED = "PENDING", "PARSING", "PARSED", "FAILED"


@dataclass(frozen=True)
class Project:
    id: UUID
    name: str
    customer_name: str
    created_by: UUID
    created_at: datetime | None = None


@dataclass(frozen=True)
class ProjectFile:
    id: UUID
    project_id: UUID
    name: str
    storage_key: str
    format: str
    size_bytes: int
    parse_status: str
    failure_reason: str | None
    parse_job_id: UUID | None = None
    unreadable_pages: tuple[int, ...] = ()


class ProjectRepository(Protocol):
    def create_project(self, name: str, customer_name: str, created_by: UUID) -> Project: ...
    def get_project(self, project_id: UUID) -> Project | None: ...
    def list_projects(self, user: User) -> list[Project]: ...
    def member_ids(self, project_id: UUID) -> frozenset[UUID]: ...
    def add_member(self, project_id: UUID, user_id: UUID) -> None: ...
    def remove_member(self, project_id: UUID, user_id: UUID) -> bool: ...
    def add_file(self, file: ProjectFile) -> ProjectFile: ...
    def list_files(self, project_id: UUID) -> list[ProjectFile]: ...
    def get_file(self, file_id: UUID) -> ProjectFile | None: ...
    def set_parse_state(self, file_id: UUID, status: str, failure_reason: str | None,
                        unreadable_pages: tuple[int, ...] = ()) -> None: ...


class ProjectNotFound(Exception):
    pass


class UserNotFound(Exception):
    pass


def safe_name(filename: str) -> str:
    """Last path segment with only characters that are safe in an object key."""
    base = re.split(r"[\\/]", filename)[-1].strip() or "file"
    return re.sub(r"[^A-Za-z0-9._ -]", "_", base)[:200]


class ProjectService:
    def __init__(
        self, repo: ProjectRepository, store: ObjectStore, jobs: JobService, audit: AuditService
    ) -> None:
        self.repo, self.store, self.jobs, self.audit = repo, store, jobs, audit

    def create(self, actor: UUID, name: str, customer_name: str) -> Project:
        project = self.repo.create_project(name, customer_name, actor)
        self.audit.record(
            actor, PROJECT_CREATED, ("project", str(project.id)),
            {"name": name, "customer_name": customer_name}, project_id=project.id,
        )
        return project

    def get(self, project_id: UUID) -> Project:
        project = self.repo.get_project(project_id)
        if project is None:
            raise ProjectNotFound(str(project_id))
        return project

    def add_member(self, actor: UUID, project_id: UUID, user_id: UUID) -> None:
        project = self.get(project_id)
        if not self.repo.member_ids(project_id):
            # The first member turns a project with no member list into a restricted one.
            # Keep its creator in, so adding someone else cannot lock the creator out.
            self.repo.add_member(project_id, project.created_by)
        self.repo.add_member(project_id, user_id)
        self.audit.record(actor, MEMBER_ADDED, ("project", str(project_id)),
                          {"user_id": str(user_id)}, project_id=project_id)

    def remove_member(self, actor: UUID, project_id: UUID, user_id: UUID) -> None:
        self.get(project_id)
        if self.repo.remove_member(project_id, user_id):
            self.audit.record(actor, MEMBER_REMOVED, ("project", str(project_id)),
                              {"user_id": str(user_id)}, project_id=project_id)

    def upload(self, actor: UUID, project_id: UUID, filename: str, data: bytes) -> ProjectFile:
        """Raises ``UploadError`` subclasses for unsupported and oversized files. Encrypted and
        corrupted files return a FAILED record instead."""
        self.get(project_id)
        name = safe_name(filename)
        file_id = uuid4()
        try:
            fmt = validate_upload(data, filename=name)
        except (EncryptedFile, CorruptFile) as exc:
            record = self.repo.add_file(ProjectFile(
                file_id, project_id, name, "", _guess_format(name), len(data), FAILED, str(exc)))
            self.audit.record(actor, FILE_REJECTED, ("rfp_file", str(file_id)),
                              {"reason": str(exc), "name": name}, project_id=project_id)
            return record
        except UploadError:
            raise
        key = f"projects/{project_id}/{file_id}/{name}"
        self.store.put(key, data)
        record = self.repo.add_file(
            ProjectFile(file_id, project_id, name, key, fmt.value, len(data), PENDING, None))
        job = self.jobs.submit(PARSE_JOB, {"file_id": str(file_id), "project_id": str(project_id),
                                "actor_id": str(actor)},
                               created_by=actor, project_id=project_id)
        self.audit.record(actor, FILE_UPLOADED, ("rfp_file", str(file_id)),
                          {"name": name, "format": fmt.value, "size_bytes": len(data)},
                          project_id=project_id)
        return ProjectFile(**{**record.__dict__, "parse_job_id": job.id})


def _guess_format(name: str) -> str:
    ext = name.rsplit(".", 1)[-1].upper() if "." in name else ""
    return ext if ext in {f.value for f in FileFormat} else "UNKNOWN"
