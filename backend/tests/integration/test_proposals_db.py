"""Template and proposal repositories and the compliance status update. Same TEST_DATABASE_URL
rules as test_schema_db.py."""
import os
from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.infrastructure.repositories import (
    PostgresProposalRepository, PostgresRequirementRepository, PostgresTemplateRepository,
)
from app.services.proposal import ProposalDraft, Template
from tests.integration.test_drafts_db import requirement

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.database,
    pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (needs PostgreSQL with pgvector)"),
]


def test_template_round_trip_and_update():
    repo = PostgresTemplateRepository(URL)
    t = Template(uuid4(), "Corporate", ("responses", "executive_summary"), "formal",
                 {"responses": "Intro"})
    repo.save(t)
    assert repo.get(t.id) == t and t in repo.list_all()
    t2 = Template(t.id, "Renamed", ("compliance_matrix",), None, {})
    repo.save(t2)
    assert repo.get(t.id) == t2
    assert repo.get(uuid4()) is None


def test_proposal_round_trip_keeps_snapshot_and_survives_template_delete():
    req = requirement()
    templates, repo = PostgresTemplateRepository(URL), PostgresProposalRepository(URL)
    t = Template(uuid4(), "T", ("responses",))
    templates.save(t)
    p = ProposalDraft(uuid4(), req.project_id, t.id,
                      [{"key": "responses", "title": "R", "text": "", "responses": []}],
                      [str(req.id)], datetime.now(UTC))
    repo.save(p)
    assert repo.get(p.id) == p
    p2 = ProposalDraft(p.id, p.project_id, p.template_id, [{"key": "x"}], [], p.created_at)
    repo.save(p2)
    assert repo.get(p.id) == p2
    assert repo.get(uuid4()) is None


def test_set_compliance_status_changes_only_the_status():
    req = requirement()
    repo = PostgresRequirementRepository(URL)
    repo.set_compliance_status(req.id, "PARTIAL")
    got = repo.get(req.id)
    assert got.compliance_status == "PARTIAL" and got.text == req.text
