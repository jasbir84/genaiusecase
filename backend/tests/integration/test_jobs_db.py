"""PostgresJobRepository against PostgreSQL. Same TEST_DATABASE_URL rules as test_schema_db.py."""
import os

import pytest

from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.migrate import apply_migrations
from app.infrastructure.repositories import PostgresJobRepository
from app.services.jobs import JobService, JobStatus

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]


class Flaky:
    def __init__(self):
        self.done, self.fail = [], True

    def total(self, payload):
        return payload["n"]

    def process_item(self, index, payload):
        if index == 2 and self.fail:
            self.fail = False
            raise RuntimeError("boom")
        self.done.append(index)


def test_fail_and_resume_in_postgres():
    apply_migrations(URL)
    h, q = Flaky(), FakeJobQueue()
    s = JobService(PostgresJobRepository(URL), q, {"t": h})
    job = s.submit("t", {"n": 5})
    q.drain(s.run)
    j = s.get(job.id)
    assert (j.status, j.failed_item, j.progress, h.done) == (JobStatus.FAILED, 2, 2, [0, 1])
    s.resume(job.id)
    q.drain(s.run)
    j = s.get(job.id)
    assert j.status == JobStatus.COMPLETED and j.progress == 5 and h.done == [0, 1, 2, 3, 4]
    assert s.run(job.id).status == JobStatus.COMPLETED and h.done == [0, 1, 2, 3, 4]


def test_stale_running_reclaim_and_concurrent_claim_in_postgres():
    import threading
    from datetime import UTC, datetime, timedelta

    apply_migrations(URL)
    h, q = Flaky(), FakeJobQueue()
    h.fail = False
    repo = PostgresJobRepository(URL)
    s = JobService(repo, q, {"t": h}, stale_after=timedelta(seconds=-1))
    # stale_after < 0 makes every RUNNING job abandoned: a second claim may take it over, so use
    # the repository directly for the concurrent claim with a real threshold.
    job = s.submit("t", {"n": 3})
    past = datetime.now(UTC) - timedelta(hours=1)
    results = []
    ts = [threading.Thread(target=lambda: results.append(repo.claim(job.id, past))) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert sum(r is not None for r in results) == 1
    # RUNNING with fresh updated_at is not claimable; with a future threshold it is
    assert repo.claim(job.id, past) is None
    assert repo.claim(job.id, datetime.now(UTC) + timedelta(minutes=1)) is not None
