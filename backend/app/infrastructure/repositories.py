"""Persistence for users, project membership and the audit log.

``Postgres*`` classes use psycopg and run as the ``rfp_app`` role, which can only INSERT
and SELECT on ``audit_log``. ``InMemory*`` classes are the test fakes.
"""
import dataclasses
import itertools
import logging
import math
import re
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.access_control import Role, User, can_access_project
from app.services.audit import AuditEntry, AuditFilter, matches
from app.services.drafts import (
    Citation, Comment, ComplianceStatus, Confidence, DraftResponse, DraftStatus, DraftVersion,
    QualityRecord, VersionConflict,
)
from app.services.knowledge import (
    CandidateFilters, DocCategory, DocStatus, HashConflict, KnowledgeDocument, Passage, query_words,
)
from app.services.projects import Project, ProjectFile
from app.services.proposal import ProposalDraft, Template
from app.services.requirements import Requirement, RequirementType
from app.services.summary import SummaryItem
from app.services.rfp_parser import Section


logger = logging.getLogger(__name__)
class InMemoryUserRepository:
    def __init__(self, users: list[User] | None = None) -> None:
        self.by_email = {u.email.lower(): u for u in users or []}

    def get_by_email(self, email: str) -> User | None:
        return self.by_email.get(email.lower())

    def get_by_id(self, user_id: UUID) -> User | None:
        return next((u for u in self.by_email.values() if u.id == user_id), None)

    def list_users(self) -> list[User]:
        return sorted(self.by_email.values(), key=lambda u: (u.name.lower(), u.email))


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

    def list_projects(self, user: User) -> list[Project]:
        return sorted((p for p in self._projects.values()
                       if can_access_project(user, self.member_ids(p.id))),
                      key=lambda p: (p.created_at, p.id), reverse=True)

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

    def set_compliance_status(self, requirement_id: UUID, status: str) -> None:
        if requirement_id in self.by_id:
            self.by_id[requirement_id] = dataclasses.replace(
                self.by_id[requirement_id], compliance_status=status)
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
class InMemoryKnowledgeRepository:
    """Same rules as the schema: one non-FAILED document per content hash, replace swaps atomically."""

    def __init__(self) -> None:
        self.documents: dict[UUID, KnowledgeDocument] = {}
        self.passages: dict[UUID, list[Passage]] = {}

    def _hash_taken(self, content_hash: str, except_id: UUID | None = None) -> bool:
        return any(d.content_hash == content_hash and d.status is not DocStatus.FAILED
                   and d.id != except_id for d in self.documents.values())

    def find_by_hash(self, content_hash: str) -> KnowledgeDocument | None:
        return next((d for d in self.documents.values()
                     if d.content_hash == content_hash and d.status is not DocStatus.FAILED), None)

    def get(self, doc_id: UUID) -> KnowledgeDocument | None:
        return self.documents.get(doc_id)

    def list_all(self) -> list[KnowledgeDocument]:
        return sorted(self.documents.values(), key=lambda d: (d.name, str(d.id)))

    def add_document_with_passages(self, doc: KnowledgeDocument, passages: list[Passage]) -> None:
        if self._hash_taken(doc.content_hash):
            raise HashConflict()
        self.documents[doc.id] = doc
        self.passages[doc.id] = list(passages)

    def add_failed(self, doc: KnowledgeDocument) -> None:
        self.documents[doc.id] = doc
        self.passages[doc.id] = []

    def replace_passages(self, doc_id: UUID, content_hash: str, passages: list[Passage]):
        doc = self.documents.get(doc_id)
        if doc is None:
            return None
        if self._hash_taken(content_hash, except_id=doc_id):
            raise HashConflict()
        updated = dataclasses.replace(
            doc, content_hash=content_hash, version=doc.version + 1, failure_reason=None)
        self.documents[doc_id], self.passages[doc_id] = updated, list(passages)  # swap together
        return updated

    def set_failure_reason(self, doc_id: UUID, reason: str | None) -> None:
        if doc_id in self.documents:
            self.documents[doc_id] = dataclasses.replace(self.documents[doc_id], failure_reason=reason)

    def set_status(self, doc_id: UUID, status: DocStatus) -> KnowledgeDocument | None:
        if doc_id not in self.documents:
            return None
        self.documents[doc_id] = dataclasses.replace(self.documents[doc_id], status=status)
        return self.documents[doc_id]

    def delete(self, doc_id: UUID) -> bool:
        self.passages.pop(doc_id, None)
        return self.documents.pop(doc_id, None) is not None

    def passages_for(self, doc_id: UUID) -> list[Passage]:
        return list(self.passages.get(doc_id, []))

    def get_passage(self, passage_id: UUID) -> Passage | None:
        return next((p for ps in self.passages.values() for p in ps if p.id == passage_id), None)
    def all_passages(self) -> list[Passage]:
        return [p for ps in self.passages.values() for p in ps]
    def _active(self, filters: CandidateFilters):
        for doc in self.documents.values():
            if (doc.status is DocStatus.ACTIVE
                    and filters.category in (None, doc.category)
                    and filters.industry in (None, doc.industry)
                    and filters.technology in (None, doc.technology)):
                for p in self.passages.get(doc.id, []):
                    yield p, doc
    def vector_candidates(self, embedding: list[float], filters: CandidateFilters, limit: int):
        def cosine(p: Passage) -> float:
            a, b = embedding, p.embedding
            dot = sum(x * y for x, y in zip(a, b))
            norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
            return dot / norm if norm else 0.0
        rows = [(cosine(p), p, d) for p, d in self._active(filters) if p.embedding is not None]
        rows.sort(key=lambda r: (-r[0], str(r[1].id)))
        return [(p, d) for _, p, d in rows[:limit]]
    def text_candidates(self, query: str, filters: CandidateFilters, limit: int):
        words = query_words(query)
        rows = []
        for p, d in self._active(filters):
            have = set(re.findall(r"[A-Za-z0-9]+", p.text.lower()))
            hits = sum(1 for w in words if w in have)
            if hits:
                rows.append((hits, p, d))
        rows.sort(key=lambda r: (-r[0], str(r[1].id)))
        return [(p, d) for _, p, d in rows[:limit]]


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

    def list_users(self) -> list[User]:
        with psycopg.connect(self.conninfo) as conn:
            rows = conn.execute(
                "SELECT id, email, name, role FROM users ORDER BY lower(name), email"
            ).fetchall()
        return [User(r[0], r[1], r[2], Role(r[3])) for r in rows]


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

    def list_projects(self, user: User) -> list[Project]:
        """Projects the user may open (12.5): all for an Administrator, otherwise those with
        no member list or with the user as a member."""
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT id, name, customer_name, created_by, created_at FROM projects p "
                "WHERE %(admin)s OR NOT EXISTS (SELECT 1 FROM project_members m WHERE m.project_id = p.id) "
                "OR EXISTS (SELECT 1 FROM project_members m WHERE m.project_id = p.id AND m.user_id = %(uid)s) "
                "ORDER BY created_at DESC, id",
                {"admin": user.role is Role.ADMIN, "uid": user.id},
            ).fetchall()
        return [Project(**r) for r in rows]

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

    def set_compliance_status(self, requirement_id: UUID, status: str) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("UPDATE requirements SET compliance_status = %s::compliance_status "
                         "WHERE id = %s", (status, requirement_id))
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
_DOC_COLS = ("id, name, category, industry, technology, owner, effective_date, status, "
             "content_hash, version, failure_reason")


