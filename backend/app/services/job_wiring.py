"""Builds the JobService with every real job handler. Used by the API and the worker."""
from typing import Any
from uuid import UUID

from app.config import Settings
from app.services.extract_job import build_extract_handler
from app.services.generate_job import build_generate_handler
from app.services.jobs import JobService
from app.services.parse_job import build_parse_handler
from app.services.projects import PARSE_JOB
from app.services.requirements import EXTRACT_JOB
from app.services.response_generator import GENERATE_JOB


def extraction_after_parse(jobs: JobService):
    """The ``on_parsed`` hook: queue extraction of the file that was just parsed (3.1)."""
    def hook(payload: dict[str, Any]) -> None:
        actor = payload.get("actor_id")
        jobs.submit(
            EXTRACT_JOB,
            {"project_id": payload["project_id"], "file_ids": [payload["file_id"]],
             **({"actor_id": actor} if actor else {})},
            created_by=UUID(actor) if actor else None, project_id=UUID(payload["project_id"]))
    return hook


def build_job_service(settings: Settings) -> JobService:
    from app.infrastructure.job_queue import CloudTasksJobQueue
    from app.infrastructure.repositories import PostgresJobRepository
    parse = build_parse_handler(settings)
    jobs = JobService(PostgresJobRepository(settings.database_url), CloudTasksJobQueue(settings),
                      {PARSE_JOB: parse, EXTRACT_JOB: build_extract_handler(settings),
                       GENERATE_JOB: build_generate_handler(settings)})
    parse.on_parsed = extraction_after_parse(jobs)
    return jobs
