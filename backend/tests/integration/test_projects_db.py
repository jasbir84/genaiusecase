"""PostgresProjectRepository against PostgreSQL. Same TEST_DATABASE_URL rules as test_schema_db.py."""
import os
from uuid import uuid4

import psycopg
import pytest

from app.infrastructure.migrate import apply_migrations
from app.infrastructure.repositories import PostgresProjectRepository, PostgresUserRepository
from app.services.projects import ProjectFile

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]


def test_projects_members_and_files_in_postgres():
    apply_migrations(URL)
    uid = uuid4()
    with psycopg.connect(URL) as conn:
        conn.execute(
            "INSERT INTO users (id, email, name, role) VALUES (%s, %s, 'u', 'CONSULTANT')",
            (uid, f"{uid}@example.com"),
        )
    repo = PostgresProjectRepository(URL)
    assert PostgresUserRepository(URL).get_by_id(uid).id == uid
    a = repo.create_project("A", "Acme", uid)
    b = repo.create_project("A", "Acme", uid)
    assert a.id != b.id and repo.get_project(a.id).customer_name == "Acme"
    assert repo.get_project(uuid4()) is None
    assert repo.member_ids(a.id) == frozenset()
    repo.add_member(a.id, uid)
    repo.add_member(a.id, uid)  # idempotent
    assert repo.member_ids(a.id) == {uid}
    assert repo.remove_member(a.id, uid) and not repo.remove_member(a.id, uid)
    f = ProjectFile(uuid4(), a.id, "x.pdf", "k", "PDF", 3, "PENDING", None)
    repo.add_file(f)
    repo.add_file(ProjectFile(uuid4(), a.id, "y.pdf", "", "PDF", 3, "FAILED", "corrupted"))
    assert [x.name for x in repo.list_files(a.id)] == ["x.pdf", "y.pdf"]
    assert repo.list_files(b.id) == []