def _document(row: dict) -> KnowledgeDocument:
    return KnowledgeDocument(**{**row, "category": DocCategory(row["category"]),
                                "status": DocStatus(row["status"])})


def vector_text(embedding: list[float]) -> str:
    """pgvector text input form; cast with ``%s::vector``."""
    return "[" + ",".join(repr(float(v)) for v in embedding) + "]"


class PostgresKnowledgeRepository:
    """Replace and delete are single transactions. Passages go with their document through
    ``ON DELETE CASCADE``."""

    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    @staticmethod
    def _insert_document(conn, doc: KnowledgeDocument) -> None:
        conn.execute(
            f"INSERT INTO knowledge_documents ({_DOC_COLS}) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (doc.id, doc.name, doc.category.value, doc.industry, doc.technology, doc.owner,
             doc.effective_date, doc.status.value, doc.content_hash, doc.version, doc.failure_reason))

    @staticmethod
    def _insert_passages(conn, passages: list[Passage]) -> None:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO passages (id, document_id, text, location, embedding) "
                "VALUES (%s,%s,%s,%s,%s::vector)",
                [(p.id, p.document_id, p.text, p.location,
                  None if p.embedding is None else vector_text(p.embedding)) for p in passages])

    def find_by_hash(self, content_hash: str) -> KnowledgeDocument | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                f"SELECT {_DOC_COLS} FROM knowledge_documents "
                "WHERE content_hash = %s AND status <> 'FAILED'", (content_hash,)).fetchone()
        return None if row is None else _document(row)

    def get(self, doc_id: UUID) -> KnowledgeDocument | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                f"SELECT {_DOC_COLS} FROM knowledge_documents WHERE id = %s", (doc_id,)).fetchone()
        return None if row is None else _document(row)

    def list_all(self) -> list[KnowledgeDocument]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                f"SELECT {_DOC_COLS} FROM knowledge_documents ORDER BY name, id").fetchall()
        return [_document(r) for r in rows]

    def add_document_with_passages(self, doc: KnowledgeDocument, passages: list[Passage]) -> None:
        try:
            with psycopg.connect(self.conninfo) as conn, conn.transaction():
                self._insert_document(conn, doc)
                self._insert_passages(conn, passages)
        except psycopg.errors.UniqueViolation:
            raise HashConflict() from None

    def add_failed(self, doc: KnowledgeDocument) -> None:
        with psycopg.connect(self.conninfo) as conn:
            self._insert_document(conn, doc)

    def replace_passages(self, doc_id: UUID, content_hash: str, passages: list[Passage]):
        try:
            with psycopg.connect(self.conninfo, row_factory=dict_row) as conn, conn.transaction():
                row = conn.execute(
                    "UPDATE knowledge_documents SET content_hash = %s, version = version + 1, "
                    f"failure_reason = NULL WHERE id = %s RETURNING {_DOC_COLS}",
                    (content_hash, doc_id)).fetchone()
                if row is None:
                    return None
                conn.execute("DELETE FROM passages WHERE document_id = %s", (doc_id,))
                self._insert_passages(conn, passages)
        except psycopg.errors.UniqueViolation:
            raise HashConflict() from None
        return _document(row)

    def set_failure_reason(self, doc_id: UUID, reason: str | None) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("UPDATE knowledge_documents SET failure_reason = %s WHERE id = %s",
                         (reason, doc_id))

    def set_status(self, doc_id: UUID, status: DocStatus) -> KnowledgeDocument | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                f"UPDATE knowledge_documents SET status = %s WHERE id = %s RETURNING {_DOC_COLS}",
                (status.value, doc_id)).fetchone()
        return None if row is None else _document(row)

    def delete(self, doc_id: UUID) -> bool:
        with psycopg.connect(self.conninfo) as conn:
            cur = conn.execute("DELETE FROM knowledge_documents WHERE id = %s", (doc_id,))
            return cur.rowcount > 0

    def get_passage(self, passage_id: UUID) -> Passage | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            r = conn.execute("SELECT id, document_id, text, location FROM passages WHERE id = %s",
                             (passage_id,)).fetchone()
        return None if r is None else Passage(r["id"], r["document_id"], r["text"], r["location"])
    def passages_for(self, doc_id: UUID) -> list[Passage]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT id, document_id, text, location, embedding::text AS embedding "
                "FROM passages WHERE document_id = %s ORDER BY location, id", (doc_id,)).fetchall()
        return [Passage(r["id"], r["document_id"], r["text"], r["location"],
                        None if r["embedding"] is None else [float(x) for x in r["embedding"].strip("[]").split(",")])
                for r in rows]


    @staticmethod
    def _where(filters: CandidateFilters) -> tuple[str, list]:
        sql, params = "d.status = 'ACTIVE'", []
        for column, value in (("category", filters.category and filters.category.value),
                              ("industry", filters.industry), ("technology", filters.technology)):
            if value is not None:
                sql += f" AND d.{column} = %s"
                params.append(value)
        return sql, params
    @staticmethod
    def _pairs(rows: list[dict]) -> list[tuple[Passage, KnowledgeDocument]]:
        return [(Passage(r["pid"], r["id"], r["text"], r["location"] or ""),
                 _document({k: r[k] for k in r if k not in ("pid", "text", "location")}))
                for r in rows]
    def vector_candidates(self, embedding: list[float], filters: CandidateFilters, limit: int):
        where, params = self._where(filters)
        sql = (f"SELECT p.id AS pid, p.text, p.location, "
               f"{', '.join('d.' + c.strip() for c in _DOC_COLS.split(','))} "
               "FROM passages p JOIN knowledge_documents d ON d.id = p.document_id "
               f"WHERE {where} AND p.embedding IS NOT NULL "
               "ORDER BY p.embedding <=> %s::vector, p.id LIMIT %s")
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn, conn.transaction():
            try:  # pgvector 0.8+: keep scanning the HNSW index until the filtered LIMIT is filled
                with conn.transaction():
                    conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
            except psycopg.Error as exc:  # pgvector < 0.8: filtered queries may return fewer candidates
                logger.warning("hnsw.iterative_scan unavailable, continuing without it: %s", exc)
            rows = conn.execute(sql, (*params, vector_text(embedding), limit)).fetchall()
        return self._pairs(rows)
    def text_candidates(self, query: str, filters: CandidateFilters, limit: int):
        words = query_words(query)
        if not words:
            return []
        where, params = self._where(filters)
        sql = (f"SELECT p.id AS pid, p.text, p.location, "
               f"{', '.join('d.' + c.strip() for c in _DOC_COLS.split(','))} "
               "FROM passages p JOIN knowledge_documents d ON d.id = p.document_id, "
               "to_tsquery('english', %s) q "
               f"WHERE {where} AND p.tsv @@ q "
               "ORDER BY ts_rank_cd(p.tsv, q) DESC, p.id LIMIT %s")
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(sql, (" | ".join(words), *params, limit)).fetchall()
        return self._pairs(rows)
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


