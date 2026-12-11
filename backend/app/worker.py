"""Worker service (Cloud Run, ``SERVICE_MODULE=app.worker:app``). Cloud Tasks POSTs here.

Only calls carrying an OIDC token for the ``rfp-tasks`` service account are accepted. A failed
job still returns 200: the failure is recorded on the job and the user resumes it, so Cloud
Tasks must not retry blindly.
"""
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.api import health
from app.config import Settings, get_settings
from app.infrastructure.job_queue import CloudTasksJobQueue
from app.infrastructure.oidc import GoogleOIDCTokenVerifier, InvalidTokenError
from app.infrastructure.repositories import PostgresJobRepository
from app.services.jobs import JobNotFound, JobService
from app.services.parse_job import build_parse_handler
from app.services.projects import PARSE_JOB

_bearer = HTTPBearer(auto_error=False)


class RunRequest(BaseModel):
    job_id: UUID


def require_task_caller(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> None:
    if credentials is None:
        raise HTTPException(401, "Authentication required")
    try:
        claims = request.app.state.task_token_verifier.verify(credentials.credentials)
    except InvalidTokenError:
        raise HTTPException(401, "Invalid or expired token") from None
    if claims.email != _s(request.app).tasks_service_account_email:
        raise HTTPException(403, "Caller is not the task service account")


def create_worker_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="RFP worker")
    app.include_router(health.router)
    app.state.settings = settings
    # Replaced by tests. Real defaults are built on first use so importing needs no cloud config.
    app.state.job_service = _Lazy(lambda: _build_job_service(_s(app)))
    app.state.task_token_verifier = _Lazy(
        lambda: GoogleOIDCTokenVerifier("https://accounts.google.com", _s(app).worker_url)
    )

    @app.post("/tasks/run", dependencies=[Depends(require_task_caller)])
    def run_task(body: RunRequest, request: Request):
        try:
            job = request.app.state.job_service.run(body.job_id)
        except JobNotFound:
            return {"status": "NOT_FOUND"}  # nothing to retry
        return {"status": job.status.value, "progress": job.progress, "total": job.total}

    return app


def _s(app: FastAPI) -> Settings:
    return app.state.settings or get_settings()


def _build_job_service(settings: Settings) -> JobService:
    # Handlers are registered by the tasks that add job types (parse, ingest, batch generation).
    return JobService(PostgresJobRepository(settings.database_url), CloudTasksJobQueue(settings),
                      {PARSE_JOB: build_parse_handler(settings)})


class _Lazy:
    def __init__(self, factory) -> None:
        self._factory, self._value = factory, None

    def __getattr__(self, name):
        if self._value is None:
            self._value = self._factory()
        return getattr(self._value, name)


app = create_worker_app()
