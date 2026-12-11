"""Applies the migrations to a real PostgreSQL with pgvector.

Skipped unless TEST_DATABASE_URL points at an empty, disposable database whose role can
create extensions and roles. Example:
    TEST_DATABASE_URL=postgresql://localhost/rfp_test uv run --project backend pytest backend
"""

import os

import psycopg
import pytest

from app.infrastructure.migrate import apply_migrations

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]


def test_migrations_apply_and_audit_log_is_append_only():
    apply_migrations(URL)
    assert apply_migrations(URL) == []  # idempotent rerun
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute("INSERT INTO audit_log (action) VALUES ('TEST')")
        for stmt in ("UPDATE audit_log SET action = 'X'", "DELETE FROM audit_log"):
            with pytest.raises(psycopg.errors.RaiseException):
                conn.execute(stmt)
        privs = {
            row[0]
            for row in conn.execute(
                "SELECT privilege_type FROM information_schema.role_table_grants "
                "WHERE grantee = 'rfp_app' AND table_name = 'audit_log'"
            )
        }
        assert privs == {"INSERT", "SELECT"}
