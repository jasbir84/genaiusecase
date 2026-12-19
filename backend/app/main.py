from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import audit, drafts, health, jobs, knowledge, me, projects, proposals, quality, requirements, retrieval, review
from app.config import Settings, get_settings
from app.infrastructure.providers import build_embedding_provider
from app.infrastructure.oidc import build_token_verifier
from app.infrastructure.repositories import (
    PostgresAuditRepository,
    PostgresDraftRepository,
    PostgresKnowledgeRepository,
    PostgresProjectRepository,
    PostgresProposalRepository,
    PostgresRequirementRepository,
    PostgresSectionRepository,
    PostgresSummaryRepository,
    PostgresTemplateRepository,
    PostgresUserRepository,
)
from app.infrastructure.object_store import build_export_object_store, build_object_store
from app.services.job_wiring import build_job_service
from app.services.knowledge import build_knowledge_ingestor
from app.services.retriever import build_retriever
from app.services.projects import ProjectService
from app.services.audit import AuditService
from app.services.extract_job import ProjectSections
from app.services.generate_job import build_generator
from app.services.compliance import ComplianceService
from app.services.proposal import (
    LibreOfficeConverter, ProposalAssembler, ProposalService, TemplateService, build_summary_writer,
)
from app.services.quality import QualityService
from app.services.requirements import RequirementService
from app.services.review import ReviewService
from app.services.summary import SummaryService


def create_app(settings: Settings | None = None) -> FastAPI:
    app = FastAPI(title="RFP Analysis & Proposal Platform")
    origins = _s_of(settings).cors_origins
    if origins:
        # Bearer and IAP headers only, so no cookies are shared across origins.
        app.add_middleware(
            CORSMiddleware, allow_origins=origins, allow_credentials=False,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "X-Goog-IAP-JWT-Assertion"],
            expose_headers=["Content-Disposition"],
        )
    app.include_router(health.router)
    app.include_router(me.router)
    app.include_router(audit.router)
    app.include_router(jobs.router)
    app.include_router(projects.router)
    app.include_router(requirements.router)
    app.include_router(knowledge.router)
    app.include_router(retrieval.router)
    app.include_router(drafts.router)
    app.include_router(review.router)
    app.include_router(proposals.router)
    app.include_router(quality.router)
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
    app.state.quality_service = _Lazy(
        lambda: QualityService(
            app.state.draft_repository, app.state.requirement_repository,
            app.state.response_generator, build_embedding_provider(_s(app)),
            app.state.audit_service))
    app.state.template_repository = _Lazy(
        lambda: PostgresTemplateRepository(_s(app).database_url))
    app.state.proposal_repository = _Lazy(
        lambda: PostgresProposalRepository(_s(app).database_url))
    app.state.compliance_service = _Lazy(
        lambda: ComplianceService(app.state.requirement_repository, app.state.draft_repository,
                                  app.state.audit_service))
    app.state.template_service = _Lazy(
        lambda: TemplateService(app.state.template_repository, app.state.audit_service))
    app.state.proposal_assembler = _Lazy(
        lambda: ProposalAssembler(
            app.state.requirement_repository, app.state.draft_repository,
            app.state.summary_repository, app.state.template_repository,
            app.state.proposal_repository, app.state.compliance_service,
            build_summary_writer(_s(app)), app.state.audit_service))
    app.state.export_store = _Lazy(lambda: build_export_object_store(_s(app)))
    app.state.pdf_converter = _Lazy(lambda: LibreOfficeConverter(_s(app).libreoffice_binary))
    app.state.proposal_service = _Lazy(
        lambda: ProposalService(
            app.state.proposal_repository, app.state.template_repository,
            app.state.requirement_repository, app.state.export_store, app.state.pdf_converter,
            app.state.audit_service,
            lambda pid: _project_name(app, pid)))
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


def _project_name(app: FastAPI, project_id) -> str:
    project = app.state.project_repository.get_project(project_id)
    return project.name if project else "Proposal"


def _s_of(settings: Settings | None) -> Settings:
    return settings or get_settings()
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
