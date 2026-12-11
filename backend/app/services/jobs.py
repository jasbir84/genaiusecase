"""Background jobs: status, progress, per-item commit, failure and resume (Req 14.4, 14.5).

A job runs a registered ``JobHandler`` over items ``0..total-1`` in order. After each item
succeeds the cursor (``next_item``) and ``progress`` advance together. If an item raises, the
job becomes ``FAILED`` with ``failed_item`` and ``error`` recorded and earlier items stay
committed. ``resume`` re-queues the job; the run starts at ``next_item`` so finished items are
never processed again. A handler's own writes for an item should be idempotent: a crash between
the handler's write and the cursor advance repeats only that one item.

Any error after the claim (unknown job type, cursor update failure) also records ``FAILED`` at
the cursor. If the worker dies mid-run the job stays ``RUNNING``; once its ``updated_at`` is older
than ``stale_after`` it counts as abandoned: a Cloud Tasks retry reclaims it and ``resume`` accepts
it. The run is synchronous inside one task request, so ``stale_after`` must exceed the Cloud Tasks
dispatch deadline and the Cloud Run request timeout, and each item must commit within it.
"""
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID, uuid4


class JobStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


@dataclass(frozen=True)
class Job:
    id: UUID
    type: str
    status: JobStatus
    progress: int
    total: int
    error: str | None
    created_by: UUID | None
    project_id: UUID | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    next_item: int = 0
    failed_item: int | None = None


class JobNotFound(Exception):
    pass


class JobNotResumable(Exception):
    """Only FAILED jobs can be resumed."""


class JobHandler(Protocol):
    def total(self, payload: dict[str, Any]) -> int: ...

    def process_item(self, index: int, payload: dict[str, Any]) -> None:
        """Process one item and commit its results. Raise to fail the job at this item."""


class JobRepository(Protocol):
    def create(self, job: Job) -> Job: ...
    def get(self, job_id: UUID) -> Job | None: ...
    def claim(self, job_id: UUID, stale_before: datetime) -> Job | None:
        """Atomically move QUEUED, or RUNNING with updated_at < stale_before, to RUNNING.
        Return the job, or None if neither applied."""
    def commit_item(self, job_id: UUID, index: int) -> None:
        """Set next_item and progress to index + 1."""
    def finish(self, job_id: UUID, status: JobStatus, error: str | None, failed_item: int | None) -> None: ...
    def requeue(self, job_id: UUID, stale_before: datetime) -> Job | None:
        """Atomically move FAILED, or RUNNING with updated_at < stale_before, to QUEUED and
        clear error and failed_item."""


class JobQueue(Protocol):
    def enqueue(self, job_id: UUID) -> None: ...


class JobService:
    def __init__(
        self,
        repo: JobRepository,
        queue: JobQueue,
        handlers: dict[str, JobHandler],
        stale_after: timedelta = timedelta(minutes=30),
        now=lambda: datetime.now(UTC),
    ) -> None:
        self.repo, self.queue, self.handlers = repo, queue, handlers
        self.stale_after, self.now = stale_after, now

    def _stale_before(self) -> datetime:
        return self.now() - self.stale_after

    def submit(
        self,
        type: str,
        payload: dict[str, Any],
        created_by: UUID | None = None,
        project_id: UUID | None = None,
    ) -> Job:
        total = self.handlers[type].total(payload)
        job = self.repo.create(
            Job(uuid4(), type, JobStatus.QUEUED, 0, total, None, created_by, project_id, payload)
        )
        try:
            self.queue.enqueue(job.id)
        except Exception as exc:
            # No task exists, so leave the job FAILED where resume can retry it.
            self.repo.finish(job.id, JobStatus.FAILED, f"enqueue failed: {exc}", 0)
            raise
        return job

    def get(self, job_id: UUID) -> Job:
        job = self.repo.get(job_id)
        if job is None:
            raise JobNotFound(str(job_id))
        return job

    def resume(self, job_id: UUID) -> Job:
        job = self.get(job_id)
        requeued = self.repo.requeue(job_id, self._stale_before())
        if requeued is None:
            raise JobNotResumable(
                f"job is {job.status.value}, only FAILED or abandoned RUNNING jobs can be resumed"
            )
        try:
            self.queue.enqueue(job_id)
        except Exception as exc:
            self.repo.finish(job_id, JobStatus.FAILED, f"enqueue failed: {exc}", requeued.next_item)
            raise
        return requeued

    def run(self, job_id: UUID) -> Job:
        """Run a queued job from its cursor. Safe against duplicate Cloud Tasks deliveries:
        a job that is not QUEUED (or abandoned RUNNING) is returned unchanged."""
        claimed = self.repo.claim(job_id, self._stale_before())
        if claimed is None:
            return self.get(job_id)
        index = claimed.next_item
        try:
            handler = self.handlers[claimed.type]
            while index < claimed.total:
                handler.process_item(index, claimed.payload)
                self.repo.commit_item(job_id, index)
                index += 1
            self.repo.finish(job_id, JobStatus.COMPLETED, None, None)
        except Exception as exc:  # noqa: BLE001 - any failure must be recorded, never left RUNNING
            self.repo.finish(job_id, JobStatus.FAILED, f"{type(exc).__name__}: {exc}", index)
        return self.get(job_id)


class InMemoryJobRepository:
    def __init__(self) -> None:
        self.jobs: dict[UUID, Job] = {}
        self.updated: dict[UUID, datetime] = {}

    def _touch(self, job_id: UUID) -> None:
        self.updated[job_id] = datetime.now(UTC)

    def _claimable(self, job: Job | None, stale_before: datetime, status: JobStatus) -> bool:
        if job is None:
            return False
        if job.status == status:
            return True
        return job.status == JobStatus.RUNNING and self.updated[job.id] < stale_before

    def create(self, job: Job) -> Job:
        self.jobs[job.id] = job
        self._touch(job.id)
        return job

    def get(self, job_id: UUID) -> Job | None:
        return self.jobs.get(job_id)

    def claim(self, job_id: UUID, stale_before: datetime) -> Job | None:
        job = self.jobs.get(job_id)
        if not self._claimable(job, stale_before, JobStatus.QUEUED):
            return None
        self.jobs[job_id] = replace(job, status=JobStatus.RUNNING)
        self._touch(job_id)
        return self.jobs[job_id]

    def commit_item(self, job_id: UUID, index: int) -> None:
        self.jobs[job_id] = replace(self.jobs[job_id], next_item=index + 1, progress=index + 1)
        self._touch(job_id)

    def finish(self, job_id, status, error, failed_item) -> None:
        self.jobs[job_id] = replace(
            self.jobs[job_id], status=status, error=error, failed_item=failed_item
        )
        self._touch(job_id)

    def requeue(self, job_id: UUID, stale_before: datetime) -> Job | None:
        job = self.jobs.get(job_id)
        if not self._claimable(job, stale_before, JobStatus.FAILED):
            return None
        self.jobs[job_id] = replace(job, status=JobStatus.QUEUED, error=None, failed_item=None)
        self._touch(job_id)
        return self.jobs[job_id]
