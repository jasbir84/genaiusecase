"""Review workflow, citations and assignment (tasks 11.1 to 11.6), Properties 16 to 19.
All collaborators are in-memory or fakes: no Google Cloud call is made."""
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from hypothesis import given, strategies as st

from app.infrastructure.repositories import InMemoryDraftRepository
from app.services.access_control import Role
from app.services.audit import AuditFilter
from app.services.drafts import DraftStatus, VersionConflict
from app.services.knowledge import DocStatus
from app.services.requirements import Requirement, RequirementService, RequirementType
from app.services.response_generator import DraftError, DraftNotFound
from app.services.review import (
    ALLOWED, InvalidTransition, PermissionDenied, ReviewService, is_stale, status_after_edit,
)
from tests.unit.test_knowledge_retrieval import add_doc
from tests.unit.test_response_generation import (
    USER, USERS, ApiEnv, Env, REQ_TEXT,
)

CONSULTANT, REVIEWER, ADMIN = USERS[Role.CONSULTANT], USERS[Role.REVIEWER], USERS[Role.ADMIN]


class ReviewEnv(Env):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.drafts.knowledge = self.kb
        self.review = ReviewService(self.drafts, self.requirements, self.kb, self.audit)

    def draft(self):
        return self.gen.generate(USER, self.req().id)


# --- 11.1 versions, status machine, comments --------------------------------------------------
def test_edit_appends_a_version_with_author_and_time_and_approved_returns_to_draft():
    env = ReviewEnv()
    d = env.draft()
    d = env.review.submit(CONSULTANT, d.id)
    d = env.review.approve(REVIEWER, d.id)
    assert d.status is DraftStatus.APPROVED
    edited = env.review.edit(CONSULTANT, d.id, "New text")
    assert edited.status is DraftStatus.DRAFT and edited.text == "New text"
    v = env.drafts.list_versions(d.id)[-1]
    assert v.author_id == CONSULTANT.id and v.created_at and v.text == "New text"
    assert len(env.drafts.list_versions(d.id)) == 2


def test_approval_is_audited_and_needs_a_reviewer():
    env = ReviewEnv()
    d = env.review.submit(CONSULTANT, env.draft().id)
    with pytest.raises(PermissionDenied):
        env.review.approve(CONSULTANT, d.id)
    with pytest.raises(PermissionDenied):
        env.review.reject(CONSULTANT, d.id)
    env.review.approve(ADMIN, d.id)
    entry = env.audit.query(AuditFilter(action="DRAFT_APPROVED"))[0]
    assert entry.actor_id == ADMIN.id and entry.details["requirement_id"]


def test_approve_requires_in_review_and_failed_draft_cannot_change():
    env = ReviewEnv()
    d = env.draft()
    with pytest.raises(InvalidTransition):
        env.review.approve(REVIEWER, d.id)
    failed = replace(d, status=DraftStatus.FAILED, current_version_id=None, text="")
    env.drafts.save(failed, None)
    with pytest.raises(DraftError):
        env.review.edit(CONSULTANT, d.id, "x")
    with pytest.raises(InvalidTransition):
        env.review.submit(CONSULTANT, d.id)


def test_stale_expected_version_is_a_conflict_and_changes_nothing():
    env = ReviewEnv()
    d = env.draft()
    env.review.edit(CONSULTANT, d.id, "first")
    with pytest.raises(VersionConflict) as exc:
        env.review.edit(CONSULTANT, d.id, "second", expected_version_id=d.current_version_id)
    assert exc.value.latest_version_id == env.drafts.get(d.id).current_version_id
    assert env.drafts.get(d.id).text == "first" and len(env.drafts.list_versions(d.id)) == 2


def test_comment_saves_author_and_time_and_rejects_blank():
    env = ReviewEnv()
    d = env.draft()
    c = env.review.comment(REVIEWER, d.id, " Please cite the SLA ")
    assert (c.author_id, c.text) == (REVIEWER.id, "Please cite the SLA") and c.created_at
    assert env.review.get(d.id).comments == [c]
    with pytest.raises(DraftError):
        env.review.comment(REVIEWER, d.id, "  ")
    with pytest.raises(DraftNotFound):
        env.review.comment(REVIEWER, uuid4(), "x")


