"""Access_Control rules (Req 12): roles, the permission table and project membership.

Pure functions only. The FastAPI dependencies that apply them are in ``app.api.deps``.
"""
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID


class Role(StrEnum):
    CONSULTANT = "CONSULTANT"
    REVIEWER = "REVIEWER"
    ADMIN = "ADMIN"


class Action(StrEnum):
    CREATE_PROJECT = "CREATE_PROJECT"
    UPLOAD_RFP = "UPLOAD_RFP"
    EDIT_REQUIREMENTS = "EDIT_REQUIREMENTS"
    GENERATE_DRAFT = "GENERATE_DRAFT"
    EDIT_DRAFT = "EDIT_DRAFT"
    COMMENT_DRAFT = "COMMENT_DRAFT"
    APPROVE_DRAFT = "APPROVE_DRAFT"
    REJECT_DRAFT = "REJECT_DRAFT"
    MANAGE_KNOWLEDGE_BASE = "MANAGE_KNOWLEDGE_BASE"
    MANAGE_TEMPLATES = "MANAGE_TEMPLATES"
    MANAGE_USERS = "MANAGE_USERS"
    VIEW_AUDIT_LOG = "VIEW_AUDIT_LOG"
    VIEW_QUALITY_REPORT = "VIEW_QUALITY_REPORT"


_ALL_ROLES = frozenset(Role)
_REVIEW_ROLES = frozenset({Role.REVIEWER, Role.ADMIN})
_ADMIN_ONLY = frozenset({Role.ADMIN})

# design.md "Access_Control" permission table, one row per action.
PERMISSIONS: dict[Action, frozenset[Role]] = {
    Action.CREATE_PROJECT: _ALL_ROLES,
    Action.UPLOAD_RFP: _ALL_ROLES,
    Action.EDIT_REQUIREMENTS: _ALL_ROLES,
    Action.GENERATE_DRAFT: _ALL_ROLES,
    Action.EDIT_DRAFT: _ALL_ROLES,
    Action.COMMENT_DRAFT: _ALL_ROLES,
    Action.APPROVE_DRAFT: _REVIEW_ROLES,
    Action.REJECT_DRAFT: _REVIEW_ROLES,
    Action.MANAGE_KNOWLEDGE_BASE: _ADMIN_ONLY,
    Action.MANAGE_TEMPLATES: _ADMIN_ONLY,
    Action.MANAGE_USERS: _ADMIN_ONLY,
    Action.VIEW_AUDIT_LOG: _ADMIN_ONLY,
    Action.VIEW_QUALITY_REPORT: _ADMIN_ONLY,
}


@dataclass(frozen=True)
class User:
    id: UUID
    email: str
    name: str
    role: Role  # exactly one role per user (12.2)


def is_permitted(role: Role, action: Action) -> bool:
    return role in PERMISSIONS[action]


def can_access_project(user: User, member_ids: frozenset[UUID] | set[UUID]) -> bool:
    """12.5: a project with a member list is open to its members and Administrators only.
    A project with no member list is open to every authenticated user."""
    if not member_ids:
        return True
    return user.role is Role.ADMIN or user.id in member_ids
def can_access_document(user: User) -> bool:
    """6.6: whether ``user`` may read the Passages of an ACTIVE knowledge document.
    The design has no access-scope column ("Passages inherit access scope from their document"
    without defining a scope), so every authenticated user may read every ACTIVE document. A future
    scope column changes only this function (the Retriever calls it once per document)."""
    return isinstance(user, User)
