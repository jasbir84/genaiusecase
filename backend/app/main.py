from fastapi import FastAPI

from app.api import audit, health, jobs, projects
from app.config import Settings, get_settings
from app.infrastructure.oidc import build_token_verifier
from app.infrastructure.repositories import (
    PostgresAuditRepository,
    PostgresJobRepository,
    PostgresProjectRepository,
    PostgresSectionRepository,
    PostgresUserRepository,
)
from app.infrastructure.job_queue import CloudTasksJobQueue
from app.infrastructure.object_store import build_object_store
from app.services.parse_job import build_parse_handler
from app.services.projects import PARSE_JOB, ProjectService
from app.services.audit import AuditService
from app.services.jobs import JobService


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="RFP Analysis & Proposal Platform")
    app.include_router(health.router)
    app.include_router(audit.router)
    app.include_router(jobs.router)
    app.include_router(projects.router)
    # Collaborators are built lazily so importing the app needs no database or identity
    # provider. Tests overwrite these attributes with fakes.
    app.state.settings = settings
    app.state.audit_service = _Lazy(
        lambda: AuditService(PostgresAuditRepository(_s(app).database_url))
    )
    app.state.user_repository = _Lazy(lambda: PostgresUserRepository(_s(app).database_url))
    app.state.project_repository = _Lazy(lambda: PostgresProjectRepository(_s(app).database_url))
    app.state.section_repository = _Lazy(lambda: PostgresSectionRepository(_s(app).database_url))
    app.state.job_service = _Lazy(
        lambda: JobService(
            PostgresJobRepository(_s(app).database_url),
            CloudTasksJobQueue(_s(app)),
            {PARSE_JOB: build_parse_handler(_s(app))},
        )
    )
    app.state.object_store = _Lazy(lambda: build_object_store(_s(app)))
    app.state.project_service = _Lazy(
        lambda: ProjectService(
            app.state.project_repository, app.state.object_store,
            app.state.job_service, app.state.audit_service,
        )
    )
    app.state.token_verifier = _Lazy(lambda: build_token_verifier(_s(app)))
    return app


def _s(app: FastAPI) -> Settings:
    return app.state.settings or get_settings()


class _Lazy:
    """Builds the real collaborator on first use and forwards attribute access to it."""

    def __init__(self, factory) -> None:
        self._factory, self._value = factory, None

    def __getattr__(self, name):
        if self._value is None:
            self._value = self._factory()
        return getattr(self._value, name)


app = create_app()
