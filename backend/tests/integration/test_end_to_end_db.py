"""End-to-end flows against PostgreSQL with pgvector and local object storage (task 15.1).

Skipped unless TEST_DATABASE_URL points at a disposable database whose role can create extensions
and roles (same rule as test_schema_db.py). LLM replies and Document AI pages are recorded fixtures
(tests/integration/fixtures); embeddings, object storage, the job queue, identity and the PDF
converter are local fakes behind the production interfaces. No Google Cloud call is made.

Requirements covered: 1.2, 2.1, 2.4, 5.1, 6.5, 7.1, 7.3, 7.8, 11.4, 11.5, 11.6, 12.1.
"""
import io
import os
import shutil
from uuid import UUID, uuid4

import psycopg
import pytest
from docx import Document

from app.services.access_control import Role
from app.services.proposal import LibreOfficeConverter
from tests.integration.support import (
    E2E, PDF_BYTES, DownEmbedder, fixture_bytes, make_rfp_docx, recorded_pdf_extractor,
)

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]

HOSTING = "ISO 27001 certified hosting"
ENCRYPT = "encrypt all customer data at rest"
SUPPORT = "24/7 telephone support"
DOCX_MAGIC = b"PK\x03\x04"


@pytest.fixture
def env(tmp_path):
    return E2E(URL, tmp_path)


def upload_and_parse(env: E2E, name="rfp.docx", data=None) -> str:
    pid = env.create_project()
    r = env.upload(pid, name, data or make_rfp_docx())
    assert r.status_code == 202, r.text
    env.drain()  # parse job, then the extraction job it queues
    return pid


def ingest_kb(env: E2E) -> None:
    for name in ("kb_hosting.md", "kb_support.md"):
        r = env.ingest(name, fixture_bytes(name), category="security_compliance",
                       industry="finance", effective_date="2024-05-01")
        assert r.status_code == 201, r.text


def approve(env: E2E, requirement_id: str) -> dict:
    draft = env.generate(requirement_id).json()
    version = env.client.get(f"/drafts/{draft['id']}", headers=env.h()).json()["current_version_id"]
    body = {"expected_version_id": version}
    assert env.client.post(f"/drafts/{draft['id']}/submit", json=body, headers=env.h()).status_code == 200
    r = env.client.post(f"/drafts/{draft['id']}/approve", json=body, headers=env.h(Role.REVIEWER))
    assert r.status_code == 200, r.text
    return r.json()


# --- Authentication (1.2 is the upload that follows it, 12.1 is this) --------------------------
def test_authentication_examples(env):
    c = env.client
    assert c.get("/projects").status_code == 401  # no credentials
    assert c.get("/projects", headers={"Authorization": "Bearer nope"}).status_code == 401
    assert c.get("/me", headers={"Authorization": "Bearer nope"}).headers["www-authenticate"] == "Bearer"
    uid = env.users[Role.CONSULTANT].id
    # behind IAP the signed assertion header is verified the same way
    assert c.get("/me", headers={"X-Goog-IAP-JWT-Assertion": f"tok-{uid}"}).json()["id"] == str(uid)
    assert c.get("/me", headers=env.h()).json()["role"] == "CONSULTANT"
    # a valid identity with no account is refused and the refusal is audited
    env.client.app.state.token_verifier.tokens["tok-ghost"] = f"ghost-{uuid4()}@example.com"
    r = c.get("/me", headers={"Authorization": "Bearer tok-ghost"})
    assert r.status_code == 403
    assert any("unknown user" in str(a["details"]) for a in env.actions("ACCESS_DENIED"))
    # roles are enforced against the database user row
    assert env.ingest("kb_support.md", fixture_bytes("kb_support.md"),
                      role=Role.CONSULTANT).status_code == 403


