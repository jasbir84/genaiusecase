"""Quality feedback and reporting (tasks 13.1 to 13.4), Properties 27 and 28.
Fakes only: no Google Cloud call is made."""
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from hypothesis import given, strategies as st

from app.infrastructure.providers.base import ProviderError
from app.infrastructure.providers.fakes import FakeEmbeddingProvider
from app.infrastructure.repositories import InMemoryDraftRepository
from app.services.access_control import Role
from app.services.audit import AuditFilter
from app.services.drafts import Confidence, DraftResponse, DraftStatus, DraftVersion
from app.services.quality import (
    EvalItem, PermissionDenied, QualityError, QualityService, build_report, cosine,
    normalized_edit_distance,
)
from tests.unit.test_response_generation import USER, USERS, ApiEnv, Env, REQ_TEXT
from tests.unit.test_review import ReviewApi, ReviewEnv

ADMIN, CONSULTANT, REVIEWER = USERS[Role.ADMIN], USERS[Role.CONSULTANT], USERS[Role.REVIEWER]


# Feature: rfp-analysis-proposal-platform, Property 27: Edit distance is a bounded metric
@given(st.text(max_size=60), st.text(max_size=60))
def test_property_27_edit_distance_is_bounded_symmetric_and_zero_only_when_equal(a, b):
    d = normalized_edit_distance(a, b)
    assert 0.0 <= d <= 1.0
    assert d == normalized_edit_distance(b, a)
    assert (d == 0.0) == (a == b)


@given(st.lists(st.sampled_from(["a", "b", " ", "\n", "cc"]), max_size=12),
       st.lists(st.sampled_from(["a", "b", " ", "\n", "cc"]), max_size=12))
def test_property_27_whitespace_only_changes_count(a, b):
    x, y = "".join(a), "".join(b)
    assert (normalized_edit_distance(x, y) == 0.0) == (x == y)


def test_edit_distance_examples_and_block_fallback(monkeypatch):
    assert normalized_edit_distance("one two", "one two") == 0.0
    assert normalized_edit_distance("a", "b") == 1.0
    assert 0 < normalized_edit_distance("one two three", "one two four") < 1
    monkeypatch.setattr("app.services.quality._MAX_CELLS", 4)
    long_a, long_b = "w " * 30, "w " * 29 + "x "
    d = normalized_edit_distance(long_a, long_b)
    assert 0 < d <= 1 and d == normalized_edit_distance(long_b, long_a)


# --- 13.1 rating and edit distance ------------------------------------------------------------
def test_edit_and_restore_record_the_distance_to_the_previous_text():
    env = ReviewEnv()
    d = env.draft()
    first = env.drafts.list_versions(d.id)[0]
    assert first.edit_distance is None  # generated, not edited
    env.review.edit(CONSULTANT, d.id, "Completely different words here")
    env.review.edit(CONSULTANT, d.id, "Completely different words here")  # same text
    v = env.drafts.list_versions(d.id)
    assert v[1].edit_distance == normalized_edit_distance(d.text, v[1].text) > 0
    assert v[2].edit_distance == 0.0
    env.review.restore(CONSULTANT, d.id, first.id)
    assert env.drafts.list_versions(d.id)[3].edit_distance > 0


class QualityEnv(ReviewEnv):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.embedder = FakeEmbeddingProvider()
        self.quality = QualityService(self.drafts, self.requirements, self.gen, self.embedder,
                                      self.audit)


def test_rating_is_saved_replaced_audited_and_validated():
    env = QualityEnv()
    d = env.draft()
    assert env.quality.rate(CONSULTANT, d.id, "helpful") == "helpful"
    assert env.drafts.get(d.id).rating == "helpful"
    env.quality.rate(REVIEWER, d.id, "not_helpful")
    assert env.drafts.get(d.id).rating == "not_helpful"
    assert env.audit.query(AuditFilter(action="DRAFT_RATED"))
    with pytest.raises(QualityError):
        env.quality.rate(CONSULTANT, d.id, "great")
    assert env.drafts.get(d.id).text == d.text  # the rating does not touch the text


# --- 13.3 / 13.4 report -----------------------------------------------------------------------
def _add(repo, status, confidence, rating, distances):
    draft_id, vid = uuid4(), uuid4()
    versions = [DraftVersion(uuid4(), draft_id, "t", None, datetime.now(UTC), None, x)
                for x in distances] or [DraftVersion(vid, draft_id, "t", None, datetime.now(UTC))]
    repo.save(DraftResponse(draft_id, uuid4(), status, versions[-1].id, confidence, rating=rating,
                            text="t"), None)
    repo.versions[draft_id] = versions


_dist = st.lists(st.one_of(st.none(), st.just(0.0), st.floats(0.01, 1.0)), max_size=3)
_rec = st.tuples(st.sampled_from(list(DraftStatus)), st.sampled_from([None, *Confidence]),
                 st.sampled_from([None, "helpful", "not_helpful"]), _dist)


# Feature: rfp-analysis-proposal-platform, Property 28: Quality report equals aggregates over raw data
@given(st.lists(_rec, max_size=25))
def test_property_28_report_equals_aggregates_over_raw_records(recs):
    repo = InMemoryDraftRepository()
    for r in recs:
        _add(repo, *r)
    report = build_report(repo.quality_records())
    ratings = [r[2] for r in recs if r[2] is not None]
    approved = [r for r in recs if r[0] is DraftStatus.APPROVED]
    unedited = [r for r in approved if not any((x or 0) > 0 for x in r[3])]
    confs = [r[1] for r in recs if r[1] is not None]
    assert report.helpful_rate == (ratings.count("helpful") / len(ratings) if ratings else None)
    assert report.unedited_approval_rate == (len(unedited) / len(approved) if approved else None)
    assert report.confidence_distribution == {c.value: confs.count(c) for c in Confidence}
    assert report.draft_count == len(recs)
    if confs:
        assert sum(v for v in report.confidence_rates.values()) == pytest.approx(1.0)


