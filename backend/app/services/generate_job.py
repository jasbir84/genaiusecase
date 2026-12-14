"""The ``generate_batch`` job: one draft per Requirement that had none when the job was queued (7.6).

Item ``i`` generates the draft of ``payload["requirement_ids"][i]``. The item is idempotent: a
Requirement that already has a draft (also a FAILED one, which the user retries by hand) or no
longer exists is skipped, so a repeated item after a crash adds nothing. An LLM failure saves a
FAILED draft and the job moves on; drafts finished before an infrastructure failure stay saved and
``resume`` continues from the failed item (14.5).
Payload: ``{"project_id", "actor_id", "requirement_ids", "tone", "length"}``.
"""
from typing import Any, Protocol
from uuid import UUID

from app.config import Settings
from app.services.access_control import User
from app.services.drafts import DraftRepository
from app.services.requirements import RequirementRepository
from app.services.response_generator import GenOptions, Length, ResponseGenerator, Tone


class UserLookup(Protocol):
    def get_by_id(self, user_id: UUID) -> User | None: ...


class GenerateJobHandler:
    def __init__(self, generator: ResponseGenerator, requirements: RequirementRepository,
                 drafts: DraftRepository, users: UserLookup) -> None:
        self.generator, self.requirements, self.drafts, self.users = (
            generator, requirements, drafts, users)

    def total(self, payload: dict[str, Any]) -> int:
        return len(payload["requirement_ids"])

    def process_item(self, index: int, payload: dict[str, Any]) -> None:
        requirement_id = UUID(payload["requirement_ids"][index])
        if (self.drafts.get_for_requirement(requirement_id) is not None
                or self.requirements.get(requirement_id) is None):
            return
        user = self.users.get_by_id(UUID(payload["actor_id"]))
        if user is None:
            raise RuntimeError("the user who started the batch no longer exists")
        opts = GenOptions(Tone(payload.get("tone", Tone.FORMAL)),
                          Length(payload.get("length", Length.STANDARD)))
        self.generator.generate(user, requirement_id, opts)


def build_generator(settings: Settings, jobs=None) -> ResponseGenerator:
    """Real collaborators. The LLM client is built on first use."""
    from app.infrastructure.providers import build_llm_provider
    from app.infrastructure.repositories import (
        PostgresAuditRepository, PostgresDraftRepository, PostgresRequirementRepository,
    )
    from app.services.audit import AuditService
    from app.services.retriever import build_retriever

    class _LazyLLM:
        _llm = None
        model_id = "lazy"

        def generate(self, *args, **kwargs):
            if self._llm is None:
                self._llm = build_llm_provider(settings)
            return self._llm.generate(*args, **kwargs)

    url = settings.database_url
    return ResponseGenerator(
        _LazyLLM(), build_retriever(settings), PostgresRequirementRepository(url),  # type: ignore[arg-type]
        PostgresDraftRepository(url), AuditService(PostgresAuditRepository(url)),
        settings.high_score, settings.medium_score, jobs)


def build_generate_handler(settings: Settings) -> GenerateJobHandler:
    from app.infrastructure.repositories import (
        PostgresDraftRepository, PostgresRequirementRepository, PostgresUserRepository,
    )
    url = settings.database_url
    return GenerateJobHandler(build_generator(settings), PostgresRequirementRepository(url),
                              PostgresDraftRepository(url), PostgresUserRepository(url))
