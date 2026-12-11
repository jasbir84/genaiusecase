"""Access_Control and audit endpoint examples, and Property 24."""
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from hypothesis import given, strategies as st

from app.api.deps import require_action, require_project_member, require_role
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.repositories import (
    InMemoryAuditRepository,
    InMemoryProjectRepository,
    InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import (
    Action,
    PERMISSIONS,
    Role,
    User,
    can_access_project,
    is_permitted,
)
from app.services.audit import ACCESS_DENIED, AuditService

# Independent copy of the design.md permission table (Yes = allowed).
TABLE = {
    "CREATE_PROJECT": (True, True, True),
    "UPLOAD_RFP": (True, True, True),
    "EDIT_REQUIREMENTS": (True, True, True),
    "GENERATE_DRAFT": (True, True, True),
    "EDIT_DRAFT": (True, True, True),
    "COMMENT_DRAFT": (True, True, True),
    "APPROVE_DRAFT": (False, True, True),
    "REJECT_DRAFT": (False, True, True),
    "MANAGE_KNOWLEDGE_BASE": (False, False, True),
    "MANAGE_TEMPLATES": (False, False, True),
    "MANAGE_USERS": (False, False, True),
    "VIEW_AUDIT_LOG": (False, False, True),
    "VIEW_QUALITY_REPORT": (False, False, True),
}
ROLE_COLUMN = {Role.CONSULTANT: 0, Role.REVIEWER: 1, Role.ADMIN: 2}


def make_user(role: Role, name: str | None = None) -> User:
    name = name or role.value.lower()
    return User(uuid4(), f"{name}@example.com", name, role)


def build(users: list[User], members: dict[UUID, set[UUID]] | None = None):
    app = create_app()
    audit_repo = InMemoryAuditRepository()
    app.state.audit_service = AuditService(audit_repo)
    app.state.user_repository = InMemoryUserRepository(users)
    app.state.project_repository = InMemoryProjectRepository(members)
    app.state.token_verifier = FakeTokenVerifier({f"tok-{u.id}": u.email for u in users})

    for action in Action:
        app.add_api_route(
            f"/act/{action.value}", lambda: {"ok": True}, dependencies=[Depends(require_action(action))]
        )
    app.add_api_route(
        "/projects/{project_id}/thing", lambda: {"ok": True}, dependencies=[Depends(require_project_member)]
    )
    return app, audit_repo


def auth(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer tok-{user.id}"}


def test_table_matches_design_for_every_cell():
    assert set(TABLE) == {a.value for a in Action}
    for action, cells in TABLE.items():
        for role, col in ROLE_COLUMN.items():
            assert is_permitted(role, Action(action)) is cells[col]


# Feature: rfp-analysis-proposal-platform, Property 24: Role permission matrix is enforced
@given(role=st.sampled_from(list(Role)), action=st.sampled_from(list(Action)))
def test_property_24_role_permission_matrix(role, action):
    expected = TABLE[action.value][ROLE_COLUMN[role]]
    assert is_permitted(role, action) is expected
    user = make_user(role)
    app, audit = build([user])
    resp = TestClient(app).get(f"/act/{action.value}", headers=auth(user))
    assert resp.status_code == (200 if expected else 403)
    denied = [e for e in audit.entries if e.action == ACCESS_DENIED]
    assert len(denied) == (0 if expected else 1)


# Feature: rfp-analysis-proposal-platform, Property 24: Role permission matrix is enforced
@given(
    role=st.sampled_from(list(Role)),
    other_members=st.integers(0, 4),
    include_user=st.booleans(),
)
def test_property_24_project_membership(role, other_members, include_user):
    user = make_user(role)
    members = {uuid4() for _ in range(other_members)}
    if include_user:
        members.add(user.id)
    project = uuid4()
    expected = (not members) or include_user or role is Role.ADMIN
    assert can_access_project(user, members) is expected
    app, audit = build([user], {project: members})
    resp = TestClient(app).get(f"/projects/{project}/thing", headers=auth(user))
    assert resp.status_code == (200 if expected else 403)
    if not expected:
        (entry,) = audit.entries
        assert entry.action == ACCESS_DENIED and entry.details["project_id"] == str(project)


def test_unauthenticated_and_bad_token_get_401():
    user = make_user(Role.ADMIN)
    app, _ = build([user])
    client = TestClient(app)
    assert client.get("/act/VIEW_AUDIT_LOG").status_code == 401
    assert client.get("/act/VIEW_AUDIT_LOG", headers={"Authorization": "Bearer nope"}).status_code == 401


def test_valid_token_without_account_is_403_and_audited():
    app, audit = build([])
    app.state.token_verifier = FakeTokenVerifier({"t": "ghost@example.com"})
    resp = TestClient(app).get("/act/CREATE_PROJECT", headers={"Authorization": "Bearer t"})
    assert resp.status_code == 403
    assert [e.action for e in audit.entries] == [ACCESS_DENIED]


def test_require_role_directly():
    user = make_user(Role.REVIEWER)
    app, _ = build([user])
    app.add_api_route("/admin-only", lambda: 1, dependencies=[Depends(require_role(Role.ADMIN))])
    assert TestClient(app).get("/admin-only", headers=auth(user)).status_code == 403


def test_every_action_has_a_permission_row():
    assert set(PERMISSIONS) == set(Action)


def test_audit_endpoint_is_admin_only_and_filters():
    admin, consultant = make_user(Role.ADMIN), make_user(Role.CONSULTANT)
    app, _ = build([admin, consultant])
    client = TestClient(app)
    assert client.get("/audit", headers=auth(consultant)).status_code == 403
    service: AuditService = app.state.audit_service
    project = uuid4()
    service.record(consultant.id, "UPLOAD", ("rfp", "1"), project_id=project)
    service.record(admin.id, "DELETE", ("rfp", "2"))
    body = client.get("/audit", params={"user": str(consultant.id)}, headers=auth(admin)).json()
    assert [e["action"] for e in body] == [ACCESS_DENIED, "UPLOAD"]  # the 403 above is in the log
    body = client.get("/audit", params={"project": str(project), "action": "UPLOAD"}, headers=auth(admin)).json()
    assert len(body) == 1
    # The consultant's own denied call was recorded and is visible to the admin.
    body = client.get("/audit", params={"action": ACCESS_DENIED}, headers=auth(admin)).json()
    assert [e["actor_id"] for e in body] == [str(consultant.id)]
