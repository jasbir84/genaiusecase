"""AuditRepository against PostgreSQL. Same TEST_DATABASE_URL rules as test_schema_db.py."""
import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest

from app.infrastructure.migrate import apply_migrations
from app.infrastructure.repositories import PostgresAuditRepository
from app.services.audit import AuditFilter, AuditService

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]


def test_record_and_filter_in_postgres():
    apply_migrations(URL)
    service = AuditService(PostgresAuditRepository(URL))
    actor, other, project = uuid4(), uuid4(), uuid4()
    marker = f"T-{uuid4()}"
    service.record(actor, marker, ("rfp", "1"), project_id=project)
    service.record(other, marker, ("rfp", "2"))
    f = AuditFilter(action=marker)
    assert len(service.query(f)) == 2
    assert [e.actor_id for e in service.query(AuditFilter(action=marker, user_id=actor))] == [actor]
    assert len(service.query(AuditFilter(action=marker, project_id=project))) == 1
    now = datetime.now(UTC)
    assert service.query(AuditFilter(action=marker, start=now + timedelta(hours=1))) == []
    assert len(service.query(AuditFilter(action=marker, end=now + timedelta(hours=1)))) == 2
    with psycopg.connect(URL, autocommit=True) as conn:
        with pytest.raises((psycopg.errors.RaiseException, psycopg.errors.InsufficientPrivilege)):
            conn.execute("DELETE FROM audit_log WHERE action = %s", (marker,))