def test_report_needs_the_admin_role_and_handles_no_data():
    env = QualityEnv()
    with pytest.raises(PermissionDenied):
        env.quality.report(CONSULTANT)
    r = env.quality.report(ADMIN)
    assert r.helpful_rate is None and r.unedited_approval_rate is None and r.draft_count == 0
    d = env.draft()
    env.quality.rate(CONSULTANT, d.id, "helpful")
    env.review.submit(CONSULTANT, d.id)
    env.review.approve(REVIEWER, d.id)
    r = env.quality.report(ADMIN)
    assert (r.helpful_rate, r.unedited_approval_rate) == (1.0, 1.0)
    env.review.edit(CONSULTANT, d.id, "Changed")
    env.review.submit(CONSULTANT, d.id)
    env.review.approve(REVIEWER, d.id)
    assert env.quality.report(ADMIN).unedited_approval_rate == 0.0


# --- 13.3 audit of generation -----------------------------------------------------------------
def test_generation_audit_entry_has_requirement_passages_and_model():
    env = Env()
    req = env.req()
    d = env.gen.generate(USER, req.id)
    e = env.audit.query(AuditFilter(action="DRAFT_GENERATED"))[0]
    assert e.details["requirement_id"] == str(req.id)
    assert e.details["passage_ids"] == [str(p) for p in d.citation_ids]
    assert e.details["model_id"] == "fake-model" and e.details["project_id"] == str(req.project_id)


# --- 13.3 evaluation run ----------------------------------------------------------------------
def _passage_id(env):
    return next(iter(env.kb.passages.values()))[0].id


def test_evaluation_reports_hit_rate_and_similarity_without_saving_drafts():
    env = QualityEnv()
    pid = _passage_id(env)
    ref = "We hold ISO 27001 certification"
    report = env.quality.evaluate(ADMIN, [
        EvalItem(REQ_TEXT, ref, pid), EvalItem(REQ_TEXT, ref, uuid4())])
    assert report.retrieval_hit_rate == 0.5 and report.item_count == 2
    assert report.items[0].hit and not report.items[1].hit
    assert report.answer_similarity is not None and 0 <= report.answer_similarity <= 1
    assert env.drafts.drafts == {}
    e = env.audit.query(AuditFilter(action="EVALUATION_RUN"))[0]
    assert e.details["items"][0]["model_id"] == "fake-model"
    assert e.details["items"][0]["passage_ids"] == [str(pid)]


def test_evaluation_identical_answer_has_similarity_one_and_failures_are_counted():
    env = QualityEnv(responder=lambda p: '{"answer": "same text", "claims": [], '
                                         '"suggested_compliance": "COMPLIANT"}')
    r = env.quality.evaluate(ADMIN, [EvalItem(REQ_TEXT, "same text", _passage_id(env))])
    assert r.answer_similarity == pytest.approx(1.0)

    def boom(prompt):
        raise ProviderError("down")
    bad = QualityEnv(responder=boom)
    r = bad.quality.evaluate(ADMIN, [EvalItem(REQ_TEXT, "x", _passage_id(bad))])
    assert r.retrieval_hit_rate == 1.0 and r.answered_count == 0 and r.answer_similarity is None


def test_evaluation_validation_and_permission():
    env = QualityEnv()
    with pytest.raises(PermissionDenied):
        env.quality.evaluate(CONSULTANT, [EvalItem("a", "b", uuid4())])
    with pytest.raises(QualityError):
        env.quality.evaluate(ADMIN, [])
    with pytest.raises(QualityError):
        env.quality.evaluate(ADMIN, [EvalItem("a", "b", uuid4())] * 26)


def test_cosine_is_clamped():
    assert cosine([1, 0], [-1, 0]) == 0.0 and cosine([0, 0], [1, 0]) == 0.0
    assert cosine([1, 1], [1, 1]) == pytest.approx(1.0)


# --- API --------------------------------------------------------------------------------------
class QualityApi(ReviewApi):
    def __init__(self):
        super().__init__()
        self.client.app.state.quality_service = QualityService(
            self.drafts, self.requirements, self.gen, FakeEmbeddingProvider(), self.audit)


def test_api_rating_report_and_evaluation():
    env = QualityApi()
    d = env.post(f"/requirements/{env.req().id}/draft").json()
    r = env.call("POST", f"/drafts/{d['id']}/rating", {"rating": "helpful"})
    assert r.status_code == 200 and r.json()["rating"] == "helpful"
    assert env.call("POST", f"/drafts/{d['id']}/rating", {"rating": "meh"}).status_code == 422
    assert env.call("POST", f"/drafts/{uuid4()}/rating", {"rating": "helpful"}).status_code == 404
    assert env.call("GET", "/quality").status_code == 403
    assert env.audit.query(AuditFilter(action="ACCESS_DENIED"))
    rep = env.call("GET", "/quality", role=Role.ADMIN).json()
    assert rep["helpful_rate"] == 1.0 and rep["confidence_distribution"]["LOW"] >= 0
    body = {"items": [{"requirement_text": REQ_TEXT, "reference_answer": "ISO 27001",
                       "source_passage_id": str(uuid4())}]}
    assert env.call("POST", "/quality/evaluations", body).status_code == 403
    ok = env.call("POST", "/quality/evaluations", body, Role.ADMIN)
    assert ok.status_code == 200 and ok.json()["retrieval_hit_rate"] == 0.0
    assert env.call("POST", "/quality/evaluations", {"items": []}, Role.ADMIN).status_code == 422
