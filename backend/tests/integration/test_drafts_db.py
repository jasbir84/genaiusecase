"""PostgresDraftRepository and the one-draft-per-requirement index. Same TEST_DATABASE_URL rules
as test_schema_db.py."""
import os
from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
import pytest

from app.infrastructure.migrate import apply_migrations
from app.infrastructure.repositories import (
    PostgresDraftRepository, PostgresProjectRepository, PostgresRequirementRepository,
)
from app.services.drafts import (
    ComplianceStatus, Confidence, DraftResponse, DraftStatus, DraftVersion,
)
from app.services.requirements import Requirement, RequirementType

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]


def requirement() -> Requirement:
    apply_migrations(URL)
    uid = uuid4()
    with psycopg.connect(URL) as conn:
        conn.execute("INSERT INTO users (id, email, name, role) VALUES (%s, %s, 'u', 'CONSULTANT')",
                     (uid, f"{uid}@example.com"))
    project = PostgresProjectRepository(URL).create_project("A", "Acme", uid)
    req = Requirement(uuid4(), project.id, None, "The vendor shall do x", RequirementType.FUNCTIONAL, True)
    PostgresRequirementRepository(URL).save_changes([req], [], [])
    return req


def test_draft_versions_and_failed_retry_round_trip():
    req = requirement()
    repo = PostgresDraftRepository(URL)
    failed = DraftResponse(uuid4(), req.id, DraftStatus.FAILED, None, None)
    repo.save(failed, None)
    assert repo.get_for_requirement(req.id) == failed
    v1 = DraftVersion(uuid4(), failed.id, "first", None, datetime.now(UTC), "m")
    ok = replace(failed, status=DraftStatus.DRAFT, current_version_id=v1.id,
                 confidence=Confidence.MEDIUM, suggested_compliance=ComplianceStatus.PARTIAL,
                 unsupported_claims=("a claim",), text="first")
    repo.save(ok, v1)
    v2 = DraftVersion(uuid4(), failed.id, "second", None, datetime.now(UTC), "m")
    repo.save(replace(ok, current_version_id=v2.id, text="second"), v2)
    got = repo.get(failed.id)
    assert (got.text, got.unsupported_claims, got.confidence) == ("second", ("a claim",), Confidence.MEDIUM)
    assert [v.text for v in repo.list_versions(failed.id)] == ["first", "second"]


def test_a_requirement_cannot_have_two_drafts():
    req = requirement()
    repo = PostgresDraftRepository(URL)
    repo.save(DraftResponse(uuid4(), req.id, DraftStatus.FAILED, None, None), None)
    with pytest.raises(psycopg.errors.UniqueViolation):
        repo.save(DraftResponse(uuid4(), req.id, DraftStatus.FAILED, None, None), None)


def test_citations_comments_and_optimistic_lock_on_postgres():
    from app.infrastructure.repositories import PostgresKnowledgeRepository
    from app.services.drafts import Comment, VersionConflict
    from app.services.knowledge import (
        DocCategory, DocStatus, KnowledgeDocument, Passage,
    )
    req = requirement()
    kb, repo = PostgresKnowledgeRepository(URL), PostgresDraftRepository(URL)
    doc = KnowledgeDocument(uuid4(), "doc", DocCategory.CASE_STUDY, None, None, None, None,
                            DocStatus.ACTIVE, uuid4().hex)
    p1, p2 = Passage(uuid4(), doc.id, "one", "S1"), Passage(uuid4(), doc.id, "two", "S2")
    kb.add_document_with_passages(doc, [p1, p2])
    v1 = DraftVersion(uuid4(), uuid4(), "t", None, datetime.now(UTC))
    draft_id = uuid4()
    v1 = replace(v1, draft_id=draft_id)
    d = DraftResponse(draft_id, req.id, DraftStatus.DRAFT, v1.id, Confidence.LOW, text="t",
                      citation_ids=(p1.id, p2.id))
    repo.save(d, v1)
    cites = {c.passage_id: c for c in repo.list_citations(draft_id)}
    assert set(cites) == {p1.id, p2.id} and cites[p1.id].document_id == doc.id
    assert repo.get_citation(cites[p1.id].id) == cites[p1.id]
    # a version saved with the expected id wins, a stale one conflicts
    v2 = DraftVersion(uuid4(), draft_id, "t2", None, datetime.now(UTC))
    repo.save_checked(replace(d, current_version_id=v2.id, text="t2", citation_ids=(p1.id,)),
                      v2, v1.id)
    with pytest.raises(VersionConflict) as exc:
        repo.save_checked(replace(d, current_version_id=uuid4()), None, v1.id)
    assert exc.value.latest_version_id == v2.id
    assert [c.passage_id for c in repo.list_citations(draft_id)] == [p1.id]
    # deleting the document keeps the Citation and its document id (Req 8.3)
    kb.delete(doc.id)
    kept = repo.list_citations(draft_id)
    assert len(kept) == 1 and kept[0].document_id == doc.id and kb.get_passage(p1.id) is None
    repo.save(replace(repo.get(draft_id), needs_review=True), None)
    assert len(repo.list_citations(draft_id)) == 1
    repo.save(replace(repo.get(draft_id), citation_ids=()), None)
    assert repo.list_citations(draft_id) == []
    with psycopg.connect(URL) as conn:
        uid = conn.execute("SELECT id FROM users LIMIT 1").fetchone()[0]
    c = Comment(uuid4(), draft_id, uid, "hello", datetime.now(UTC))
    repo.add_comment(c)
    assert repo.list_comments(draft_id) == [c]
def test_rating_and_quality_records_on_postgres():
    req = requirement()
    repo = PostgresDraftRepository(URL)
    draft = DraftResponse(uuid4(), req.id, DraftStatus.APPROVED, None, Confidence.HIGH)
    v = DraftVersion(uuid4(), draft.id, "t", None, datetime.now(UTC))
    repo.save(replace(draft, current_version_id=v.id, text="t"), v)
    v2 = DraftVersion(uuid4(), draft.id, "u", None, datetime.now(UTC), None, 0.5)
    repo.save(replace(draft, current_version_id=v2.id, text="u"), v2)
    repo.set_rating(draft.id, "helpful")
    rec = next(r for r in repo.quality_records() if r.draft_id == draft.id)
    assert (rec.status, rec.confidence, rec.rating, rec.edited) == (
        DraftStatus.APPROVED, Confidence.HIGH, "helpful", True)
