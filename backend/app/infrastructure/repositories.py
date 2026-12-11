"""Persistence for users, project membership and the audit log.

``Postgres*`` classes use psycopg and run as the ``rfp_app`` role, which can only INSERT
and SELECT on ``audit_log``. ``InMemory*`` classes are the test fakes.
"""
import dataclasses
import itertools
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.access_control import Role, User
from app.services.audit import AuditEntry, AuditFilter, matches
from app.services.projects import Project, ProjectFile
from app.services.requirements import Requirement, RequirementType
from app.services.summary import SummaryItem
from app.services.rfp_parser import Section


class InMemoryUserRepository:
    def __init__(self, users: list[User] | None = None) -> None:
        self.by_email = {u.email.lower(): u for u in users or []}

    def get_by_email(self, email: str) -> User | None:
        return self.by_email.get(email.lower())

    def get_by_id(self, user_id: UUID) -> User | None:
        return next((u for u in self.by_email.values() if u.id == user_id), None)


class InMemoryProjectRepository:
    def __init__(self, members: dict[UUID, set[UUID]] | None = None) -> None:
        self.members = dict(members or {})
        self._projects: dict[UUID, Project] = {}
        self._files: list[ProjectFile] = []

    def member_ids(self, project_id: UUID) -> frozenset[UUID]:
        return frozenset(self.members.get(project_id, ()))

    def create_project(self, name, customer_name, created_by) -> Project:
        p = Project(uuid4(), name, customer_name, created_by, datetime.now(UTC))
        self._projects[p.id] = p
        return p

    def get_project(self, project_id: UUID) -> Project | None:
        return self._projects.get(project_id)

    def add_member(self, project_id: UUID, user_id: UUID) -> None:
        self.members.setdefault(project_id, set()).add(user_id)

    def remove_member(self, project_id: UUID, user_id: UUID) -> bool:
        present = user_id in self.members.get(project_id, set())
        self.members.get(project_id, set()).discard(user_id)
        return present

    def add_file(self, file: ProjectFile) -> ProjectFile:
        self._files.append(file)
        return file

    def list_files(self, project_id: UUID) -> list[ProjectFile]:
        return [f for f in self._files if f.project_id == project_id]

    def get_file(self, file_id: UUID) -> ProjectFile | None:
        return next((f for f in self._files if f.id == file_id), None)

    def set_parse_state(self, file_id, status, failure_reason, unreadable_pages=()) -> None:
        self._files = [
            dataclasses.replace(f, parse_status=status, failure_reason=failure_reason,
                                unreadable_pages=tuple(unreadable_pages)) if f.id == file_id else f
            for f in self._files
        ]


class InMemorySectionRepository:
    def __init__(self) -> None:
        self.by_file: dict[UUID, list[Section]] = {}
        self.file_project: dict[UUID, UUID] = {}

    def replace_for_file(self, file_id: UUID, sections: list[Section]) -> None:
        self.by_file[file_id] = list(sections)

    def list_for_file(self, file_id: UUID) -> list[Section]:
        return sorted(self.by_file.get(file_id, []), key=lambda s: s.order)
    def set_extraction_failed(self, section_id: UUID, failed: bool) -> None:
        for fid, secs in self.by_file.items():
            self.by_file[fid] = [dataclasses.replace(s, extraction_failed=failed)
                                 if s.id == section_id else s for s in secs]


class InMemoryRequirementRepository:
    def __init__(self) -> None:
        self.by_id: dict[UUID, Requirement] = {}
    def list_for_project(self, project_id: UUID) -> list[Requirement]:
        return [r for r in self.by_id.values() if r.project_id == project_id]
    def get(self, requirement_id: UUID) -> Requirement | None:
        return self.by_id.get(requirement_id)
    def save_changes(self, inserts, updates, delete_ids) -> None:
        for r in (*inserts, *updates):
            self.by_id[r.id] = r
        for i in delete_ids:
            self.by_id.pop(i, None)
