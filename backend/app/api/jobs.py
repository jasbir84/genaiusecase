from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from app.api.deps import CurrentUser
from app.services.access_control import Role
from app.services.jobs import Job, JobNotFound, JobNotResumable, JobService

router = APIRouter()


class JobOut(BaseModel):
    id: UUID
    type: str
    status: str
    progress: int
    total: int
    error: str | None
    failed_item: int | None
    project_id: UUID | None

    @classmethod
    def of(cls, j: Job) -> "JobOut":
        return cls(id=j.id, type=j.type, status=j.status.value, progress=j.progress, total=j.total,
                   error=j.error, failed_item=j.failed_item, project_id=j.project_id)


def get_job_service(request: Request) -> JobService:
    return request.app.state.job_service


def _visible(job: Job, user, request: Request) -> None:
    """Jobs are visible to their creator and to ADMIN. A job in a project follows the project's
    member list (12.5)."""
    if user.role == Role.ADMIN or job.created_by == user.id:
        return
    if job.project_id is not None:
        members = request.app.state.project_repository.member_ids(job.project_id)
        if not members:
            return
    raise HTTPException(403, "You do not have permission to view this job")


@router.get("/jobs/{job_id}", response_model=JobOut)
def get_job(job_id: UUID, user: CurrentUser, request: Request,
            jobs: Annotated[JobService, Depends(get_job_service)]):
    try:
        job = jobs.get(job_id)
    except JobNotFound:
        raise HTTPException(404, "Job not found") from None
    _visible(job, user, request)
    return JobOut.of(job)


@router.post("/jobs/{job_id}/resume", response_model=JobOut, status_code=202)
def resume_job(job_id: UUID, user: CurrentUser, request: Request,
               jobs: Annotated[JobService, Depends(get_job_service)]):
    try:
        _visible(jobs.get(job_id), user, request)
        return JobOut.of(jobs.resume(job_id))
    except JobNotFound:
        raise HTTPException(404, "Job not found") from None
    except JobNotResumable as exc:
        raise HTTPException(409, str(exc)) from None
