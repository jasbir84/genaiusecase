"""Wiring for the end-to-end integration tests (task 15.1).

Real: FastAPI app, every service and job handler, PostgreSQL with pgvector (TEST_DATABASE_URL).
Fake, behind the production interfaces: object storage (files on local disk), the job queue
(in-process, drained by the test), the identity provider, the LLM (recorded replies), embeddings
(deterministic vectors), Document AI (recorded pages) and the PDF converter. No Google Cloud call is
made and no credential is needed.
"""
import io
import json
import re
from pathlib import Path
from uuid import UUID, uuid4

import docx
import psycopg
from fastapi.testclient import TestClient

from app.config import Settings
from app.infrastructure.documentai import FakePdfExtractor
from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.migrate import apply_migrations
from app.infrastructure.object_store import ObjectNotFound
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.providers.base import LLMResponse, ProviderError
from app.infrastructure.providers.fakes import FakeEmbeddingProvider
from app.infrastructure.repositories import (
    PostgresAuditRepository, PostgresDraftRepository, PostgresJobRepository,
    PostgresKnowledgeRepository, PostgresProjectRepository, PostgresRequirementRepository,
    PostgresSectionRepository, PostgresSummaryRepository, PostgresUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditService
from app.services.extract_job import ExtractJobHandler, ProjectSections
from app.services.generate_job import GenerateJobHandler
from app.services.job_wiring import extraction_after_parse
from app.services.jobs import JobService
from app.services.knowledge import KnowledgeIngestor
from app.services.knowledge_parser import KnowledgeParser
from app.services.parse_job import RfpParseHandler
from app.services.projects import PARSE_JOB
from app.services.proposal import ExecutiveSummaryWriter, ProposalAssembler
from app.services.requirements import EXTRACT_JOB, RequirementExtractor
from app.services.response_generator import GENERATE_JOB, ResponseGenerator
from app.services.retriever import Retriever
from app.services.rfp_parser import BlockKind, PdfBlock, PdfPage, RFPParser
from app.services.summary import RfpSummarizer

FIXTURES = Path(__file__).parent / "fixtures"
PDF_BYTES = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def make_rfp_docx() -> bytes:
    """A small RFP built the same way a customer's Word file is: headings and paragraphs."""
    d = docx.Document()
    d.add_heading("Overview", level=1)
    d.add_paragraph("The customer wants certified cloud hosting for three years.")
    d.add_heading("Hosting", level=1)
    d.add_paragraph("The vendor shall provide ISO 27001 certified hosting.")
    d.add_heading("Security", level=1)
    d.add_paragraph("The vendor must encrypt all customer data at rest.")
    d.add_heading("Support", level=1)
    d.add_paragraph("The vendor should provide 24/7 telephone support.")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class DiskObjectStore:
    """Object storage on local disk (the ObjectStore interface of the production code)."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise ValueError(f"object key escapes the store: {key!r}")
        return path

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFound(key)
        return path.read_bytes()

    def keys(self) -> list[str]:
        return sorted(str(p.relative_to(self.root)) for p in self.root.rglob("*") if p.is_file())


class RecordedLLM:
    """Replays ``fixtures/recordings.json``. The reply is chosen from the prompt, never from a
    model. ``fail_next`` makes the next calls raise ``ProviderError`` (an LLM outage)."""

    model_id = "recorded-llm"

    def __init__(self) -> None:
        self.rec = json.loads((FIXTURES / "recordings.json").read_text())
        self.calls: list[dict] = []
        self.fail_next = 0

    def generate(self, prompt: str, *, system: str | None = None, **kwargs) -> LLMResponse:
        self.calls.append({"prompt": prompt, "system": system})
        if self.fail_next:
            self.fail_next -= 1
            raise ProviderError("recorded outage")
        system = system or ""
        if system.startswith("You extract customer requirements"):
            text = self._extraction(prompt)
        elif system.startswith("You summarise a Request"):
            text = self._summary(prompt)
        elif system.startswith("You write the technical answer"):
            text = self._answer(prompt)
        elif "executive summary" in prompt:
            text = self.rec["executive_summary"]
        else:
            raise AssertionError(f"no recording for this prompt: {prompt[:80]!r}")
        return LLMResponse(text, self.model_id)

    def _extraction(self, prompt: str) -> str:
        title = re.search(r"Section title: (.*)", prompt).group(1).strip()
        return json.dumps({"requirements": self.rec["extraction"][title]})

    def _summary(self, prompt: str) -> str:
        refs = {m.group(2): f"S{m.group(1)}"
                for m in re.finditer(r"^\[S(\d+)\] (.*?) \(", prompt, re.M)}
        items = {}
        for key, rec in self.rec["summary"].items():
            items[key] = {"found": True, "value": rec["value"],
                          "section": refs[rec["section_title"]]}
        return json.dumps({"items": items})

    def _answer(self, prompt: str) -> str:
        block = re.search(r"<requirement[^>]*>\n(.*?)\n</requirement>", prompt, re.S).group(1)
        ids = re.findall(r"passage_id=([0-9a-f-]{36})", prompt)
        for rec in self.rec["answers"]:
            if rec["match"] in block:
                claims = [{"text": c["text"], "passage_ids": ids[:1]} for c in rec["claims"]]
                return json.dumps({"answer": rec["answer"], "claims": claims,
                                   "suggested_compliance": rec["suggested_compliance"]})
        raise AssertionError(f"no recorded answer for requirement: {block!r}")

    def count(self, system_prefix: str) -> int:
        return sum(1 for c in self.calls if (c["system"] or "").startswith(system_prefix))


class FakePdfConverter:
    """Stands in for LibreOffice. Returns a small PDF-looking payload that names the input size."""

    def __init__(self) -> None:
        self.inputs: list[bytes] = []

    def convert(self, docx_bytes: bytes) -> bytes:
        self.inputs.append(docx_bytes)
        return b"%PDF-1.4\n% fake conversion of " + str(len(docx_bytes)).encode() + b" bytes\n%%EOF\n"


def recorded_pdf_extractor() -> FakePdfExtractor:
    rec = json.loads((FIXTURES / "docai_pages.json").read_text())

    def page(p: dict) -> PdfPage:
        return PdfPage(p["number"], [
            PdfBlock(b["text"], BlockKind[b["kind"]], b.get("level", 0)) for b in p["blocks"]])

    return FakePdfExtractor([page(p) for p in rec["layout"]],
                            {p["number"]: page(p) for p in rec["ocr"]})


class DownEmbedder(FakeEmbeddingProvider):
    """An embedding service that is down for ingestion."""

    def embed(self, texts, task="document"):
        raise ProviderError("embedding service down")


class E2E:
    """One app instance on the test database. ``threshold`` is the retriever's relevance threshold."""

    def __init__(self, url: str, tmp_path: Path, threshold: float = 0.0,
                 pdf: FakePdfExtractor | None = None, ingest_embedder=None) -> None:
        apply_migrations(url)
        self.url = url
        self.users = self._make_users()
        with psycopg.connect(url, autocommit=True) as conn:
            conn.execute("DELETE FROM knowledge_documents")  # every test starts with an empty KB
        self.llm, self.embedder = RecordedLLM(), FakeEmbeddingProvider()
        self.store = DiskObjectStore(tmp_path / "rfp")
        self.export_store = DiskObjectStore(tmp_path / "exports")
        self.converter = FakePdfConverter()
        self.pdf = pdf or recorded_pdf_extractor()
        self.queue = FakeJobQueue()
        self.audit_repo = PostgresAuditRepository(url)

        projects, sections = PostgresProjectRepository(url), PostgresSectionRepository(url)
        reqs, drafts = PostgresRequirementRepository(url), PostgresDraftRepository(url)
        summaries, knowledge = PostgresSummaryRepository(url), PostgresKnowledgeRepository(url)
        audit = AuditService(self.audit_repo)
        parse = RfpParseHandler(projects, self.store, RFPParser(self.pdf), sections)
        extract = ExtractJobHandler(ProjectSections(projects, sections), reqs, summaries,
                                    RequirementExtractor(self.llm), RfpSummarizer(self.llm))
        self.jobs = JobService(PostgresJobRepository(url), self.queue,
                               {PARSE_JOB: parse, EXTRACT_JOB: extract})
        parse.on_parsed = extraction_after_parse(self.jobs)
        self.retriever = Retriever(knowledge, self.embedder, threshold)
        self.generator = ResponseGenerator(self.llm, self.retriever, reqs, drafts, audit,
                                           0.75, 0.5, self.jobs)
        self.jobs.handlers[GENERATE_JOB] = GenerateJobHandler(
            self.generator, reqs, drafts, PostgresUserRepository(url))

        app = create_app(Settings(_env_file=None, DATABASE_URL=url, ENVIRONMENT="test"))
        s = app.state
        s.token_verifier = FakeTokenVerifier({f"tok-{u.id}": u.email for u in self.users.values()})
        s.job_service, s.object_store, s.export_store = self.jobs, self.store, self.export_store
        s.pdf_converter, s.retriever, s.response_generator = (
            self.converter, self.retriever, self.generator)
        s.knowledge_ingestor = KnowledgeIngestor(
            knowledge, KnowledgeParser(RFPParser(self.pdf)), ingest_embedder or self.embedder)
        s.proposal_assembler = _Lazy(lambda: ProposalAssembler(
            s.requirement_repository, s.draft_repository, s.summary_repository,
            s.template_repository, s.proposal_repository, s.compliance_service,
            ExecutiveSummaryWriter(self.llm), s.audit_service))
        self.client = TestClient(app)

    def _make_users(self) -> dict[Role, User]:
        users = {}
        with psycopg.connect(self.url, autocommit=True) as conn:
            for role in Role:
                uid = uuid4()
                email = f"{role.value.lower()}-{uid.hex[:8]}@example.com"
                conn.execute("INSERT INTO users (id, email, name, role) VALUES (%s, %s, %s, %s)",
                             (uid, email, role.value.title(), role.value))
                users[role] = User(uid, email, role.value.title(), role)
        return users

    # -- helpers ---------------------------------------------------------------------------------
    def h(self, role: Role = Role.CONSULTANT) -> dict[str, str]:
        return {"Authorization": f"Bearer tok-{self.users[role].id}"}

    def drain(self) -> None:
        self.queue.drain(self.jobs.run)

    def create_project(self, role: Role = Role.CONSULTANT) -> str:
        r = self.client.post("/projects", json={"name": "Acme RFP", "customer_name": "Acme"},
                             headers=self.h(role))
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def upload(self, pid: str, name: str, data: bytes, role: Role = Role.CONSULTANT):
        return self.client.post(f"/projects/{pid}/files", files={"file": (name, data)},
                                headers=self.h(role))

    def ingest(self, name: str, data: bytes, category: str = "solution_document",
               role: Role = Role.ADMIN, **form):
        return self.client.post("/kb/documents", files={"file": (name, data)},
                                data={"category": category, **form}, headers=self.h(role))

    def requirements(self, pid: str) -> list[dict]:
        r = self.client.get(f"/projects/{pid}/requirements", headers=self.h())
        assert r.status_code == 200, r.text
        return r.json()

    def requirement_id(self, pid: str, fragment: str) -> str:
        (match,) = [r["id"] for r in self.requirements(pid) if fragment in r["text"]]
        return match

    def generate(self, requirement_id: str, role: Role = Role.CONSULTANT):
        return self.client.post(f"/requirements/{requirement_id}/draft", json={},
                                headers=self.h(role))

    def actions(self, action: str) -> list[dict]:
        with psycopg.connect(self.url) as conn:
            # The audit log is shared by every test, so only this run's users (and the
            # anonymous entries) are returned.
            rows = conn.execute(
                "SELECT actor_id, details FROM audit_log WHERE action = %s "
                "AND (actor_id IS NULL OR actor_id = ANY(%s))",
                (action, [u.id for u in self.users.values()])).fetchall()
        return [{"actor_id": r[0], "details": r[1]} for r in rows]


class _Lazy:
    """Same lazy forwarding as ``app.main``: builds the collaborator on first attribute access."""

    def __init__(self, factory) -> None:
        self._factory, self._value = factory, None

    def __getattr__(self, name):
        if self._value is None:
            self._value = self._factory()
        return getattr(self._value, name)


__all__ = ["E2E", "DownEmbedder", "RecordedLLM", "DiskObjectStore", "PDF_BYTES", "UUID",
           "fixture_bytes", "make_rfp_docx"]
