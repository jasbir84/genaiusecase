"""Property 25 and the audit repository contract."""
from datetime import UTC, datetime, timedelta
from uuid import UUID

from hypothesis import given, strategies as st

from app.infrastructure.repositories import InMemoryAuditRepository
from app.services.audit import AuditEntry, AuditFilter, AuditService

USERS = [UUID(int=i) for i in range(1, 4)]
PROJECTS = [UUID(int=100 + i) for i in range(3)]
ACTIONS = ["UPLOAD", "EDIT", "APPROVE", "ACCESS_DENIED"]
T0 = datetime(2025, 1, 1, tzinfo=UTC)

entries_st = st.lists(
    st.builds(
        lambda i, actor, action, project, minutes: AuditEntry(
            i, T0 + timedelta(minutes=minutes), actor, action, None, None,
            {} if project is None else {"project_id": str(project)},
        ),
        st.just(0),
        st.one_of(st.none(), st.sampled_from(USERS)),
        st.sampled_from(ACTIONS),
        st.one_of(st.none(), st.sampled_from(PROJECTS)),
        st.integers(0, 50),
    ),
    max_size=30,
)
filter_st = st.builds(
    AuditFilter,
    user_id=st.one_of(st.none(), st.sampled_from(USERS)),
    action=st.one_of(st.none(), st.sampled_from(ACTIONS)),
    project_id=st.one_of(st.none(), st.sampled_from(PROJECTS)),
    start=st.one_of(st.none(), st.integers(0, 50).map(lambda m: T0 + timedelta(minutes=m))),
    end=st.one_of(st.none(), st.integers(0, 50).map(lambda m: T0 + timedelta(minutes=m))),
)


def load(entries: list[AuditEntry]) -> AuditService:
    repo = InMemoryAuditRepository()
    for e in entries:
        stored = repo.insert(e.actor_id, e.action, e.target_type, e.target_id, e.details)
        # Replace the generated timestamp so the date range can be exercised.
        repo.entries[-1] = AuditEntry(stored.id, e.ts, *(getattr(stored, f) for f in
            ("actor_id", "action", "target_type", "target_id", "details")))
    return AuditService(repo)


def expected(entries: list[AuditEntry], f: AuditFilter) -> set[int]:
    # Written out filter by filter, separately from services.audit.matches.
    out = set()
    for pos, e in enumerate(entries, start=1):
        if f.user_id is not None and e.actor_id != f.user_id:
            continue
        if f.action is not None and e.action != f.action:
            continue
        if f.project_id is not None and e.details.get("project_id") != str(f.project_id):
            continue
        if f.start is not None and e.ts < f.start:
            continue
        if f.end is not None and e.ts > f.end:
            continue
        out.add(pos)
    return out


# Feature: rfp-analysis-proposal-platform, Property 25: Audit filtering is exact
@given(entries=entries_st, f=filter_st)
def test_property_25_audit_filtering_is_exact(entries, f):
    service = load(entries)
    result = service.query(f, limit=1000)
    assert {e.id for e in result} == expected(entries, f)
    assert len(result) == len({e.id for e in result})  # no duplicates
    assert [e.ts for e in result] == sorted(e.ts for e in result)


def test_record_stores_project_target_and_details():
    repo = InMemoryAuditRepository()
    entry = AuditService(repo).record(USERS[0], "EDIT", ("requirement", "r1"), {"k": 1}, PROJECTS[0])
    assert (entry.target_type, entry.target_id) == ("requirement", "r1")
    assert entry.details == {"k": 1, "project_id": str(PROJECTS[0])}