# --- Upload, parse and extraction (1.2, 2.1) ---------------------------------------------------
def test_upload_to_parse_and_extraction(env):
    pid = upload_and_parse(env)
    (f,) = env.client.get(f"/projects/{pid}/files", headers=env.h()).json()
    assert (f["format"], f["parse_status"], f["failure_reason"]) == ("DOCX", "PARSED", None)
    assert env.store.keys() and env.store.keys()[0].endswith("rfp.docx")  # 1.2: the file is stored
    (outline,) = env.client.get(f"/projects/{pid}/outline", headers=env.h()).json()
    assert [s["title"] for s in outline["sections"]] == ["Overview", "Hosting", "Security", "Support"]
    reqs = {r["original_text"]: r for r in env.requirements(pid)}
    assert len(reqs) == 3
    hosting = reqs["The vendor shall provide ISO 27001 certified hosting."]
    assert (hosting["type"], hosting["mandatory"], hosting["source"]["section_title"]) == (
        "compliance", True, "Hosting")
    optional = reqs["The vendor should provide 24/7 telephone support."]
    assert optional["mandatory"] is False
    summary = {i["key"]: i for i in env.client.get(f"/projects/{pid}/summary", headers=env.h()).json()}
    assert "certified cloud platform" in summary["objective"]["value"]
    assert summary["objective"]["source"]["section_title"] == "Overview"
    assert summary["contract_terms"]["found"] is False  # 4.3: items the RFP lacks are marked
    with psycopg.connect(env.url) as conn:  # the results are in PostgreSQL, not in memory
        count = conn.execute("SELECT count(*) FROM requirements WHERE project_id = %s", (pid,)).fetchone()
    assert count == (3,)


def test_pdf_upload_applies_ocr_to_pages_without_text(env):
    pid = upload_and_parse(env, "scan.pdf", PDF_BYTES)
    (f,) = env.client.get(f"/projects/{pid}/files", headers=env.h()).json()
    assert f["format"] == "PDF" and f["parse_status"] == "PARSED"
    assert f["unreadable_pages"] == [3]  # blank page: OCR found nothing (2.4)
    assert env.pdf.ocr_calls == [[2, 3]]  # only the pages with no layout text went to OCR
    (outline,) = env.client.get(f"/projects/{pid}/outline", headers=env.h()).json()
    assert [(s["title"], s["page_or_sheet"]) for s in outline["sections"]] == [
        ("Overview", "Page 1"), ("Hosting", "Page 2")]  # page 2 text came from OCR
    assert [r["original_text"] for r in env.requirements(pid)] == [
        "The vendor shall provide ISO 27001 certified hosting."]


def test_unusable_uploads_are_refused_or_recorded_as_failed_without_parsing(env):
    pid = env.create_project()
    assert env.upload(pid, "a.txt", b"hello").status_code == 415  # unsupported format
    for name, data in (("b.pdf", PDF_BYTES.replace(b"%%EOF", b"")),  # corrupt
                       ("c.pdf", PDF_BYTES.replace(b"trailer", b"/Encrypt trailer"))):  # password
        r = env.upload(pid, name, data)
        assert r.status_code == 422 and r.json()["detail"]["parse_status"] == "FAILED"
    files = env.client.get(f"/projects/{pid}/files", headers=env.h()).json()
    assert [(f["name"], f["parse_status"]) for f in files] == [("b.pdf", "FAILED"), ("c.pdf", "FAILED")]
    assert all(f["failure_reason"] for f in files)
    assert env.queue.enqueued == [] and env.store.keys() == []  # nothing stored or queued


