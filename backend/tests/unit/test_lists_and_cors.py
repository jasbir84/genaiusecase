"""GET /projects, GET /users and the CORS setting."""
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.config import ConfigurationError, Settings
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.repositories import (
    InMemoryAuditRepository, InMemoryProjectRepository, InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditService
from app.services.projects import ProjectService


def _env(settings=None):
    users = {r: User(uuid4(), f"{r.value.lower()}@example.com", f"Name {r.value}", r) for r in Role}
    repo = InMemoryProjectRepository()
    app = create_app(settings)
    audit = AuditService(InMemoryAuditRepository())
    app.state.audit_service = audit
    app.state.user_repository = InMemoryUserRepository(list(users.values()))
    app.state.project_repository = repo
    app.state.project_service = ProjectService(repo, None, None, audit)
    app.state.token_verifier = FakeTokenVerifier({f"t-{r.value}": u.email for r, u in users.items()})
    h = lambda r: {"Authorization": f"Bearer t-{r.value}"}
    return TestClient(app), users, repo, h


def test_list_projects_returns_only_accessible_projects():
    client, users, repo, h = _env()
    open_p = repo.create_project("Open", "C", users[Role.ADMIN].id)
    mine = repo.create_project("Mine", "C", users[Role.ADMIN].id)
    other = repo.create_project("Other", "C", users[Role.ADMIN].id)
    repo.add_member(mine.id, users[Role.CONSULTANT].id)
    repo.add_member(other.id, users[Role.REVIEWER].id)
    names = lambda role: {p["name"] for p in client.get("/projects", headers=h(role)).json()}
    assert names(Role.CONSULTANT) == {"Open", "Mine"}
    assert names(Role.REVIEWER) == {"Open", "Other"}
    assert names(Role.ADMIN) == {"Open", "Mine", "Other"}
    assert client.get("/projects").status_code == 401
    assert open_p.id  # created above


def test_list_users_shows_contact_details_to_administrators_only():
    client, users, _, h = _env()
    admin = client.get("/users", headers=h(Role.ADMIN)).json()
    assert {u["email"] for u in admin} == {u.email for u in users.values()}
    assert all(u["role"] for u in admin)
    plain = client.get("/users", headers=h(Role.CONSULTANT)).json()
    assert {u["id"] for u in plain} == {str(u.id) for u in users.values()}
    assert all(set(u) == {"id", "name"} for u in plain)
    assert client.get("/users").status_code == 401


def test_cors_is_disabled_by_default():
    client, *_ = _env()
    r = client.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert "access-control-allow-origin" not in r.headers


def test_cors_allows_only_configured_origins():
    client, *_ = _env(Settings(cors_allowed_origins="http://localhost:5173, https://app.example.com/"))
    ok = client.options("/me", headers={"Origin": "https://app.example.com",
                                        "Access-Control-Request-Method": "GET",
                                        "Access-Control-Request-Headers": "authorization"})
    assert ok.headers["access-control-allow-origin"] == "https://app.example.com"
    assert "access-control-allow-credentials" not in ok.headers
    bad = client.options("/me", headers={"Origin": "https://evil.example.com",
                                         "Access-Control-Request-Method": "GET"})
    assert "access-control-allow-origin" not in bad.headers


def test_cors_wildcard_is_refused():
    with pytest.raises(ConfigurationError):
        create_app(Settings(cors_allowed_origins="*"))
