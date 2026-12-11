from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from app.api.deps import get_audit_service, require_action
from app.services.access_control import Action
from app.services.audit import AuditFilter, AuditService

router = APIRouter()


class AuditEntryOut(BaseModel):
    id: int
    ts: datetime
    actor_id: UUID | None
    action: str
    target_type: str | None
    target_id: str | None
    details: dict[str, Any]


@router.get(
    "/audit",
    response_model=list[AuditEntryOut],
    dependencies=[Depends(require_action(Action.VIEW_AUDIT_LOG))],
)
def query_audit(
    audit: Annotated[AuditService, Depends(get_audit_service)],
    user: UUID | None = None,
    action: str | None = None,
    project: UUID | None = None,
    start: datetime | None = Query(None, description="Inclusive, timezone-aware"),
    end: datetime | None = Query(None, description="Inclusive, timezone-aware"),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
):
    f = AuditFilter(user_id=user, action=action, project_id=project, start=start, end=end)
    return audit.query(f, limit, offset)
