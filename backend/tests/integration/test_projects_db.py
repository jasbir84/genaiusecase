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


def test_parse_state_and_sections_in_postgres():
    from app.infrastructure.repositories import PostgresSectionRepository
    from app.services.rfp_parser import Section

    apply_migrations(URL)
    uid = uuid4()
    with psycopg.connect(URL) as conn:
        conn.execute(
            "INSERT INTO users (id, email, name, role) VALUES (%s, %s, 'u', 'CONSULTANT')",
            (uid, f"{uid}@example.com"),
        )
    repo = PostgresProjectRepository(URL)
    project = repo.create_project("A", "Acme", uid)
    f = ProjectFile(uuid4(), project.id, "x.pdf", "k", "PDF", 3, "PENDING", None)
    repo.add_file(f)
    repo.set_parse_state(f.id, "PARSED", None, (2, 5))
    got = repo.get_file(f.id)
    assert got.parse_status == "PARSED" and got.unreadable_pages == (2, 5)
    assert repo.list_files(project.id)[0].unreadable_pages == (2, 5)
    assert repo.get_file(uuid4()) is None
    sections = PostgresSectionRepository(URL)
    parent, child = uuid4(), uuid4()
    first = [Section(parent, f.id, None, "A", "text", "Page 1", 0, "x.pdf"),
             Section(child, f.id, parent, "B", "", "Page 2", 1, "x.pdf")]
    sections.replace_for_file(f.id, first)
    sections.replace_for_file(f.id, first)  # a re-run replaces, never duplicates
    assert sections.list_for_file(f.id) == first
def test_requirements_and_summary_in_postgres():
    from app.infrastructure.repositories import (
        PostgresRequirementRepository, PostgresSectionRepository, PostgresSummaryRepository,
    )
    from app.services.requirements import Requirement, RequirementType
    from app.services.rfp_parser import Section
    from app.services.summary import SummaryItem
    apply_migrations(URL)
    uid = uuid4()
    with psycopg.connect(URL) as conn:
        conn.execute("INSERT INTO users (id, email, name, role) VALUES (%s, %s, 'u', 'CONSULTANT')",
                     (uid, f"{uid}@example.com"))
    projects = PostgresProjectRepository(URL)
    project = projects.create_project("A", "Acme", uid)
    f = ProjectFile(uuid4(), project.id, "x.pdf", "k", "PDF", 3, "PARSED", None)
    projects.add_file(f)
    sec = Section(uuid4(), f.id, None, "A", "text", "Page 1", 0, "x.pdf")
    sections = PostgresSectionRepository(URL)
    sections.replace_for_file(f.id, [sec])
    sections.set_extraction_failed(sec.id, True)
    assert sections.list_for_file(f.id)[0].extraction_failed is True
    repo = PostgresRequirementRepository(URL)
    a = Requirement(uuid4(), project.id, sec.id, "a", RequirementType.FUNCTIONAL, True,
                    {"start": 0, "end": 1})
    b = Requirement(uuid4(), project.id, None, "b", RequirementType.COMMERCIAL, False,
                    user_edited=True)
    repo.save_changes([a, b], [], [])
    repo.save_changes([], [Requirement(**{**a.__dict__, "text": "a2", "user_edited": True})], [b.id])
    got = repo.list_for_project(project.id)
    assert [(r.text, r.user_edited, r.source_span) for r in got] == [("a2", True, {"start": 0, "end": 1})]
    assert repo.get(a.id).type is RequirementType.FUNCTIONAL and repo.get(b.id) is None
    summaries = PostgresSummaryRepository(URL)
    summaries.save_generated([SummaryItem(project.id, "scope", "NOT_FOUND"),
                              SummaryItem(project.id, "objective", "x", None, sec.id)])
    assert summaries.set_edited(project.id, "objective", "mine").edited_value == "mine"
    assert summaries.set_edited(project.id, "nope", "x") is None
    summaries.save_generated([SummaryItem(project.id, "objective", "new", None, None)])
    item = next(i for i in summaries.list_for_project(project.id) if i.key == "objective")
    assert (item.generated_value, item.edited_value, item.source_section_id) == ("x", "mine", sec.id)
    summaries.save_generated([SummaryItem(project.id, "scope", "s", None, sec.id)])
    assert next(i for i in summaries.list_for_project(project.id) if i.key == "scope").generated_value == "s"
def test_list_projects_and_users_in_postgres():
    from app.services.access_control import Role, User
    apply_migrations(URL)
    ids = {r: uuid4() for r in ("member", "other", "admin")}
    with psycopg.connect(URL) as conn:
        for k, role in (("member", "CONSULTANT"), ("other", "REVIEWER"), ("admin", "ADMIN")):
            conn.execute("INSERT INTO users (id, email, name, role) VALUES (%s, %s, %s, %s)",
                         (ids[k], f"{ids[k]}@example.com", f"n-{k}", role))
    repo = PostgresProjectRepository(URL)
    open_p = repo.create_project("open", "c", ids["admin"])
    mine = repo.create_project("mine", "c", ids["admin"])
    repo.add_member(mine.id, ids["member"])
    as_user = lambda k, role: User(ids[k], "x", "x", role)
    seen = lambda u: {p.id for p in repo.list_projects(u)}
    assert {open_p.id, mine.id} <= seen(as_user("member", Role.CONSULTANT))
    assert open_p.id in seen(as_user("other", Role.REVIEWER)) and mine.id not in seen(as_user("other", Role.REVIEWER))
    assert {open_p.id, mine.id} <= seen(as_user("admin", Role.ADMIN))
    assert ids["member"] in {u.id for u in PostgresUserRepository(URL).list_users()}