def test_restore_rejects_a_version_of_another_draft():
    env = ReviewEnv()
    a, b = env.draft(), env.gen.generate(USER, env.req("Another requirement text").id)
    with pytest.raises(DraftError):
        env.review.restore(CONSULTANT, a.id, env.drafts.list_versions(b.id)[0].id)


# --- 11.2 Property 16 -------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 16: Draft history is append-only and restorable
@given(st.lists(st.one_of(
    st.tuples(st.just("edit"), st.text(min_size=1, alphabet="abc xyz").filter(str.strip)),
    st.tuples(st.just("restore"), st.integers(0, 50)),
    st.tuples(st.just("refine"), st.just("make it shorter"))), max_size=12))
def test_history_is_append_only_and_restore_matches(ops):
    env = ReviewEnv()
    d = env.draft()
    seen = list(env.drafts.list_versions(d.id))
    for op, arg in ops:
        if op == "edit":
            env.review.edit(CONSULTANT, d.id, arg)
        elif op == "refine":
            env.gen.refine(USER, d.id, arg)
        else:
            target = seen[arg % len(seen)]
            env.review.restore(CONSULTANT, d.id, target.id)
            assert env.drafts.get(d.id).text == target.text
        now = env.drafts.list_versions(d.id)
        assert now[:len(seen)] == seen and len(now) == len(seen) + 1  # earlier ones unchanged
        assert all(v.created_at is not None for v in now)
        assert now[-1].author_id is not None
        assert env.drafts.get(d.id).current_version_id == now[-1].id
        seen = list(now)


# --- 11.3 Property 17 -------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 17: Draft status transitions follow the allowed table
@given(st.lists(st.tuples(st.sampled_from(["edit", "submit", "approve", "reject", "restore"]),
                          st.sampled_from(list(Role))), max_size=25))
def test_status_transitions_follow_the_table(ops):
    env = ReviewEnv()
    d = env.draft()
    for op, role in ops:
        user = USERS[role]
        before = env.drafts.get(d.id).status
        try:
            if op == "edit":
                env.review.edit(user, d.id, "text " + str(uuid4()))
            elif op == "restore":
                env.review.restore(user, d.id, env.drafts.list_versions(d.id)[0].id)
            else:
                getattr(env.review, op)(user, d.id)
        except (InvalidTransition, PermissionDenied):
            assert env.drafts.get(d.id).status is before  # a refused call changes nothing
            continue
        after = env.drafts.get(d.id).status
        if op in ("edit", "restore"):
            assert after is status_after_edit(before)
            if before is DraftStatus.APPROVED:
                assert after is DraftStatus.DRAFT
        if after is not before:
            assert after in ALLOWED[before]
        if op == "approve":
            assert role in (Role.REVIEWER, Role.ADMIN) and after is DraftStatus.APPROVED
        if after is DraftStatus.APPROVED and before is not DraftStatus.APPROVED:
            assert op == "approve" and role in (Role.REVIEWER, Role.ADMIN)


# --- 11.4 citations ---------------------------------------------------------------------------
def test_citation_detail_returns_passage_document_and_effective_date():
    env = ReviewEnv()
    d = env.draft()
    c = env.drafts.list_citations(d.id)[0]
    view = env.review.citation_detail(CONSULTANT, c.id)
    assert view.passage.text == REQ_TEXT and view.document.id == env.docs[0].id
    assert not view.stale and view.effective_date == env.docs[0].effective_date
    assert env.review.get(d.id).stale_citation is False


def test_deleting_or_expiring_the_document_raises_the_warning_and_keeps_the_citation():
    env = ReviewEnv()
    d = env.draft()
    env.kb.set_status(env.docs[0].id, DocStatus.EXPIRED)
    assert env.review.get(d.id).stale_citation
    env.kb.set_status(env.docs[0].id, DocStatus.ACTIVE)
    assert not env.review.get(d.id).stale_citation
    env.kb.delete(env.docs[0].id)
    view = env.review.get(d.id)
    assert view.stale_citation and len(view.citations) == 1
    detail = env.review.citation_detail(CONSULTANT, view.citations[0].id)
    assert detail.passage is None and detail.document is None and detail.stale


