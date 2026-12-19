"""Local backend for the Playwright flows (task 15.2). Not a production entry point.

Serves the real FastAPI app on PostgreSQL (``TEST_DATABASE_URL``, pgvector) with the fakes from
``tests/integration/support.py``: recorded LLM, deterministic embeddings, disk object storage, an
in-process job queue (drained by a background thread) and a fake PDF converter. Identity is the
local test IAP setup: the header ``X-Goog-IAP-JWT-Assertion`` carries ``e2e-consultant``,
``e2e-reviewer`` or ``e2e-admin``. No Google Cloud call is made.

Run from ``backend/``:  TEST_DATABASE_URL=... python -m tests.e2e_server
Env: ``E2E_BACKEND_PORT`` (default 8000), ``E2E_ARTIFACT_DIR`` (where the sample RFP is written).
"""
import os
import tempfile
import threading
import time
from pathlib import Path

import uvicorn

from app.services.access_control import Role
from tests.integration.support import E2E, fixture_bytes, make_rfp_docx

TOKENS = {"e2e-consultant": Role.CONSULTANT, "e2e-reviewer": Role.REVIEWER, "e2e-admin": Role.ADMIN}


def build() -> E2E:
    url = os.environ["TEST_DATABASE_URL"]
    env = E2E(url, Path(tempfile.mkdtemp(prefix="rfp-e2e-")))
    for token, role in TOKENS.items():
        env.client.app.state.token_verifier.tokens[token] = env.users[role].email
    for name in ("kb_hosting.md", "kb_support.md"):
        r = env.ingest(name, fixture_bytes(name), category="security_compliance",
                       industry="finance", effective_date="2024-05-01")
        assert r.status_code == 201, r.text
    out = Path(os.environ.get("E2E_ARTIFACT_DIR", tempfile.mkdtemp(prefix="rfp-e2e-art-")))
    out.mkdir(parents=True, exist_ok=True)
    (out / "rfp.docx").write_bytes(make_rfp_docx())
    return env


def main() -> None:
    env = build()

    def drain_forever() -> None:
        while True:
            try:
                env.drain()
            except Exception as exc:  # a failed job is recorded on the job; keep serving
                print(f"job error: {exc}", flush=True)
            time.sleep(0.2)

    threading.Thread(target=drain_forever, daemon=True).start()
    uvicorn.run(env.client.app, host="127.0.0.1", port=int(os.environ.get("E2E_BACKEND_PORT", "8000")))


if __name__ == "__main__":
    main()
