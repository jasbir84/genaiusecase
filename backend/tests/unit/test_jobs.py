"""Job queue, worker endpoint, status API, and Property 26."""
from uuid import uuid4

from fastapi.testclient import TestClient
from hypothesis import given, strategies as st

from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.repositories import (
    InMemoryAuditRepository,
    InMemoryProjectRepository,
    InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditService
from app.services.jobs import InMemoryJobRepository, JobService, JobStatus
from app.worker import create_worker_app


class RecordingHandler:
    """Items complete into ``done``. Items in ``fail_once`` raise the first time they are tried."""

    def __init__(self, n: int, fail_once: set[int] = frozenset()) -> None:
        self.n, self.fail_once = n, set(fail_once)
        self.done: list[int] = []
        self.attempts: list[int] = []

    def total(self, payload):
        return self.n

    def process_item(self, index, payload):
        self.attempts.append(index)
        if index in self.fail_once:
            self.fail_once.discard(index)
            raise RuntimeError(f"boom at {index}")
        self.done.append(index)


def make_service(handler):
    queue = FakeJobQueue()
    return JobService(InMemoryJobRepository(), queue, {"t": handler}), queue


@given(
    n=st.integers(1, 30),
    failures=st.sets(st.integers(0, 29), min_size=1, max_size=5),
)
def test_property_26_failed_jobs_keep_completed_work_and_resume_without_repetition(n, failures):
    # Feature: rfp-analysis-proposal-platform, Property 26: Failed jobs keep completed work and resume without repetition
    pending = sorted(f for f in failures if f < n) or [0]
    handler = RecordingHandler(n, set(pending))
    service, queue = make_service(handler)
    job = service.submit("t", {})
    queue.drain(service.run)
    for k in pending:
        job = service.get(job.id)
        assert job.status == JobStatus.FAILED and job.failed_item == k
        assert "boom" in job.error
        # work before k is retained and progress reports it
        assert job.progress == job.next_item == k
        assert handler.done == list(range(k))
        attempts_before = len(handler.attempts)
        service.resume(job.id)
        queue.drain(service.run)
        # the resumed run starts at k, never earlier
        assert handler.attempts[attempts_before] == k
    job = service.get(job.id)
    assert job.status == JobStatus.COMPLETED and job.progress == job.total == n
    assert job.error is None and job.failed_item is None
    # every item completed exactly once, in order
    assert handler.done == list(range(n))


def test_resume_only_for_failed_jobs_and_duplicate_delivery_is_noop():
    handler = RecordingHandler(3)
    service, queue = make_service(handler)
    job = service.submit("t", {})
    assert service.run(job.id).status == JobStatus.COMPLETED
    assert service.run(job.id).status == JobStatus.COMPLETED  # duplicate delivery
    assert handler.done == [0, 1, 2]
    import pytest
    from app.services.jobs import JobNotResumable

    with pytest.raises(JobNotResumable):
        service.resume(job.id)


def test_zero_item_job_completes():
    service, _ = make_service(RecordingHandler(0))
    job = service.submit("t", {})
    assert service.run(job.id).status == JobStatus.COMPLETED


def test_worker_endpoint_requires_task_service_account_and_runs_job():
    handler = RecordingHandler(2, {1})
    service, queue = make_service(handler)
    job = service.submit("t", {})
    app = create_worker_app()
    app.state.job_service = service
    app.state.task_token_verifier = FakeTokenVerifier(
        {"good": app.state.settings.tasks_service_account_email if app.state.settings else
         "REPLACE_WITH_TASKS_SERVICE_ACCOUNT_EMAIL", "other": "someone@example.com"}
    )
    client = TestClient(app)
    body = {"job_id": str(job.id)}
    assert client.post("/tasks/run", json=body).status_code == 401
    assert client.post("/tasks/run", json=body, headers={"Authorization": "Bearer nope"}).status_code == 401
    assert client.post("/tasks/run", json=body, headers={"Authorization": "Bearer other"}).status_code == 403
    r = client.post("/tasks/run", json=body, headers={"Authorization": "Bearer good"})
    assert r.status_code == 200 and r.json()["status"] == "FAILED"
    r = client.post("/tasks/run", json={"job_id": str(uuid4())}, headers={"Authorization": "Bearer good"})
    assert r.json() == {"status": "NOT_FOUND"}


def test_job_status_and_resume_endpoints():
    owner = User(uuid4(), "o@example.com", "o", Role.CONSULTANT)
    stranger = User(uuid4(), "s@example.com", "s", Role.CONSULTANT)
    admin = User(uuid4(), "a@example.com", "a", Role.ADMIN)
    users = [owner, stranger, admin]
    handler = RecordingHandler(3, {2})
    service, queue = make_service(handler)
    job = service.submit("t", {}, created_by=owner.id)
    queue.drain(service.run)
    app = create_app()
    app.state.audit_service = AuditService(InMemoryAuditRepository())
    app.state.user_repository = InMemoryUserRepository(users)
    app.state.project_repository = InMemoryProjectRepository()
    app.state.token_verifier = FakeTokenVerifier({f"tok-{u.id}": u.email for u in users})
    app.state.job_service = service
    c = TestClient(app)
    h = lambda u: {"Authorization": f"Bearer tok-{u.id}"}  # noqa: E731

    r = c.get(f"/jobs/{job.id}", headers=h(owner))
    assert r.status_code == 200
    assert r.json()["status"] == "FAILED" and r.json()["progress"] == 2 and r.json()["total"] == 3
    assert r.json()["failed_item"] == 2
    assert c.get(f"/jobs/{job.id}", headers=h(admin)).status_code == 200
    assert c.get(f"/jobs/{job.id}", headers=h(stranger)).status_code == 403
    assert c.get(f"/jobs/{uuid4()}", headers=h(owner)).status_code == 404
    assert c.get(f"/jobs/{job.id}").status_code == 401

    assert c.post(f"/jobs/{job.id}/resume", headers=h(stranger)).status_code == 403
    r = c.post(f"/jobs/{job.id}/resume", headers=h(owner))
    assert r.status_code == 202 and r.json()["status"] == "QUEUED"
    assert c.post(f"/jobs/{job.id}/resume", headers=h(owner)).status_code == 409
    queue.drain(service.run)
    assert c.get(f"/jobs/{job.id}", headers=h(owner)).json()["status"] == "COMPLETED"
    assert handler.done == [0, 1, 2]


# --- failure paths outside process_item, stale RUNNING recovery, enqueue failure ---
import sys  # noqa: E402
import threading  # noqa: E402
import types  # noqa: E402
from datetime import datetime, timedelta, UTC  # noqa: E402
import pytest  # noqa: E402
from app.config import Settings  # noqa: E402
from app.infrastructure.job_queue import CloudTasksJobQueue  # noqa: E402


class FlakyCommitRepo(InMemoryJobRepository):
    def __init__(self, fail_at: int) -> None:
        super().__init__()
        self.fail_at, self.armed = fail_at, True

    def commit_item(self, job_id, index):
        if index == self.fail_at and self.armed:
            self.armed = False
            raise ConnectionError("db down")
        super().commit_item(job_id, index)


def test_commit_item_failure_records_failed_and_resume_repeats_only_that_item():
    handler = RecordingHandler(3)
    queue = FakeJobQueue()
    service = JobService(FlakyCommitRepo(1), queue, {"t": handler})
    job = service.submit("t", {})
    queue.drain(service.run)
    job = service.get(job.id)
    assert job.status == JobStatus.FAILED and job.failed_item == 1 and job.next_item == 1
    service.resume(job.id)
    queue.drain(service.run)
    # at-least-once for the item whose commit failed: item 1 ran twice, nothing else repeated
    assert handler.done == [0, 1, 1, 2]
    assert service.get(job.id).status == JobStatus.COMPLETED


def test_unknown_job_type_fails_instead_of_staying_running():
    service, queue = make_service(RecordingHandler(1))
    job = service.submit("t", {})
    service.handlers.clear()
    result = service.run(job.id)
    assert result.status == JobStatus.FAILED and "KeyError" in result.error


def test_abandoned_running_job_is_reclaimed_by_retry_and_resumable():
    clock = [datetime.now(UTC)]
    handler = RecordingHandler(3)
    repo, queue = InMemoryJobRepository(), FakeJobQueue()
    service = JobService(repo, queue, {"t": handler}, stale_after=timedelta(minutes=10),
                         now=lambda: clock[0])
    job = service.submit("t", {})
    # simulate a worker that claimed, committed item 0, then died
    repo.claim(job.id, datetime.min.replace(tzinfo=UTC))
    repo.commit_item(job.id, 0)
    handler.done.append(0)
    repo.updated[job.id] = datetime.now(UTC)
    assert service.run(job.id).status == JobStatus.RUNNING  # fresh: duplicate delivery is a no-op
    with pytest.raises(Exception):
        service.resume(job.id)
    clock[0] = datetime.now(UTC) + timedelta(minutes=11)
    assert service.run(job.id).status == JobStatus.COMPLETED  # Cloud Tasks retry reclaims it
    assert handler.done == [0, 1, 2]
    # resume also accepts an abandoned RUNNING job
    job2 = service.submit("t", {})
    repo.claim(job2.id, datetime.min.replace(tzinfo=UTC))
    repo.updated[job2.id] = datetime.now(UTC) - timedelta(hours=1)
    assert service.resume(job2.id).status == JobStatus.QUEUED


def test_concurrent_double_claim_runs_each_item_once():
    handler = RecordingHandler(20)
    service, _ = make_service(handler)
    job = service.submit("t", {})
    threads = [threading.Thread(target=service.run, args=(job.id,)) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert handler.done == list(range(20))


class BrokenQueue:
    def enqueue(self, job_id):
        raise OSError("tasks down")


def test_enqueue_failure_leaves_job_failed_and_resumable():
    repo, good = InMemoryJobRepository(), FakeJobQueue()
    service = JobService(repo, BrokenQueue(), {"t": RecordingHandler(2)})
    with pytest.raises(OSError):
        service.submit("t", {})
    (job,) = repo.jobs.values()
    assert job.status == JobStatus.FAILED and "enqueue failed" in job.error
    service.queue = good
    service.resume(job.id)
    good.drain(service.run)
    assert service.get(job.id).status == JobStatus.COMPLETED
    # resume with a broken queue reverts to FAILED instead of a stuck QUEUED job
    j2 = service.submit("t", {})
    service.repo.finish(j2.id, JobStatus.FAILED, "x", 0)
    service.queue = BrokenQueue()
    with pytest.raises(OSError):
        service.resume(j2.id)
    assert service.get(j2.id).status == JobStatus.FAILED


def test_cloud_tasks_queue_builds_oidc_http_task(monkeypatch):
    created = {}

    class Client:
        def queue_path(self, project, region, name):
            return f"projects/{project}/locations/{region}/queues/{name}"

        def create_task(self, parent, task):
            created.update(parent=parent, task=task)

    tasks_v2 = types.SimpleNamespace(CloudTasksClient=Client, HttpMethod=types.SimpleNamespace(POST="POST"))
    google = types.ModuleType("google"); cloud = types.ModuleType("google.cloud")
    cloud.tasks_v2 = tasks_v2; google.cloud = cloud
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.cloud", cloud)
    monkeypatch.setitem(sys.modules, "google.cloud.tasks_v2", tasks_v2)
    settings = Settings(gcp_project_id="p", gcp_region="r", worker_url="https://w.example",
                        tasks_service_account_email="tasks@p.iam.gserviceaccount.com")
    jid = uuid4()
    CloudTasksJobQueue(settings).enqueue(jid)
    req = created["task"]["http_request"]
    assert created["parent"] == "projects/p/locations/r/queues/rfp-jobs"
    assert req["url"] == "https://w.example/tasks/run" and str(jid) in req["body"].decode()
    assert req["oidc_token"] == {"service_account_email": "tasks@p.iam.gserviceaccount.com",
                                 "audience": "https://w.example"}
