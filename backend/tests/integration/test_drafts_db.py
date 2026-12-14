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