def test_removing_a_citation_flags_needs_review_and_is_audited():
    env = ReviewEnv()
    d = env.draft()
    c = env.drafts.list_citations(d.id)[0]
    new = env.review.remove_citation(CONSULTANT, d.id, c.id)
    assert new.needs_review and new.citation_ids == ()
    assert env.drafts.list_citations(d.id) == [] and env.drafts.get(d.id).needs_review
    assert env.audit.query(AuditFilter(action="CITATION_REMOVED"))


def test_citation_detail_hides_the_passage_when_the_access_rule_denies():
    env = ReviewEnv()
    d = env.draft()
    env.review.access = lambda u: False
    view = env.review.citation_detail(CONSULTANT, env.drafts.list_citations(d.id)[0].id)
    assert view.passage is None and view.document is not None


# --- 11.5 Property 18 -------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 18: Stale citation warning matches document state
@given(st.lists(st.tuples(st.sampled_from([DocStatus.ACTIVE, DocStatus.EXPIRED, DocStatus.DEPRECATED]),
                          st.booleans(), st.booleans()), min_size=0, max_size=6))
def test_stale_warning_iff_a_cited_document_is_deleted_or_not_active(docs):
    env = ReviewEnv(knowledge=())
    made = [(add_doc(env.kb, env.emb, [f"passage {i}"]), status, deleted, cited)
            for i, (status, deleted, cited) in enumerate(docs)]
    req = env.req()
    cited_ids = tuple(env.kb.passages_for(d.id)[0].id for d, _, _, cited in made if cited)
    draft = env.gen.generate(USER, req.id)  # placeholder draft, then set citations explicitly
    env.drafts.drafts.pop(draft.id)
    env.drafts.citations.pop(draft.id, None)
    d = replace(draft, citation_ids=cited_ids)
    env.drafts.save(d, None)
    expected = False
    for doc, status, deleted, cited in made:  # the corpus changes after the draft was saved
        if deleted:
            env.kb.delete(doc.id)
        else:
            env.kb.set_status(doc.id, status)
        if cited and (deleted or status is not DocStatus.ACTIVE):
            expected = True
    assert env.review.get(d.id).stale_citation is expected


def test_is_stale_pure_function():
    assert not is_stale([]) and not is_stale([DocStatus.ACTIVE])
    assert is_stale([DocStatus.ACTIVE, None]) and is_stale([DocStatus.DEPRECATED])


# --- 11.1 / 11.6 assignment -------------------------------------------------------------------
class NoSections:
    def sections_for_project(self, project_id):
        return []


def make_service(env):
    return RequirementService(env.requirements, NoSections(), env.audit)


def test_assign_sets_and_clears_the_assignee_and_is_audited():
    env = ReviewEnv()
    svc, req = make_service(env), env.req()
    assert svc.assign(CONSULTANT.id, env.project, req.id, REVIEWER.id).assignee_id == REVIEWER.id
    assert env.requirements.get(req.id).assignee_id == REVIEWER.id
    assert not env.requirements.get(req.id).user_edited
    svc.assign(CONSULTANT.id, env.project, req.id, None)
    assert env.requirements.get(req.id).assignee_id is None
    assert len(env.audit.query(AuditFilter(action="REQUIREMENT_ASSIGNED"))) == 2


