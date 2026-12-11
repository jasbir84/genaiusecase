"""Static checks on the SQL files. They run without a database."""

import re
from pathlib import Path

import pytest

MIG = Path(__file__).resolve().parents[2] / "migrations"
SQL = {p.name: p.read_text() for p in sorted(MIG.glob("*.sql"))}
ALL = "\n".join(SQL.values())

TABLES = [
    "users", "projects", "project_members", "rfp_files", "sections", "requirements",
    "rfp_summary_items", "knowledge_documents", "passages", "draft_responses",
    "draft_versions", "citations", "comments", "proposal_drafts", "templates", "jobs",
    "audit_log",
]
ENUMS = {
    "user_role": ["CONSULTANT", "REVIEWER", "ADMIN"],
    "requirement_type": [
        "functional", "non_functional", "compliance", "commercial", "submission_instruction",
    ],
    "compliance_status": ["COMPLIANT", "PARTIAL", "NON_COMPLIANT", "NOT_ASSESSED"],
    "draft_status": ["DRAFT", "IN_REVIEW", "APPROVED", "REJECTED", "FAILED"],
    "confidence": ["HIGH", "MEDIUM", "LOW"],
    "doc_category": [
        "past_proposal", "solution_document", "case_study", "product_datasheet",
        "security_compliance", "pricing_guideline",
    ],
}


@pytest.mark.parametrize("table", TABLES)
def test_table_defined(table):
    assert re.search(rf"CREATE TABLE {table}\b", ALL)


@pytest.mark.parametrize("name, values", ENUMS.items())
def test_enum_values(name, values):
    m = re.search(rf"CREATE TYPE {name} AS ENUM\s*\(([^)]*)\)", ALL)
    assert m, name
    assert re.findall(r"'([^']+)'", m.group(1)) == values


def test_pgvector_and_retrieval_indexes():
    assert "CREATE EXTENSION IF NOT EXISTS vector" in ALL
    assert re.search(r"USING hnsw \(embedding vector_cosine_ops\)", ALL)
    assert re.search(r"USING gin \(tsv\)", ALL)
    assert re.search(
        r"knowledge_documents\s*\(status, category, industry, technology\)", ALL
    )


def test_audit_log_grants_only_insert_and_select():
    grants = SQL["0004_roles_and_audit_grants.sql"]
    assert "GRANT SELECT, INSERT ON audit_log TO rfp_app" in grants
    assert "REVOKE ALL ON audit_log FROM rfp_app" in grants
    # audit_log must not appear in the broad grant list.
    broad = re.search(r"GRANT SELECT, INSERT, UPDATE, DELETE ON(.*?)TO rfp_app", grants, re.S)
    assert broad and "audit_log" not in broad.group(1)
    assert "BEFORE UPDATE OR DELETE ON audit_log" in grants
    assert "BEFORE TRUNCATE ON audit_log" in grants


def test_every_table_is_granted_to_app_role():
    grants = SQL["0004_roles_and_audit_grants.sql"]
    for table in TABLES:
        assert re.search(rf"\b{table}\b", grants), table
