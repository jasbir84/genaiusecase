"""Job queue adapters. ``FakeJobQueue`` is for tests; ``CloudTasksJobQueue`` pushes to the worker."""
import json
from uuid import UUID

from app.config import Settings


class FakeJobQueue:
    """Records enqueued job ids. ``drain`` hands them to a runner, like Cloud Tasks delivery."""

    def __init__(self) -> None:
        self.enqueued: list[UUID] = []

    def enqueue(self, job_id: UUID) -> None:
        self.enqueued.append(job_id)

    def drain(self, run) -> None:
        while self.enqueued:
            run(self.enqueued.pop(0))


class CloudTasksJobQueue:
    """Creates an HTTP task that POSTs ``{"job_id": ...}`` to the worker with an OIDC token
    for the ``rfp-tasks`` service account. Needs the ``gcp`` extra."""

    def __init__(self, settings: Settings) -> None:
        settings.require_gcp()
        self.settings = settings

    def enqueue(self, job_id: UUID) -> None:
        from google.cloud import tasks_v2

        s = self.settings
        client = tasks_v2.CloudTasksClient()
        parent = client.queue_path(s.gcp_project_id, s.gcp_region, s.tasks_queue_name)
        client.create_task(
            parent=parent,
            task={
                "http_request": {
                    "http_method": tasks_v2.HttpMethod.POST,
                    "url": f"{s.worker_url}/tasks/run",
                    "headers": {"Content-Type": "application/json"},
                    "body": json.dumps({"job_id": str(job_id)}).encode(),
                    "oidc_token": {
                        "service_account_email": s.tasks_service_account_email,
                        "audience": s.worker_url,
                    },
                }
            },
        )
