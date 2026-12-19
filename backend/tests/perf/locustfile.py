"""Locust smoke test for the Requirement 14 targets (14.2, 14.3, 14.6). Local, fake providers.

Not evidence of production performance; see README.md. Each simulated user owns a project and
mixes retrieval (target < 3 s) with draft generation (target < 30 s, one new Requirement each).
"""
import itertools

from locust import HttpUser, between, events, task

RETRIEVAL_LIMIT_MS = 3_000
DRAFT_LIMIT_MS = 30_000
HEADERS = {"X-Goog-IAP-JWT-Assertion": "e2e-consultant"}  # local test token, not a credential
QUERIES = ["ISO 27001 certified hosting", "encrypt customer data at rest", "24/7 telephone support"]
_counter = itertools.count()


class Consultant(HttpUser):
    wait_time = between(0.5, 1.5)

    def on_start(self) -> None:
        self.client.headers.update(HEADERS)
        r = self.client.post("/projects", json={"name": f"perf {next(_counter)}",
                                                "customer_name": "Perf"})
        self.project_id = r.json()["id"]

    @task(4)
    def retrieve(self) -> None:
        q = QUERIES[next(_counter) % len(QUERIES)]
        with self.client.post("/retrieve", json={"query": q, "k": 10}, name="retrieve",
                              catch_response=True) as r:
            if r.status_code != 200:
                r.failure(f"status {r.status_code}")
            elif r.elapsed.total_seconds() * 1000 > RETRIEVAL_LIMIT_MS:
                r.failure("retrieval over 3 s")

    @task(1)
    def draft(self) -> None:
        r = self.client.post(f"/projects/{self.project_id}/requirements", name="add requirement",
                             json={"text": f"The vendor shall provide ISO 27001 certified hosting (ref {next(_counter)}).",
                                   "type": "functional", "mandatory": True})
        if r.status_code != 201:
            return
        with self.client.post(f"/requirements/{r.json()['id']}/draft", json={}, name="draft",
                              catch_response=True) as d:
            if d.status_code != 201:
                d.failure(f"status {d.status_code}")
            elif d.elapsed.total_seconds() * 1000 > DRAFT_LIMIT_MS:
                d.failure("draft over 30 s")


@events.quitting.add_listener
def _check_targets(environment, **_kw) -> None:
    stats = environment.stats
    limits = {("retrieve", "POST"): RETRIEVAL_LIMIT_MS, ("draft", "POST"): DRAFT_LIMIT_MS}
    bad = stats.total.num_failures > 0
    for key, limit in limits.items():
        entry = stats.entries.get(key)
        if entry is None or entry.num_requests == 0 or entry.get_response_time_percentile(0.95) > limit:
            bad = True
    if bad:
        environment.process_exit_code = 1
