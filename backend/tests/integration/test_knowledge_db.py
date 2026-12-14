"""PostgresKnowledgeRepository and the ingestor against PostgreSQL with pgvector (real vector type,
HNSW and GIN indexes). Same TEST_DATABASE_URL rules as test_schema_db.py. Names and content are unique
per test because the database is shared with other tests."""
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import psycopg
import pytest

from app.infrastructure.documentai import FakePdfExtractor
from app.infrastructure.migrate import apply_migrations
from app.infrastructure.providers.fakes import FakeEmbeddingProvider
from app.infrastructure.repositories import PostgresKnowledgeRepository
from app.services.knowledge import (
    DocCategory, DocMeta, DocStatus, DuplicateDocument, KnowledgeIngestor, Passage,
)
from app.infrastructure.providers.base import ProviderError
from app.services.access_control import Role, User
from app.services.knowledge_parser import KnowledgeParser
from app.services.retriever import RetrievalFilters, Retriever
from app.services.rfp_parser import RFPParser, StoredFile

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]
CAT = DocCategory.CASE_STUDY


@pytest.fixture()
def ingestor():
    apply_migrations(URL)
    return KnowledgeIngestor(PostgresKnowledgeRepository(URL),
                             KnowledgeParser(RFPParser(FakePdfExtractor([]))), FakeEmbeddingProvider())


def md(*paragraphs: str) -> bytes:
    token = uuid4().hex
    return (f"# Guide {token}\n\n" + "\n\n".join(paragraphs) + "\n").encode()


def count_passages(doc_id) -> int:
    with psycopg.connect(URL) as conn:
        return conn.execute("SELECT count(*) FROM passages WHERE document_id = %s", (doc_id,)).fetchone()[0]


def test_ingest_stores_vectors_and_duplicate_is_skipped(ingestor):
    data = md("alpha beta gamma")
    first = ingestor.ingest(StoredFile("a.md", data), CAT, DocMeta(industry="Bank"))
    assert not first.duplicate
    passages = ingestor.repo.passages_for(first.document.id)
    assert len(passages) == 1 and len(passages[0].embedding) == 768
    assert passages[0].embedding[:3] == pytest.approx(
        FakeEmbeddingProvider().embed([passages[0].text])[0][:3])
    again = ingestor.ingest(StoredFile("b.md", data), DocCategory.PAST_PROPOSAL, DocMeta(industry="X"))
    assert again.duplicate and again.document.id == first.document.id
    assert again.document.industry == "Bank"


def test_indexes_exist():
    apply_migrations(URL)
    with psycopg.connect(URL) as conn:
        names = {r[0] for r in conn.execute("SELECT indexname FROM pg_indexes WHERE tablename = 'passages'")}
    assert {"passages_embedding_hnsw", "passages_tsv_gin"} <= names


def test_replace_swaps_passages_and_bumps_version(ingestor):
    doc = ingestor.ingest(StoredFile("a.md", md("old content here")), CAT).document
    new = ingestor.replace_version(doc.id, StoredFile("a.md", md("new content here"))).document
    assert new.version == 2 and new.id == doc.id and new.content_hash != doc.content_hash
    texts = [p.text for p in ingestor.repo.passages_for(doc.id)]
    assert len(texts) == 1 and "new content here" in texts[0]


def test_replace_is_atomic_when_a_passage_cannot_be_stored(ingestor):
    repo = ingestor.repo
    doc = ingestor.ingest(StoredFile("a.md", md("keep me")), CAT).document
    before = repo.passages_for(doc.id)
    bad = [Passage(uuid4(), doc.id, "ok", "L", [0.0] * 768),
           Passage(uuid4(), doc.id, "bad vector", "L", [0.0] * 5)]  # wrong dimension
    with pytest.raises(psycopg.Error):
        repo.replace_passages(doc.id, "f" * 64, bad)
    after = repo.get(doc.id)
    assert after.version == 1 and after.content_hash == doc.content_hash
    assert repo.passages_for(doc.id) == before