# Feature: rfp-analysis-proposal-platform, Property 19: Assignee filter returns exactly the matching Requirements
@given(st.lists(st.integers(0, 3), max_size=15), st.integers(0, 3))
def test_assignee_filter_returns_exactly_the_matching_requirements(assignments, pick):
    env = ReviewEnv()
    pool = [uuid4() for _ in range(4)]
    reqs = [Requirement(uuid4(), env.project, None, f"r{i}", RequirementType.FUNCTIONAL, True,
                        assignee_id=pool[a] if a < 3 else None) for i, a in enumerate(assignments)]
    env.requirements.save_changes(reqs, [], [])
    svc = make_service(env)
    got = {d.requirement.id for d in svc.list_for_project(env.project, pool[pick])}
    assert got == {r.id for r in reqs if r.assignee_id == pool[pick]}
    assert len(svc.list_for_project(env.project)) == len(reqs)


# --- API --------------------------------------------------------------------------------------
class ReviewApi(ApiEnv):
    def __init__(self):
        super().__init__()
        self.drafts.knowledge = self.kb
        self.review = ReviewService(self.drafts, self.requirements, self.kb, self.audit)
        s = self.client.app.state
        s.review_service, s.knowledge_repository = self.review, self.kb

    def call(self, method, path, body=None, role=Role.CONSULTANT):
        return self.client.request(method, path, json=body,
                                   headers={"Authorization": f"Bearer tok-{USERS[role].id}"})


def test_api_review_flow_conflict_comments_and_citation():
    env = ReviewApi()
    req = env.req()
    d = env.post(f"/requirements/{req.id}/draft").json()
    base = f"/drafts/{d['id']}"
    got = env.call("GET", base).json()
    assert got["stale_citation"] is False and len(got["citations"]) == 1
    cid = got["citations"][0]["id"]
    c = env.call("GET", f"/citations/{cid}").json()
    assert c["passage_text"] == REQ_TEXT and c["source_document"]["name"] and not c["stale_citation"]
    vid = got["current_version_id"]
    ok = env.call("PATCH", base, {"text": "Edited", "expected_version_id": vid})
    assert ok.status_code == 200 and ok.json()["text"] == "Edited"
    stale = env.call("PATCH", base, {"text": "Other", "expected_version_id": vid})
    assert stale.status_code == 409
    assert stale.json()["detail"]["latest_version_id"] == ok.json()["current_version_id"]
    assert len(env.call("GET", base + "/versions").json()) == 2
    latest = ok.json()["current_version_id"]
    restored = env.call("POST", base + "/restore", {"version_id": vid, "expected_version_id": latest})
    assert restored.json()["text"] == got["text"]
    assert env.call("POST", base + "/approve", {}, Role.REVIEWER).status_code == 409  # still DRAFT
    assert env.call("POST", base + "/submit", {}).json()["status"] == "IN_REVIEW"
    assert env.call("POST", base + "/approve", {}, Role.CONSULTANT).status_code == 403
    assert env.audit.query(AuditFilter(action="ACCESS_DENIED"))
    assert env.call("POST", base + "/approve", {}, Role.REVIEWER).json()["status"] == "APPROVED"
    com = env.call("POST", base + "/comments", {"text": "Looks good"}, Role.REVIEWER)
    assert com.status_code == 201 and com.json()["author_name"] == "REVIEWER"
    assert env.call("POST", base + "/comments", {"text": " "}, Role.REVIEWER).status_code == 422
    rm = env.call("DELETE", f"{base}/citations/{cid}")
    assert rm.status_code == 200 and rm.json()["needs_review"] and rm.json()["citations"] == []
    assert env.call("GET", f"/citations/{cid}").status_code == 404
    assert env.call("GET", f"/drafts/{uuid4()}").status_code == 404


def test_api_assignment_and_filter():
    env = ReviewApi()
    a, b = env.req(), env.req("Another requirement")
    p = f"/projects/{env.project}/requirements"
    assert env.call("PUT", f"{p}/{a.id}/assignee", {"assignee_id": str(REVIEWER.id)}).status_code == 200
    assert env.call("PUT", f"{p}/{b.id}/assignee", {"assignee_id": str(uuid4())}).status_code == 422
    rows = env.call("GET", f"{p}?assignee_id={REVIEWER.id}").json()
    assert [r["id"] for r in rows] == [str(a.id)] and rows[0]["assignee_id"] == str(REVIEWER.id)
    assert len(env.call("GET", p).json()) == 2
