from fastapi import FastAPI

from app.api import audit, drafts, health, jobs, knowledge, projects, requirements, retrieval, review
from app.config import Settings, get_settings
from app.infrastructure.oidc import build_token_verifier
from app.infrastructure.repositories import (
    PostgresAuditRepository,
    PostgresDraftRepository,
    PostgresKnowledgeRepository,
    PostgresProjectRepository,
    PostgresRequirementRepository,
    PostgresSectionRepository,
    PostgresSummaryRepository,
    PostgresUserRepository,
)
from app.infrastructure.object_store import build_object_store
from app.services.job_wiring import build_job_service
from app.services.knowledge import build_knowledge_ingestor
from app.services.retriever import build_retriever
from app.services.projects import ProjectService
from app.services.audit import AuditService
from app.services.extract_job import ProjectSections
from app.services.generate_job import build_generator
from app.services.requirements import RequirementService
from app.services.review import ReviewService
from app.services.summary import SummaryService


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="RFP Analysis & Proposal Platform")
    app.include_router(health.router)
    app.include_router(audit.router)
    app.include_router(jobs.router)
    app.include_router(projects.router)
    app.include_router(requirements.router)
    app.include_router(knowledge.router)
    app.include_router(retrieval.router)
    app.include_router(drafts.router)
    app.include_router(review.router)
    # Collaborators are built lazily so importing the app needs no database or identity
    # provider. Tests overwrite these attributes with fakes.
    app.state.settings = settings
    app.state.audit_service = _Lazy(
        lambda: AuditService(PostgresAuditRepository(_s(app).database_url))
    )
    app.state.user_repository = _Lazy(lambda: PostgresUserRepository(_s(app).database_url))
    app.state.project_repository = _Lazy(lambda: PostgresProjectRepository(_s(app).database_url))
    app.state.section_repository = _Lazy(lambda: PostgresSectionRepository(_s(app).database_url))
    app.state.job_service = _Lazy(lambda: build_job_service(_s(app)))
    app.state.requirement_repository = _Lazy(
        lambda: PostgresRequirementRepository(_s(app).database_url))
    app.state.summary_repository = _Lazy(lambda: PostgresSummaryRepository(_s(app).database_url))
    app.state.requirement_service = _Lazy(
        lambda: RequirementService(
            app.state.requirement_repository,
            ProjectSections(app.state.project_repository, app.state.section_repository),
            app.state.audit_service, app.state.job_service,
        )
    )
    app.state.summary_service = _Lazy(
        lambda: SummaryService(app.state.summary_repository, app.state.audit_service)
    )
    app.state.draft_repository = _Lazy(lambda: PostgresDraftRepository(_s(app).database_url))
    app.state.response_generator = _Lazy(
        lambda: build_generator(_s(app), app.state.job_service))
    app.state.knowledge_repository = _Lazy(
        lambda: PostgresKnowledgeRepository(_s(app).database_url))
    app.state.review_service = _Lazy(
        lambda: ReviewService(app.state.draft_repository, app.state.requirement_repository,
                              app.state.knowledge_repository, app.state.audit_service))
    app.state.object_store = _Lazy(lambda: build_object_store(_s(app)))
    app.state.project_service = _Lazy(
        lambda: ProjectService(
            app.state.project_repository, app.state.object_store,
            app.state.job_service, app.state.audit_service,
        )
    )
    app.state.knowledge_ingestor = _Lazy(lambda: build_knowledge_ingestor(_s(app)))
    app.state.retriever = _Lazy(lambda: build_retriever(_s(app)))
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