# --- Ingestion and retrieval (5.1, 6.5) --------------------------------------------------------
def test_ingestion_to_retrieval_and_ingestion_rules(env):
    ingest_kb(env)
    docs = env.client.get("/kb/documents", headers=env.h(Role.ADMIN)).json()
    assert {d["name"] for d in docs} == {"kb_hosting.md", "kb_support.md"}
    with psycopg.connect(env.url) as conn:
        n, dims = conn.execute(
            "SELECT count(*), max(vector_dims(embedding)) FROM passages").fetchone()
    assert n >= 2 and dims == 768  # passages are indexed with embeddings (5.1)

    r = env.client.post("/retrieve", json={"query": "ISO 27001 hosting certification"},
                        headers=env.h())
    body = r.json()
    assert r.status_code == 200 and body["message"] is None
    assert body["passages"][0]["document_name"] == "kb_hosting.md"
    assert "ISO 27001" in body["passages"][0]["text"] and 0 < body["passages"][0]["score"] <= 1
    # filters are applied in SQL
    r = env.client.post("/retrieve", json={"query": "support desk", "industry": "healthcare"},
                        headers=env.h())
    assert r.json()["passages"] == []

    # ingestion rules: duplicates, categories, formats, access, failure
    dup = env.ingest("copy.md", fixture_bytes("kb_support.md"))
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert len(env.client.get("/kb/documents", headers=env.h(Role.ADMIN)).json()) == 2
    assert env.ingest("x.md", b"# x\n\ntext", category="nonsense").status_code == 422
    assert env.ingest("x.bin", b"\x00\x01\x02binary").status_code in (415, 422)
    assert env.ingest("y.md", b"# y\n\nother", role=Role.REVIEWER).status_code == 403
    assert env.actions("KB_DOCUMENT_INGESTED") and env.actions("KB_DOCUMENT_DUPLICATE_SKIPPED")


def test_embedding_outage_marks_the_document_failed(tmp_path):
    env = E2E(URL, tmp_path, ingest_embedder=DownEmbedder())
    r = env.ingest("kb_support.md", fixture_bytes("kb_support.md"))
    assert r.status_code == 422 and "embedding" in r.json()["failure_reason"].lower()
    (doc,) = env.client.get("/kb/documents", headers=env.h(Role.ADMIN)).json()
    assert doc["status"] == "FAILED" and doc["failure_reason"]
    assert env.actions("KB_DOCUMENT_FAILED")


def test_empty_retrieval_returns_the_no_knowledge_message(tmp_path):
    env = E2E(URL, tmp_path, threshold=0.9)  # only a passage that ranks first in both lists passes
    ingest_kb(env)
    r = env.client.post("/retrieve", json={"query": "quantum teleportation"}, headers=env.h())
    assert r.json() == {"passages": [], "message": "No relevant knowledge found.", "notice": None}
    r = env.client.post("/retrieve", json={"query": "   "}, headers=env.h())
    assert r.status_code == 422


