"""Persistence for users, project membership and the audit log.

``Postgres*`` classes use psycopg and run as the ``rfp_app`` role, which can only INSERT
and SELECT on ``audit_log``. ``InMemory*`` classes are the test fakes.
"""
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
                "failure_reason FROM rfp_files WHERE project_id = %s ORDER BY name, id",
                (project_id,),
            ).fetchall()
        return [ProjectFile(**r) for r in rows]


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