class InMemoryDraftRepository:
    """``knowledge`` (an InMemoryKnowledgeRepository) lets a new Citation record its document id."""
    def __init__(self, knowledge=None) -> None:
        self.knowledge = knowledge
        self.drafts: dict[UUID, DraftResponse] = {}
        self.versions: dict[UUID, list[DraftVersion]] = {}
        self.citations: dict[UUID, list[Citation]] = {}
        self.comments: dict[UUID, list[Comment]] = {}
    def get(self, draft_id: UUID) -> DraftResponse | None:
        return self.drafts.get(draft_id)
    def get_for_requirement(self, requirement_id: UUID) -> DraftResponse | None:
        return next((d for d in self.drafts.values() if d.requirement_id == requirement_id), None)
    def list_versions(self, draft_id: UUID) -> list[DraftVersion]:
        return list(self.versions.get(draft_id, []))
    def save(self, draft: DraftResponse, version: DraftVersion | None) -> None:
        if version is not None:
            self.versions.setdefault(draft.id, []).append(version)
        self.drafts[draft.id] = draft
        old = {c.passage_id: c for c in self.citations.get(draft.id, [])}
        out = []
        for pid in dict.fromkeys(draft.citation_ids):
            if pid in old:
                out.append(old[pid])
                continue
            p = self.knowledge.get_passage(pid) if self.knowledge is not None else None
            out.append(Citation(uuid4(), draft.id, pid, None if p is None else p.document_id))
        self.citations[draft.id] = out
    def save_checked(self, draft, version, expected_version_id) -> None:
        current = self.drafts.get(draft.id)
        latest = None if current is None else current.current_version_id
        if latest != expected_version_id:
            raise VersionConflict(latest)
        self.save(draft, version)
    def set_rating(self, draft_id: UUID, rating: str) -> None:
        if draft_id in self.drafts:
            self.drafts[draft_id] = dataclasses.replace(self.drafts[draft_id], rating=rating)
    def quality_records(self) -> list[QualityRecord]:
        return [QualityRecord(d.id, d.status, d.confidence, d.rating,
                              any((v.edit_distance or 0) > 0 for v in self.versions.get(d.id, [])))
                for d in self.drafts.values()]
    def list_citations(self, draft_id: UUID) -> list[Citation]:
        return list(self.citations.get(draft_id, []))
    def get_citation(self, citation_id: UUID) -> Citation | None:
        return next((c for cs in self.citations.values() for c in cs if c.id == citation_id), None)
    def add_comment(self, comment: Comment) -> None:
        self.comments.setdefault(comment.draft_id, []).append(comment)
    def list_comments(self, draft_id: UUID) -> list[Comment]:
        return list(self.comments.get(draft_id, []))
