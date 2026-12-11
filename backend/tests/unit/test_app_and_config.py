import pytest
from fastapi.testclient import TestClient

from app.config import ConfigurationError, Settings
from app.main import app


def test_health_endpoint():
    resp = TestClient(app).get("/healthz")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_settings_default_to_placeholders_and_fake_providers():
    s = Settings(_env_file=None)
    assert s.gcp_project_id.startswith("REPLACE_")
    assert s.llm_provider == "fake" and s.embedding_provider == "fake"


def test_settings_read_environment(monkeypatch):
    monkeypatch.setenv("GCP_PROJECT_ID", "demo-project")
    monkeypatch.setenv("GCP_REGION", "europe-west4")
    monkeypatch.setenv("LLM_MODEL_ID", "gemini-x")
    s = Settings(_env_file=None)
    s.require_gcp()
    assert s.llm_model_id == "gemini-x"


def test_require_gcp_rejects_placeholders():
    with pytest.raises(ConfigurationError, match="GCP_PROJECT_ID"):
        Settings(_env_file=None).require_gcp()


def test_database_url_built_from_parts_with_escaping():
    s = Settings(_env_file=None, db_host="10.0.0.5", db_password="p@ss/word")
    assert s.database_url == "postgresql://rfp_app:p%40ss%2Fword@10.0.0.5:5432/rfp"


def test_database_url_override(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://x@h/db")
    assert Settings(_env_file=None).database_url == "postgresql://x@h/db"
