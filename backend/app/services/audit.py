"""AuditService (Req 13). Writes go to the append-only ``audit_log`` table."""
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

ACCESS_DENIED = "ACCESS_DENIED"


@dataclass(frozen=True)
class AuditEntry:
    id: int
    ts: datetime
    actor_id: UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def project_id(self) -> str | None:
        value = self.details.get("project_id")
        return None if value is None else str(value)


@dataclass(frozen=True)
class AuditFilter:
    """Every field that is set must match (13.3). ``start`` and ``end`` are inclusive."""

    user_id: UUID | None = None
    action: str | None = None
    project_id: UUID | None = None
    start: datetime | None = None
    end: datetime | None = None


def matches(entry: AuditEntry, f: AuditFilter) -> bool:
    return (
        (f.user_id is None or entry.actor_id == f.user_id)
        and (f.action is None or entry.action == f.action)
        and (f.project_id is None or entry.project_id == str(f.project_id))
        and (f.start is None or entry.ts >= f.start)
        and (f.end is None or entry.ts <= f.end)
    )


class AuditRepository(Protocol):
    def insert(
        self,
        actor_id: UUID | None,
        action: str,
        target_type: str | None,
        target_id: str | None,
        details: dict[str, Any],
    ) -> AuditEntry: ...

    def query(self, f: AuditFilter, limit: int, offset: int) -> list[AuditEntry]: ...


class AuditService:
    def __init__(self, repo: AuditRepository) -> None:
        self.repo = repo

    def record(
        self,
        actor: UUID | None,
        action: str,
        target: tuple[str, str] | None = None,
        details: dict[str, Any] | None = None,
        project_id: UUID | None = None,
    ) -> AuditEntry:
        """Append one entry. ``target`` is (type, id). ``project_id`` is stored in
        ``details["project_id"]`` so the log can be filtered by project."""
        data = dict(details or {})
        if project_id is not None:
            data["project_id"] = str(project_id)
        target_type, target_id = target if target else (None, None)
        return self.repo.insert(actor, action, target_type, target_id, data)

    def query(self, f: AuditFilter, limit: int = 100, offset: int = 0) -> list[AuditEntry]:
        """Matching entries, oldest first."""
        return self.repo.query(f, limit, offset)