# --- Generation to approval (7.1, 7.3, 7.8) ----------------------------------------------------
def test_generation_to_approval_with_citations(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    rid = env.requirement_id(pid, HOSTING)
    r = env.generate(rid)
    assert r.status_code == 201, r.text
    draft = r.json()
    assert draft["status"] == "DRAFT" and draft["confidence"] in {"HIGH", "MEDIUM", "LOW"}
    assert len(draft["citation_passage_ids"]) == 1 and draft["suggested_compliance"] == "COMPLIANT"
    assert "holds ISO 27001 certification" in draft["text"]
    assert env.generate(rid).status_code == 409  # one draft per requirement

    detail = env.client.get(f"/drafts/{draft['id']}", headers=env.h()).json()
    (citation,) = detail["citations"]
    cited = env.client.get(f"/citations/{citation['id']}", headers=env.h()).json()
    assert cited["source_document"]["name"] == "kb_hosting.md" and cited["effective_date"] == "2024-05-01"
    assert "ISO 27001" in cited["passage_text"] and cited["stale_citation"] is False

    body = {"expected_version_id": detail["current_version_id"]}
    assert env.client.post(f"/drafts/{draft['id']}/submit", json=body, headers=env.h()).json()[
        "status"] == "IN_REVIEW"
    denied = env.client.post(f"/drafts/{draft['id']}/approve", json=body, headers=env.h())
    assert denied.status_code == 403  # a Consultant cannot approve (12.x)
    done = env.client.post(f"/drafts/{draft['id']}/approve", json=body, headers=env.h(Role.REVIEWER))
    assert done.status_code == 200 and done.json()["status"] == "APPROVED"
    assert env.actions("DRAFT_GENERATED") and env.actions("DRAFT_APPROVED")
    stored = env.generator.drafts.get_for_requirement(UUID(rid))
    assert stored.status.value == "APPROVED"  # read back from PostgreSQL


def test_batch_generation_fills_the_requirements_without_drafts(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    env.generate(env.requirement_id(pid, HOSTING))
    r = env.client.post(f"/projects/{pid}/drafts/batch", json={}, headers=env.h())
    assert r.status_code == 202 and r.json()["total"] == 2
    env.drain()
    job = env.client.get(f"/jobs/{r.json()['job_id']}", headers=env.h()).json()
    assert (job["status"], job["progress"]) == ("COMPLETED", 2)
    assert env.llm.count("You write the technical answer") == 3  # the first draft was not redone


def test_no_supporting_passage_gives_the_fixed_draft_without_calling_the_llm(tmp_path):
    env = E2E(URL, tmp_path, threshold=0.9)
    ingest_kb(env)
    pid = env.create_project()
    env.client.post(f"/projects/{pid}/requirements", headers=env.h(), json={
        "text": "Quantum teleportation of cargo between orbital stations", "type": "functional",
        "mandatory": True})
    rid = env.requirements(pid)[0]["id"]
    draft = env.generate(rid).json()
    assert draft["status"] == "DRAFT" and draft["citation_passage_ids"] == []
    assert "No supporting knowledge was found" in draft["text"]  # 7.3
    assert draft["confidence"] == "LOW"
    assert env.llm.count("You write the technical answer") == 0


def test_llm_failure_marks_the_draft_failed_and_retry_repairs_it(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    rid = env.requirement_id(pid, ENCRYPT)
    env.llm.fail_next = 1
    failed = env.generate(rid).json()
    assert failed["status"] == "FAILED" and failed["can_retry"] is True and failed["text"] == ""
    assert env.actions("DRAFT_GENERATION_FAILED")
    retried = env.generate(rid)  # 7.8: the Consultant retries
    assert retried.status_code == 201 and retried.json()["id"] == failed["id"]
    assert retried.json()["status"] == "DRAFT" and "AES-256" in retried.json()["text"]
    with psycopg.connect(env.url) as conn:
        (n,) = conn.execute("SELECT count(*) FROM draft_responses WHERE requirement_id = %s",
                            (rid,)).fetchone()
    assert n == 1


def test_llm_outage_during_extraction_fails_the_job_and_resume_finishes_it(env):
    pid = env.create_project()
    env.llm.fail_next = 1
    assert env.upload(pid, "rfp.docx", make_rfp_docx()).status_code == 202
    env.drain()
    (f,) = env.client.get(f"/projects/{pid}/files", headers=env.h()).json()
    assert f["parse_status"] == "PARSED"  # parsing succeeded, extraction did not
    with psycopg.connect(env.url) as conn:
        (job_id, status) = conn.execute(
            "SELECT id, status FROM jobs WHERE project_id = %s AND type = 'extract'", (pid,)
        ).fetchone()
    assert status == "FAILED"
    r = env.client.post(f"/jobs/{job_id}/resume", headers=env.h())
    assert r.status_code == 202
    env.drain()
    assert env.client.get(f"/jobs/{job_id}", headers=env.h()).json()["status"] == "COMPLETED"
    assert len(env.requirements(pid)) == 3


# --- Assembly to export (11.4, 11.5, 11.6) -----------------------------------------------------
def assemble(env: E2E, pid: str) -> dict:
    r = env.client.post(f"/projects/{pid}/proposal", json={}, headers=env.h())
    assert r.status_code == 201, r.text
    return r.json()


def test_assembly_to_docx_and_pdf_export(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    for fragment in (HOSTING, ENCRYPT, SUPPORT):
        approve(env, env.requirement_id(pid, fragment))
    proposal = assemble(env, pid)
    assert proposal["pending_requirement_ids"] == []
    sections = {s["key"]: s for s in proposal["sections"]}
    assert sections["executive_summary"]["text"].startswith("We propose a certified")
    assert len(sections["responses"]["responses"]) == 3

    r = env.client.post(f"/proposals/{proposal['id']}/export", json={"format": "docx"},
                        headers=env.h())
    assert r.status_code == 200 and r.content.startswith(DOCX_MAGIC)  # 11.4
    text = "\n".join(p.text for p in Document(io.BytesIO(r.content)).paragraphs)
    assert "Customer data is encrypted at rest with AES-256." in text
    assert "Executive summary" in text and "ISO 27001" in text

    r = env.client.post(f"/proposals/{proposal['id']}/export", json={"format": "pdf"},
                        headers=env.h())
    assert r.status_code == 200 and r.content.startswith(b"%PDF")  # 11.5
    assert r.headers["content-type"] == "application/pdf"
    assert env.converter.inputs and env.converter.inputs[0].startswith(DOCX_MAGIC)
    exports = env.export_store.keys()
    assert len(exports) == 2 and {k.rsplit(".", 1)[1] for k in exports} == {"docx", "pdf"}
    assert len(env.actions("PROPOSAL_EXPORTED")) == 2


def test_export_with_pending_requirements_is_blocked_until_confirmed(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    approve(env, env.requirement_id(pid, HOSTING))  # the other two stay pending
    proposal = assemble(env, pid)
    assert len(proposal["pending_requirement_ids"]) == 2
    url = f"/proposals/{proposal['id']}/export"
    r = env.client.post(url, json={"format": "docx"}, headers=env.h())
    assert r.status_code == 409  # 11.6
    detail = r.json()["detail"]
    assert detail["requires_confirmation"] is True
    assert {p["requirement_id"] for p in detail["pending"]} == set(proposal["pending_requirement_ids"])
    assert any(ENCRYPT in p["text"] for p in detail["pending"])
    assert env.export_store.keys() == []  # nothing was produced
    r = env.client.post(url, json={"format": "docx", "confirm_pending": True}, headers=env.h())
    assert r.status_code == 200 and r.content.startswith(DOCX_MAGIC)
    (entry,) = env.actions("PROPOSAL_EXPORTED")
    assert entry["details"]["pending"] == 2 and entry["details"]["confirmed_pending"] is True


def test_executive_summary_failure_leaves_a_note_and_regenerates(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    approve(env, env.requirement_id(pid, HOSTING))
    env.llm.fail_next = 1  # the executive summary call fails during assembly
    proposal = assemble(env, pid)
    summary = next(s for s in proposal["sections"] if s["key"] == "executive_summary")
    assert summary["text"] == "" and summary["note"]
    r = env.client.post(f"/proposals/{proposal['id']}/executive-summary", headers=env.h())
    assert r.status_code == 200
    again = next(s for s in r.json()["sections"] if s["key"] == "executive_summary")
    assert again["text"].startswith("We propose") and again["note"] == ""


@pytest.mark.skipif(shutil.which("soffice") is None,
                    reason="LibreOffice (soffice) is not installed; the PDF export is tested "
                           "with a fake converter behind the PdfConverter interface")
def test_real_libreoffice_pdf_conversion_of_an_assembled_proposal(env):
    pid = upload_and_parse(env)
    ingest_kb(env)
    approve(env, env.requirement_id(pid, HOSTING))
    env.client.app.state.pdf_converter = LibreOfficeConverter(shutil.which("soffice"))
    proposal = assemble(env, pid)
    r = env.client.post(f"/proposals/{proposal['id']}/export",
                        json={"format": "pdf", "confirm_pending": True}, headers=env.h())
    assert r.status_code == 200 and r.content.startswith(b"%PDF")


def test_recorded_pdf_fixture_is_a_3_page_scan():
    # guards the fixture the OCR test depends on
    pages = recorded_pdf_extractor().layout(b"")
    assert [p.number for p in pages] == [1, 2, 3] and [p.has_text for p in pages] == [True, False, False]