class InMemorySummaryRepository:
    def __init__(self) -> None:
        self.items: dict[tuple[UUID, str], SummaryItem] = {}
    def list_for_project(self, project_id: UUID) -> list[SummaryItem]:
        return [i for (p, _), i in self.items.items() if p == project_id]
    def save_generated(self, items: list[SummaryItem]) -> None:
        for i in items:
            old = self.items.get((i.project_id, i.key))
            if old is None or old.edited_value is None:
                self.items[(i.project_id, i.key)] = dataclasses.replace(i, edited_value=None)
    def set_edited(self, project_id: UUID, key: str, value: str | None) -> SummaryItem | None:
        old = self.items.get((project_id, key))
        if old is None:
            return None
        self.items[(project_id, key)] = new = dataclasses.replace(old, edited_value=value)
        return new
class InMemoryAuditRepository:
    def __init__(self) -> None:
        self.entries: list[AuditEntry] = []
        self._ids = itertools.count(1)

    def insert(self, actor_id, action, target_type, target_id, details) -> AuditEntry:
        entry = AuditEntry(
            next(self._ids), datetime.now(UTC), actor_id, action, target_type, target_id, details
        )
        self.entries.append(entry)
        return entry

    def query(self, f: AuditFilter, limit: int, offset: int) -> list[AuditEntry]:
        found = sorted((e for e in self.entries if matches(e, f)), key=lambda e: (e.ts, e.id))
        return found[offset : offset + limit]


class PostgresUserRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def get_by_email(self, email: str) -> User | None:
        with psycopg.connect(self.conninfo) as conn:
            row = conn.execute(
                "SELECT id, email, name, role FROM users WHERE lower(email) = lower(%s)", (email,)
            ).fetchone()
        return None if row is None else User(row[0], row[1], row[2], Role(row[3]))

    def get_by_id(self, user_id: UUID) -> User | None:
        with psycopg.connect(self.conninfo) as conn:
            row = conn.execute(
                "SELECT id, email, name, role FROM users WHERE id = %s", (user_id,)
            ).fetchone()
        return None if row is None else User(row[0], row[1], row[2], Role(row[3]))


class PostgresProjectRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def member_ids(self, project_id: UUID) -> frozenset[UUID]:
        with psycopg.connect(self.conninfo) as conn:
            rows = conn.execute(
                "SELECT user_id FROM project_members WHERE project_id = %s", (project_id,)
            ).fetchall()
        return frozenset(r[0] for r in rows)

    def create_project(self, name, customer_name, created_by) -> Project:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                "INSERT INTO projects (name, customer_name, created_by) VALUES (%s, %s, %s) "
                "RETURNING id, name, customer_name, created_by, created_at",
                (name, customer_name, created_by),
            ).fetchone()
        return Project(**row)

    def get_project(self, project_id: UUID) -> Project | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT id, name, customer_name, created_by, created_at FROM projects WHERE id = %s",
                (project_id,),
            ).fetchone()
        return None if row is None else Project(**row)

    def add_member(self, project_id: UUID, user_id: UUID) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "INSERT INTO project_members (project_id, user_id) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (project_id, user_id),
            )

    def remove_member(self, project_id: UUID, user_id: UUID) -> bool:
        with psycopg.connect(self.conninfo) as conn:
            cur = conn.execute(
                "DELETE FROM project_members WHERE project_id = %s AND user_id = %s",
                (project_id, user_id),
            )
            return cur.rowcount > 0

    def add_file(self, file: ProjectFile) -> ProjectFile:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "INSERT INTO rfp_files (id, project_id, name, storage_key, format, size_bytes, "
                "parse_status, failure_reason) VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
                (file.id, file.project_id, file.name, file.storage_key, file.format,
                 file.size_bytes, file.parse_status, file.failure_reason),
            )
        return file

    def list_files(self, project_id: UUID) -> list[ProjectFile]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT id, project_id, name, storage_key, format, size_bytes, parse_status, "
                "failure_reason, unreadable_pages FROM rfp_files WHERE project_id = %s "
                "ORDER BY name, id",
                (project_id,),
            ).fetchall()
        return [_file(r) for r in rows]

    def get_file(self, file_id: UUID) -> ProjectFile | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT id, project_id, name, storage_key, format, size_bytes, parse_status, "
                "failure_reason, unreadable_pages FROM rfp_files WHERE id = %s", (file_id,),
            ).fetchone()
        return None if row is None else _file(row)

    def set_parse_state(self, file_id, status, failure_reason, unreadable_pages=()) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "UPDATE rfp_files SET parse_status = %s, failure_reason = %s, "
                "unreadable_pages = %s WHERE id = %s",
                (status, failure_reason, list(unreadable_pages), file_id),
            )


