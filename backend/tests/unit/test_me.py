"""GET /me returns the authenticated user's role for the frontend."""
from uuid import uuid4
from fastapi.testclient import TestClient
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.repositories import InMemoryAuditRepository, InMemoryUserRepository
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditService
def _client(user: User) -> TestClient:
    app = create_app()
    app.state.audit_service = AuditService(InMemoryAuditRepository())
    app.state.user_repository = InMemoryUserRepository([user])
    app.state.token_verifier = FakeTokenVerifier({"tok": user.email})
    return TestClient(app)
def test_me_returns_current_user():
    user = User(uuid4(), "rev@example.com", "rev", Role.REVIEWER)
    r = _client(user).get("/me", headers={"Authorization": "Bearer tok"})
    assert r.status_code == 200
    assert r.json() == {"id": str(user.id), "email": user.email, "name": "rev", "role": user.role.value}
def test_me_requires_authentication():
    user = User(uuid4(), "rev@example.com", "rev", Role.REVIEWER)
    assert _client(user).get("/me").status_code == 401


def test_me_accepts_iap_assertion_header():
    user = User(uuid4(), "rev@example.com", "rev", Role.REVIEWER)
    r = _client(user).get("/me", headers={"X-Goog-IAP-JWT-Assertion": "tok"})
    assert r.status_code == 200
    assert r.json()["email"] == user.email


def test_me_rejects_invalid_iap_assertion():
    user = User(uuid4(), "rev@example.com", "rev", Role.REVIEWER)
    assert _client(user).get("/me", headers={"X-Goog-IAP-JWT-Assertion": "bad"}).status_code == 401