def test_replace_with_another_documents_content_conflicts(ingestor):
    a = ingestor.ingest(StoredFile("a.md", md("first doc")), CAT).document
    b_data = md("second doc")
    ingestor.ingest(StoredFile("b.md", b_data), CAT)
    with pytest.raises(DuplicateDocument):
        ingestor.replace_version(a.id, StoredFile("c.md", b_data))
    assert ingestor.repo.get(a.id).version == 1


def test_delete_leaves_no_passage_rows_and_status_changes(ingestor):
    doc = ingestor.ingest(StoredFile("a.md", md("one", "two")), CAT).document
    assert count_passages(doc.id) == 1
    assert ingestor.set_status(doc.id, "DEPRECATED").status is DocStatus.DEPRECATED
    ingestor.delete(doc.id)
    assert count_passages(doc.id) == 0 and ingestor.repo.get(doc.id) is None


def test_failed_row_does_not_block_reingest_of_the_same_content(ingestor):
    data = md("will fail once")

    class Flaky(FakeEmbeddingProvider):
        def embed(self, texts, task="document"):
            from app.infrastructure.providers.base import ProviderError
            raise ProviderError("down")

    broken = KnowledgeIngestor(ingestor.repo, ingestor.parser, Flaky())
    failed = broken.ingest(StoredFile("a.md", data), CAT).document
    assert failed.status is DocStatus.FAILED and count_passages(failed.id) == 0
    ok = ingestor.ingest(StoredFile("a.md", data), CAT)
    assert not ok.duplicate and ok.document.status is DocStatus.ACTIVE
    assert ok.document.id != failed.id


def test_concurrent_identical_ingest_creates_one_document(ingestor):
    data = md("raced content")

    def run(i):
        return ingestor.ingest(StoredFile(f"r{i}.md", data), CAT)

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(run, range(4)))
    assert len({r.document.id for r in results}) == 1
    assert sum(1 for r in results if not r.duplicate) == 1
    assert count_passages(results[0].document.id) == 1

class DownQuery(FakeEmbeddingProvider):
    def embed(self, texts, task="document"):
        if task == "query":
            raise ProviderError("down")
        return super().embed(texts, task)
def test_retriever_on_real_hnsw_and_gin_filters_status_and_fallback(ingestor):
    user = User(uuid4(), "c@example.com", "C", Role.CONSULTANT)
    tag = uuid4().hex[:10]  # unique industry so other tests' rows never match the filters
    word = "zq" + uuid4().hex[:10]
    a = ingestor.ingest(StoredFile("a.md", md(f"{word} kubernetes autoscaling guide")), CAT,
                        DocMeta(industry=tag, technology="K8s")).document
    b = ingestor.ingest(StoredFile("b.md", md(f"{word} oracle backup procedure")),
                        DocCategory.SECURITY_COMPLIANCE, DocMeta(industry=tag)).document
    r = Retriever(ingestor.repo, FakeEmbeddingProvider())
    query = f"{word} kubernetes autoscaling guide"
    out = r.retrieve(query, user, RetrievalFilters(industry=tag))
    assert {s.document_id for s in out} == {a.id, b.id}
    assert [s.score for s in out] == sorted((s.score for s in out), reverse=True)
    assert all(s.document_name and s.location and 0.0 <= s.score <= 1.0 for s in out)
    assert {s.document_id for s in r.retrieve(
        query, user, RetrievalFilters(industry=tag, technology="K8s"))} == {a.id}
    assert {s.document_id for s in r.retrieve(
        query, user, RetrievalFilters(industry=tag, category=DocCategory.SECURITY_COMPLIANCE))} == {b.id}
    ingestor.set_status(a.id, "EXPIRED")
    assert {s.document_id for s in r.retrieve(query, user, RetrievalFilters(industry=tag))} == {b.id}
    ingestor.set_status(a.id, "ACTIVE")
    fb = Retriever(ingestor.repo, DownQuery()).retrieve_with_notice(
        f"{word} kubernetes", user, RetrievalFilters(industry=tag))
    assert fb.fallback_used and {s.document_id for s in fb.passages} == {a.id, b.id}
    assert fb.passages[0].document_id == a.id  # "kubernetes" only matches a
