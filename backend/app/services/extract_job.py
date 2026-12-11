"""The ``extract`` job: Requirement extraction, then the RFP summary (Req 3.1, 4.1, 4.2).

Items ``0..n-1`` each extract one section and merge the result into the stored Requirements; the
last item generates the summary. A section whose LLM output stays invalid is flagged
``extraction_failed`` and the job moves on; a provider error fails the job at that item and
``resume`` continues from there. Every item is idempotent: the merge matches the Requirements that
are already stored, so a repeated item adds nothing twice and never touches user-edited ones.
The payload is ``{"project_id", "actor_id"?, "file_ids"?}``. Without ``file_ids`` every parsed file
is extracted (re-extraction); the summary always covers every parsed file.
"""
from typing import Any, Protocol
from uuid import UUID

from app.config import Settings
from app.services.projects import PARSED, ProjectRepository
from app.services.requirements import (
    RequirementExtractor, RequirementRepository, merge_extracted,
)
from app.services.rfp_parser import Section
from app.services.summary import RfpSummarizer, SummaryRepository


class SectionStore(Protocol):
    def list_for_file(self, file_id: UUID) -> list[Section]: ...
    def set_extraction_failed(self, section_id: UUID, failed: bool) -> None: ...


class ProjectSections:
    """Sections of the parsed files of a project, files in name order, sections in source order."""

    def __init__(self, projects: ProjectRepository, sections: SectionStore) -> None:
        self.projects, self.sections = projects, sections

    def sections_for_project(self, project_id: UUID, file_ids: set[UUID] | None = None) -> list[Section]:
        out: list[Section] = []
        for f in self.projects.list_files(project_id):
            if f.parse_status == PARSED and (file_ids is None or f.id in file_ids):
                out.extend(self.sections.list_for_file(f.id))
        return out


class ExtractJobHandler:
    def __init__(self, sections: ProjectSections, requirements: RequirementRepository,
                 summaries: SummaryRepository, extractor: RequirementExtractor,
                 summarizer: RfpSummarizer) -> None:
        self.sections, self.requirements = sections, requirements
        self.summaries, self.extractor, self.summarizer = summaries, extractor, summarizer

    @staticmethod
    def _file_ids(payload: dict[str, Any]) -> set[UUID] | None:
        ids = payload.get("file_ids")
        return None if ids is None else {UUID(i) for i in ids}

    def _targets(self, payload: dict[str, Any]) -> list[Section]:
        return self.sections.sections_for_project(UUID(payload["project_id"]), self._file_ids(payload))

    def total(self, payload: dict[str, Any]) -> int:
        return len(self._targets(payload)) + 1

    def process_item(self, index: int, payload: dict[str, Any]) -> None:
        project_id = UUID(payload["project_id"])
        targets = self._targets(payload)
        if index < len(targets):
            self._extract(project_id, targets[index])
            return
        every = self.sections.sections_for_project(project_id)
        self.summaries.save_generated(self.summarizer.summarize(project_id, every))

    def _extract(self, project_id: UUID, section: Section) -> None:
        if not section.text.strip():
            return
        found = self.extractor.extract_section(project_id, section)
        self.sections.sections.set_extraction_failed(section.id, found is None)
        if found is None:
            return  # keep what is stored; the outline reports the section
        existing = [r for r in self.requirements.list_for_project(project_id)
                    if r.section_id in (section.id, None)]
        merged = merge_extracted(existing, found, {section.id})
        have = {r.id for r in existing}
        keep = {r.id for r in merged}
        self.requirements.save_changes(
            [r for r in merged if r.id not in have], [], [i for i in have if i not in keep])


def build_extract_handler(settings: Settings) -> ExtractJobHandler:
    """Real collaborators. The LLM client is built on first use."""
    from app.infrastructure.providers import build_llm_provider
    from app.infrastructure.repositories import (
        PostgresProjectRepository, PostgresRequirementRepository, PostgresSectionRepository,
        PostgresSummaryRepository,
    )

    class _LazyLLM:
        _llm = None
        model_id = "lazy"

        def generate(self, *args, **kwargs):
            if self._llm is None:
                self._llm = build_llm_provider(settings)
            return self._llm.generate(*args, **kwargs)

    llm = _LazyLLM()
    url = settings.database_url
    return ExtractJobHandler(
        ProjectSections(PostgresProjectRepository(url), PostgresSectionRepository(url)),
        PostgresRequirementRepository(url), PostgresSummaryRepository(url),
        RequirementExtractor(llm), RfpSummarizer(llm))  # type: ignore[arg-type]