def _file(row: dict) -> ProjectFile:
    return ProjectFile(**{**row, "unreadable_pages": tuple(row["unreadable_pages"] or ())})


class PostgresSectionRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def replace_for_file(self, file_id: UUID, sections: list[Section]) -> None:
        """Delete and insert in one transaction, so a re-run of the parse job leaves one outline.
        ``sections`` are in pre-order, so a parent is always inserted before its children."""
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("DELETE FROM sections WHERE file_id = %s", (file_id,))
            with conn.cursor() as cur:
                cur.executemany(
                    "INSERT INTO sections (id, file_id, parent_id, title, text, page_or_sheet, "
                    "sort_order) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    [(s.id, file_id, s.parent_id, s.title, s.text, s.page_or_sheet, s.order)
                     for s in sections],
                )
    def set_extraction_failed(self, section_id: UUID, failed: bool) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("UPDATE sections SET extraction_failed = %s WHERE id = %s",
                         (failed, section_id))

    def list_for_file(self, file_id: UUID) -> list[Section]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT s.id, s.file_id, s.parent_id, s.title, s.text, s.page_or_sheet, "
                "s.sort_order AS \"order\", s.extraction_failed, f.name AS source_file FROM sections s "
                "JOIN rfp_files f ON f.id = s.file_id WHERE s.file_id = %s ORDER BY s.sort_order",
                (file_id,),
            ).fetchall()
        return [Section(**r) for r in rows]


_REQ_COLS = ("id, project_id, section_id, text, type, mandatory, source_span, assignee_id, "
             "user_edited, compliance_status, needs_review")
def _requirement(row: dict) -> Requirement:
    return Requirement(**{**row, "type": RequirementType(row["type"]),
                          "compliance_status": str(row["compliance_status"])})
class PostgresRequirementRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo
    def list_for_project(self, project_id: UUID) -> list[Requirement]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(f"SELECT {_REQ_COLS} FROM requirements WHERE project_id = %s "
                                "ORDER BY id", (project_id,)).fetchall()
        return [_requirement(r) for r in rows]
    def get(self, requirement_id: UUID) -> Requirement | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(f"SELECT {_REQ_COLS} FROM requirements WHERE id = %s",
                               (requirement_id,)).fetchone()
        return None if row is None else _requirement(row)
    def save_changes(self, inserts, updates, delete_ids) -> None:
        """One transaction, so a merge or split is applied completely or not at all."""
        with psycopg.connect(self.conninfo) as conn:
            for r in inserts:
                conn.execute(
                    "INSERT INTO requirements (id, project_id, section_id, text, type, mandatory, "
                    "source_span, assignee_id, user_edited, compliance_status, needs_review) "
                    "VALUES (%s,%s,%s,%s,%s::requirement_type,%s,%s,%s,%s,%s::compliance_status,%s) "
                    "ON CONFLICT (id) DO NOTHING",
                    (r.id, r.project_id, r.section_id, r.text, r.type.value, r.mandatory,
                     None if r.source_span is None else Jsonb(r.source_span), r.assignee_id,
                     r.user_edited, r.compliance_status, r.needs_review))
            for r in updates:
                conn.execute(
                    "UPDATE requirements SET section_id=%s, text=%s, type=%s::requirement_type, "
                    "mandatory=%s, source_span=%s, assignee_id=%s, user_edited=%s, "
                    "needs_review=%s WHERE id=%s",
                    (r.section_id, r.text, r.type.value, r.mandatory,
                     None if r.source_span is None else Jsonb(r.source_span), r.assignee_id,
                     r.user_edited, r.needs_review, r.id))
            if delete_ids:
                conn.execute("DELETE FROM requirements WHERE id = ANY(%s)", (list(delete_ids),))
class PostgresSummaryRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo
    def list_for_project(self, project_id: UUID) -> list[SummaryItem]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT project_id, key, generated_value, edited_value, source_section_id "
                "FROM rfp_summary_items WHERE project_id = %s", (project_id,)).fetchall()
        return [SummaryItem(**r) for r in rows]
    def save_generated(self, items: list[SummaryItem]) -> None:
        with psycopg.connect(self.conninfo) as conn:
            for i in items:
                conn.execute(
                    "INSERT INTO rfp_summary_items (project_id, key, generated_value, "
                    "source_section_id) VALUES (%s,%s,%s,%s) ON CONFLICT (project_id, key) "
                    "DO UPDATE SET generated_value = EXCLUDED.generated_value, "
                    "source_section_id = EXCLUDED.source_section_id "
                    "WHERE rfp_summary_items.edited_value IS NULL",
                    (i.project_id, i.key, i.generated_value, i.source_section_id))
    def set_edited(self, project_id: UUID, key: str, value: str | None) -> SummaryItem | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                "UPDATE rfp_summary_items SET edited_value = %s WHERE project_id = %s AND key = %s "
                "RETURNING project_id, key, generated_value, edited_value, source_section_id",
                (value, project_id, key)).fetchone()
        return None if row is None else SummaryItem(**row)
class PostgresAuditRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def insert(self, actor_id, action, target_type, target_id, details: dict[str, Any]) -> AuditEntry:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                "INSERT INTO audit_log (actor_id, action, target_type, target_id, details) "
                "VALUES (%s, %s, %s, %s, %s) "
                "RETURNING id, ts, actor_id, action, target_type, target_id, details",
                (actor_id, action, target_type, target_id, Jsonb(details)),
            ).fetchone()
        return AuditEntry(**row)

    def query(self, f: AuditFilter, limit: int, offset: int) -> list[AuditEntry]:
        where, params = ["true"], []
        if f.user_id is not None:
            where.append("actor_id = %s")
            params.append(f.user_id)
        if f.action is not None:
            where.append("action = %s")
            params.append(f.action)
        if f.project_id is not None:
            where.append("details->>'project_id' = %s")
            params.append(str(f.project_id))
        if f.start is not None:
            where.append("ts >= %s")
            params.append(f.start)
        if f.end is not None:
            where.append("ts <= %s")
            params.append(f.end)
        sql = (
            "SELECT id, ts, actor_id, action, target_type, target_id, details FROM audit_log "
            f"WHERE {' AND '.join(where)} ORDER BY ts, id LIMIT %s OFFSET %s"
        )
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(sql, [*params, limit, offset]).fetchall()
        return [AuditEntry(**r) for r in rows]


_JOB_COLS = (
    "id, type, status, progress, total, error, created_by, project_id, payload, next_item, failed_item"
)


def _job(row: dict) -> "Job":
    from app.services.jobs import Job, JobStatus

    return Job(**{**row, "status": JobStatus(row["status"])})


class PostgresJobRepository:
    """Every state change is one UPDATE, and claim/requeue are conditional on the current status,
    so duplicate task deliveries cannot run a job twice."""

    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def _one(self, sql: str, params: tuple):
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(sql, params).fetchone()
        return None if row is None else _job(row)

    def create(self, job):
        return self._one(
            "INSERT INTO jobs (id, type, status, progress, total, error, created_by, project_id, "
            "payload, next_item, failed_item) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
            f"RETURNING {_JOB_COLS}",
            (job.id, job.type, job.status.value, job.progress, job.total, job.error,
             job.created_by, job.project_id, Jsonb(job.payload), job.next_item, job.failed_item),
        )

    def get(self, job_id):
        return self._one(f"SELECT {_JOB_COLS} FROM jobs WHERE id = %s", (job_id,))

    def claim(self, job_id, stale_before):
        return self._one(
            "UPDATE jobs SET status = 'RUNNING', updated_at = now() WHERE id = %s AND "
            f"(status = 'QUEUED' OR (status = 'RUNNING' AND updated_at < %s)) RETURNING {_JOB_COLS}",
            (job_id, stale_before),
        )

    def commit_item(self, job_id, index) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "UPDATE jobs SET next_item = %s, progress = %s, updated_at = now() WHERE id = %s",
                (index + 1, index + 1, job_id),
            )

    def finish(self, job_id, status, error, failed_item) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "UPDATE jobs SET status = %s, error = %s, failed_item = %s, updated_at = now() "
                "WHERE id = %s",
                (status.value, error, failed_item, job_id),
            )

    def requeue(self, job_id, stale_before):
        return self._one(
            "UPDATE jobs SET status = 'QUEUED', error = NULL, failed_item = NULL, updated_at = now() "
            "WHERE id = %s AND (status = 'FAILED' OR (status = 'RUNNING' AND updated_at < %s)) "
            f"RETURNING {_JOB_COLS}",
            (job_id, stale_before),
        )