_DRAFT_COLS = ("d.id, d.requirement_id, d.status, d.current_version_id, d.confidence, "
               "d.suggested_compliance, d.unsupported_claims, d.needs_review, d.rating, "
               "coalesce(v.text, '') AS text, "
               "coalesce((SELECT array_agg(c.passage_id ORDER BY c.id) FROM citations c "
               "WHERE c.draft_id = d.id), '{}') AS citation_ids")
_DRAFT_FROM = ("FROM draft_responses d LEFT JOIN draft_versions v ON v.id = d.current_version_id")


def _draft(row: dict) -> DraftResponse:
    return DraftResponse(
        row["id"], row["requirement_id"], DraftStatus(row["status"]), row["current_version_id"],
        None if row["confidence"] is None else Confidence(row["confidence"]),
        ComplianceStatus(row["suggested_compliance"]), tuple(row["unsupported_claims"]),
        row["needs_review"], row["rating"], row["text"], tuple(row["citation_ids"]))


class PostgresDraftRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def _one(self, where: str, param: UUID) -> DraftResponse | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(f"SELECT {_DRAFT_COLS} {_DRAFT_FROM} WHERE {where} "
                               "ORDER BY d.id LIMIT 1", (param,)).fetchone()
        return None if row is None else _draft(row)

    def get(self, draft_id: UUID) -> DraftResponse | None:
        return self._one("d.id = %s", draft_id)

    def get_for_requirement(self, requirement_id: UUID) -> DraftResponse | None:
        return self._one("d.requirement_id = %s", requirement_id)

    def list_versions(self, draft_id: UUID) -> list[DraftVersion]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT id, draft_id, text, author_id, created_at, model_id, edit_distance "
                "FROM draft_versions WHERE draft_id = %s ORDER BY created_at, id",
                (draft_id,)).fetchall()
        return [DraftVersion(**r) for r in rows]

    def save(self, draft: DraftResponse, version: DraftVersion | None) -> None:
        with psycopg.connect(self.conninfo) as conn:
            self._write(conn, draft, version)
    def save_checked(self, draft: DraftResponse, version: DraftVersion | None,
                     expected_version_id: UUID | None) -> None:
        with psycopg.connect(self.conninfo) as conn:
            row = conn.execute("SELECT current_version_id FROM draft_responses WHERE id = %s "
                               "FOR UPDATE", (draft.id,)).fetchone()
            latest = None if row is None else row[0]
            if latest != expected_version_id:
                raise VersionConflict(latest)
            self._write(conn, draft, version)
    @staticmethod
    def _write(conn, draft: DraftResponse, version: DraftVersion | None) -> None:
        """One transaction. ``current_version_id`` is a deferred foreign key, so the draft row can
        be written before its version. A Citation that is kept keeps its row (and document id)."""
        conn.execute(
            "INSERT INTO draft_responses (id, requirement_id, status, current_version_id, "
            "confidence, suggested_compliance, unsupported_claims, needs_review, rating) "
            "VALUES (%s,%s,%s::draft_status,%s,%s::confidence,%s::compliance_status,%s,%s,%s) "
            "ON CONFLICT (id) DO UPDATE SET status = EXCLUDED.status, "
            "current_version_id = EXCLUDED.current_version_id, "
            "confidence = EXCLUDED.confidence, "
            "suggested_compliance = EXCLUDED.suggested_compliance, "
            "unsupported_claims = EXCLUDED.unsupported_claims, "
            "needs_review = EXCLUDED.needs_review, rating = EXCLUDED.rating",
            (draft.id, draft.requirement_id, draft.status.value, draft.current_version_id,
             None if draft.confidence is None else draft.confidence.value,
             draft.suggested_compliance.value, Jsonb(list(draft.unsupported_claims)),
             draft.needs_review, draft.rating))
        if version is not None:
            conn.execute(
                "INSERT INTO draft_versions (id, draft_id, text, author_id, created_at, "
                "model_id, edit_distance) VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT (id) DO NOTHING",
                (version.id, version.draft_id, version.text, version.author_id,
                 version.created_at, version.model_id, version.edit_distance))
        conn.execute("DELETE FROM citations WHERE draft_id = %s AND passage_id <> ALL(%s::uuid[])",
                     (draft.id, list(draft.citation_ids)))
        for passage_id in dict.fromkeys(draft.citation_ids):
            conn.execute(
                "INSERT INTO citations (draft_id, passage_id, document_id) VALUES "
                "(%s, %s, (SELECT document_id FROM passages WHERE id = %s)) "
                "ON CONFLICT (draft_id, passage_id) DO NOTHING", (draft.id, passage_id, passage_id))
    def set_rating(self, draft_id: UUID, rating: str) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("UPDATE draft_responses SET rating = %s WHERE id = %s", (rating, draft_id))
    def quality_records(self) -> list[QualityRecord]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute(
                "SELECT d.id, d.status, d.confidence, d.rating, EXISTS (SELECT 1 FROM "
                "draft_versions v WHERE v.draft_id = d.id AND v.edit_distance > 0) AS edited "
                "FROM draft_responses d").fetchall()
        return [QualityRecord(r["id"], DraftStatus(r["status"]),
                              None if r["confidence"] is None else Confidence(r["confidence"]),
                              r["rating"], r["edited"]) for r in rows]
    def list_citations(self, draft_id: UUID) -> list[Citation]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute("SELECT id, draft_id, passage_id, document_id FROM citations "
                                "WHERE draft_id = %s ORDER BY id", (draft_id,)).fetchall()
        return [Citation(**r) for r in rows]
    def get_citation(self, citation_id: UUID) -> Citation | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            r = conn.execute("SELECT id, draft_id, passage_id, document_id FROM citations "
                             "WHERE id = %s", (citation_id,)).fetchone()
        return None if r is None else Citation(**r)
    def add_comment(self, comment: Comment) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute("INSERT INTO comments (id, draft_id, author_id, text, created_at) "
                         "VALUES (%s,%s,%s,%s,%s)", (comment.id, comment.draft_id,
                         comment.author_id, comment.text, comment.created_at))
    def list_comments(self, draft_id: UUID) -> list[Comment]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute("SELECT id, draft_id, author_id, text, created_at FROM comments "
                                "WHERE draft_id = %s ORDER BY created_at, id", (draft_id,)).fetchall()
        return [Comment(**r) for r in rows]


