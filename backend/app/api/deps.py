"""FastAPI dependencies for authentication, role checks and project membership (Req 12).

Collaborators come from ``app.state`` (set in ``create_app``), so tests can swap in fakes.
Denied calls return HTTP 403 and write an ``ACCESS_DENIED`` audit entry (12.8).
"""
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.infrastructure.oidc import InvalidTokenError
from app.services.access_control import Action, PERMISSIONS, Role, User, can_access_project
from app.services.audit import ACCESS_DENIED, AuditService

_bearer = HTTPBearer(auto_error=False)


def get_audit_service(request: Request) -> AuditService:
    return request.app.state.audit_service


def get_current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    audit: Annotated[AuditService, Depends(get_audit_service)],
    iap_assertion: Annotated[str | None, Header(alias="X-Goog-IAP-JWT-Assertion")] = None,
) -> User:
    """Authenticate the caller and map it to a user with one role (12.1, 12.2).

    Behind IAP the signed assertion arrives in ``X-Goog-IAP-JWT-Assertion``. A bearer token
    is also accepted (dev, tests, service callers). The assertion is always verified.
    """
    token = iap_assertion or (credentials.credentials if credentials else None)
    if token is None:
        raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Bearer"})
    try:
        claims = request.app.state.token_verifier.verify(token)
    except InvalidTokenError:
        raise HTTPException(
            401, "Invalid or expired token", headers={"WWW-Authenticate": "Bearer"}
        ) from None
    user = request.app.state.user_repository.get_by_email(claims.email)
    if user is None:
        audit.record(
            None, ACCESS_DENIED, details={"reason": "unknown user", "email": claims.email}
        )
        raise HTTPException(403, "No account for this identity")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def _deny(audit: AuditService, user: User, request: Request, details: dict, project_id=None) -> None:
    audit.record(
        user.id,
        ACCESS_DENIED,
        target=("route", request.url.path),
        details={"method": request.method, **details},
        project_id=project_id,
    )
    raise HTTPException(403, "You do not have permission to perform this action")


def require_role(*roles: Role):
    """Dependency allowing only the given roles. Returns the current user."""
    allowed = frozenset(roles)

    def dependency(
        request: Request,
        user: CurrentUser,
        audit: Annotated[AuditService, Depends(get_audit_service)],
    ) -> User:
        if user.role not in allowed:
            _deny(audit, user, request, {"role": user.role.value, "required": sorted(allowed)})
        return user

    return dependency


def require_action(action: Action):
    """Dependency enforcing one row of the permission table."""
    inner = require_role(*PERMISSIONS[action])

    def dependency(user: Annotated[User, Depends(inner)]) -> User:
        return user

    return dependency


def require_project_member(
    project_id: UUID,
    request: Request,
    user: CurrentUser,
    audit: Annotated[AuditService, Depends(get_audit_service)],
) -> User:
    """Dependency for routes with a ``project_id`` path parameter (12.5)."""
    members = request.app.state.project_repository.member_ids(project_id)
    if not can_access_project(user, members):
        _deny(audit, user, request, {"reason": "not a project member"}, project_id=project_id)
    return user