class InMemoryTemplateRepository:
    def __init__(self) -> None:
        self.by_id: dict[UUID, Template] = {}

    def list_all(self) -> list[Template]:
        return sorted(self.by_id.values(), key=lambda t: t.name)

    def get(self, template_id: UUID) -> Template | None:
        return self.by_id.get(template_id)

    def save(self, template: Template) -> None:
        self.by_id[template.id] = template


class InMemoryProposalRepository:
    def __init__(self) -> None:
        self.by_id: dict[UUID, ProposalDraft] = {}

    def get(self, proposal_id: UUID) -> ProposalDraft | None:
        return self.by_id.get(proposal_id)

    def save(self, proposal: ProposalDraft) -> None:
        self.by_id[proposal.id] = proposal


class PostgresTemplateRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    @staticmethod
    def _of(row: dict) -> Template:
        return Template(row["id"], row["name"], tuple(row["section_order"]), row["style_ref"],
                        dict(row["standard_content"]))

    def list_all(self) -> list[Template]:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            rows = conn.execute("SELECT id, name, section_order, style_ref, standard_content "
                                "FROM templates ORDER BY name, id").fetchall()
        return [self._of(r) for r in rows]

    def get(self, template_id: UUID) -> Template | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute("SELECT id, name, section_order, style_ref, standard_content "
                               "FROM templates WHERE id = %s", (template_id,)).fetchone()
        return None if row is None else self._of(row)

    def save(self, template: Template) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "INSERT INTO templates (id, name, section_order, style_ref, standard_content) "
                "VALUES (%s,%s,%s,%s,%s) ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name, "
                "section_order = EXCLUDED.section_order, style_ref = EXCLUDED.style_ref, "
                "standard_content = EXCLUDED.standard_content",
                (template.id, template.name, Jsonb(list(template.section_order)),
                 template.style_ref, Jsonb(template.standard_content)))


class PostgresProposalRepository:
    def __init__(self, conninfo: str) -> None:
        self.conninfo = conninfo

    def get(self, proposal_id: UUID) -> ProposalDraft | None:
        with psycopg.connect(self.conninfo, row_factory=dict_row) as conn:
            row = conn.execute(
                "SELECT id, project_id, template_id, sections, pending_requirement_ids, created_at "
                "FROM proposal_drafts WHERE id = %s", (proposal_id,)).fetchone()
        return None if row is None else ProposalDraft(
            row["id"], row["project_id"], row["template_id"], row["sections"],
            row["pending_requirement_ids"], row["created_at"])

    def save(self, proposal: ProposalDraft) -> None:
        with psycopg.connect(self.conninfo) as conn:
            conn.execute(
                "INSERT INTO proposal_drafts (id, project_id, template_id, sections, "
                "pending_requirement_ids, created_at) VALUES (%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (id) DO UPDATE SET sections = EXCLUDED.sections, "
                "pending_requirement_ids = EXCLUDED.pending_requirement_ids",
                (proposal.id, proposal.project_id, proposal.template_id, Jsonb(proposal.sections),
                 Jsonb(proposal.pending_requirement_ids), proposal.created_at))
