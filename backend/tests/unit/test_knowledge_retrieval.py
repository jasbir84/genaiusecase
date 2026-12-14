"""Knowledge retrieval (tasks 8.1 to 8.3), Properties 11 and 12.
Embeddings come from FakeEmbeddingProvider: no Google Cloud call is made."""
from uuid import UUID, uuid4
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings, strategies as st
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.providers.base import ProviderError
from app.infrastructure.providers.fakes import FakeEmbeddingProvider
from app.infrastructure.repositories import InMemoryKnowledgeRepository, InMemoryUserRepository
from app.main import create_app
from app.services.access_control import Role, User, can_access_document
from app.services.knowledge import DocCategory, DocStatus, KnowledgeDocument, Passage
from app.services.retriever import (
    FALLBACK_NOTICE, RetrievalFilters, Retriever, ScoredPassage,
)
USERS = {r: User(uuid4(), f"{r.value.lower()}@example.com", r.value, r) for r in Role}
USER = USERS[Role.CONSULTANT]
def add_doc(repo, embedder, texts, name=None, category=DocCategory.CASE_STUDY, industry=None,
            technology=None, status=DocStatus.ACTIVE) -> KnowledgeDocument:
    doc = KnowledgeDocument(uuid4(), name or f"doc-{uuid4().hex[:8]}", category, industry, technology,
                            None, None, status, uuid4().hex)
    vectors = embedder.embed(texts, task="document")
    repo.add_document_with_passages(
        doc, [Passage(uuid4(), doc.id, t, f"Section {i} (Page {i + 1})", v)
              for i, (t, v) in enumerate(zip(texts, vectors))])
    return doc
class Down(FakeEmbeddingProvider):
    def embed(self, texts, task="document"):
        if task == "query":
            raise ProviderError("down")
        return super().embed(texts, task)
class StubRepo:
    """Returns fixed candidate lists, to check the rank fusion."""
    def __init__(self, vector, text):
        self.vector, self.text = vector, text
    def vector_candidates(self, embedding, filters, limit):
        return self.vector
    def text_candidates(self, query, filters, limit):
        return self.text
def pair(name):
    doc = KnowledgeDocument(uuid4(), name, DocCategory.CASE_STUDY, None, None, None, None,
                            DocStatus.ACTIVE, uuid4().hex)
    return Passage(uuid4(), doc.id, name, "Loc"), doc
@pytest.fixture()
def corpus():
    repo, emb = InMemoryKnowledgeRepository(), FakeEmbeddingProvider()
    docs = {
        "kube": add_doc(repo, emb, ["Kubernetes cluster operations and autoscaling guide"],
                        category=DocCategory.SOLUTION_DOCUMENT, industry="Banking",
                        technology="Kubernetes"),
        "iso": add_doc(repo, emb, ["ISO 27001 certification and audit evidence"],
                       category=DocCategory.SECURITY_COMPLIANCE, industry="Banking"),
        "price": add_doc(repo, emb, ["Pricing guideline for managed services discounts"],
                         category=DocCategory.PRICING_GUIDELINE, industry="Retail"),
    }
    return repo, emb, docs
def test_exact_term_passage_ranks_first_with_a_top_score_and_required_fields(corpus):
    repo, emb, docs = corpus
    out = Retriever(repo, emb).retrieve("ISO 27001 certification and audit evidence", USER)
    assert out[0].document_id == docs["iso"].id
    assert out[0].score == pytest.approx(1.0)
    top = out[0]
    assert (top.document_name, top.category, top.location) == (
        docs["iso"].name, DocCategory.SECURITY_COMPLIANCE, "Section 0 (Page 1)")
    assert top.text.startswith("ISO 27001")
def test_rrf_merge_of_two_lists_gives_the_expected_order_and_scores():
    a, b, c = pair("a"), pair("b"), pair("c")
    out = Retriever(StubRepo([a, b, c], [c, a]), FakeEmbeddingProvider()).retrieve("q", USER)
    assert [s.document_name for s in out] == ["a", "c", "b"]
    best = 2 / 61
    assert out[0].score == pytest.approx((1 / 61 + 1 / 62) / best)
    assert out[1].score == pytest.approx((1 / 63 + 1 / 61) / best)
    assert out[2].score == pytest.approx((1 / 62) / best)
def test_rank_one_in_both_lists_scores_exactly_one():
    a = pair("a")
    out = Retriever(StubRepo([a], [a]), FakeEmbeddingProvider()).retrieve("q", USER)
    assert out[0].score == 1.0
def test_threshold_drops_low_scores_and_may_give_an_empty_list(corpus):
    repo, emb, docs = corpus
    q = "ISO 27001 certification audit evidence"
    kept = Retriever(repo, emb, threshold=0.6).retrieve(q, USER)
    assert [s.document_id for s in kept] == [docs["iso"].id]
    assert Retriever(repo, emb, threshold=0.99).retrieve("zzzz nothing here", USER) == []
def test_blank_query_gives_no_results(corpus):
    repo, emb, _ = corpus
    assert Retriever(repo, emb).retrieve("   ", USER) == []
def test_embedding_failure_falls_back_to_full_text_only(corpus):
    repo, _, docs = corpus
    r = Retriever(repo, Down()).retrieve_with_notice("Kubernetes autoscaling", USER)
    assert r.fallback_used and r.notice == FALLBACK_NOTICE
    assert [s.document_id for s in r.passages] == [docs["kube"].id]
    ok = Retriever(repo, FakeEmbeddingProvider()).retrieve_with_notice("Kubernetes", USER)
    assert not ok.fallback_used and ok.notice is None
def test_filters_narrow_results_and_combine_with_and(corpus):
    repo, emb, docs = corpus
    r = Retriever(repo, emb)
    q = "guide certification pricing"
    assert {s.document_id for s in r.retrieve(q, USER, RetrievalFilters(industry="Banking"))} \
        == {docs["kube"].id, docs["iso"].id}
    assert {s.document_id for s in r.retrieve(
        q, USER, RetrievalFilters(industry="Banking", category=DocCategory.SECURITY_COMPLIANCE))} \
        == {docs["iso"].id}
    assert r.retrieve(q, USER, RetrievalFilters(technology="Kubernetes", industry="Retail")) == []
def test_expired_and_deprecated_documents_never_appear_and_active_restores_them(corpus):
    repo, emb, docs = corpus
    r = Retriever(repo, emb)
    q = "Kubernetes cluster operations and autoscaling guide"
    for status in (DocStatus.EXPIRED, DocStatus.DEPRECATED):
        repo.set_status(docs["kube"].id, status)
        assert docs["kube"].id not in {s.document_id for s in r.retrieve(q, USER)}
    repo.set_status(docs["kube"].id, DocStatus.ACTIVE)
    assert r.retrieve(q, USER)[0].document_id == docs["kube"].id
def test_result_count_is_clamped_to_ten():
    repo, emb = InMemoryKnowledgeRepository(), FakeEmbeddingProvider()
    add_doc(repo, emb, [f"cloud passage {i}" for i in range(30)])
    r = Retriever(repo, emb)
    assert len(r.retrieve("cloud", USER, k=50)) == 10
    assert len(r.retrieve("cloud", USER, k=3)) == 3
    assert len(r.retrieve("cloud", USER, k=0)) == 1
def test_access_check_is_called_per_user_and_can_deny(corpus):
    repo, emb, _ = corpus
    assert all(can_access_document(u) for u in USERS.values())
    assert Retriever(repo, emb, access=lambda u: False).retrieve("Kubernetes", USER) == []
# Property tests ------------------------------------------------------------------------------------
VOCAB = ["cloud", "security", "network", "data", "backup", "audit", "cluster", "pricing", "support"]
CATS, INDUSTRIES, TECHS = list(DocCategory), ["Banking", "Retail", None], ["Kubernetes", "Oracle", None]
doc_st = st.fixed_dictionaries({
    "category": st.sampled_from(CATS), "industry": st.sampled_from(INDUSTRIES),
    "technology": st.sampled_from(TECHS),
    "status": st.sampled_from([DocStatus.ACTIVE, DocStatus.EXPIRED, DocStatus.DEPRECATED]),
    "texts": st.lists(st.lists(st.sampled_from(VOCAB), min_size=1, max_size=6).map(" ".join),
                      min_size=1, max_size=4),
})
filters_st = st.builds(RetrievalFilters, st.none() | st.sampled_from(CATS),
                       st.sampled_from(INDUSTRIES), st.sampled_from(TECHS))
query_st = st.lists(st.sampled_from(VOCAB), min_size=1, max_size=4).map(" ".join)
def build(docs):
    repo, emb = InMemoryKnowledgeRepository(), FakeEmbeddingProvider(dimensions=16)
    made = [add_doc(repo, emb, d["texts"], category=d["category"], industry=d["industry"],
                    technology=d["technology"], status=d["status"]) for d in docs]
    return repo, emb, made
# Feature: rfp-analysis-proposal-platform, Property 11: Retrieval results are bounded, ordered, complete, and filtered
@settings(max_examples=100, deadline=None)
@given(st.lists(doc_st, max_size=6), query_st, filters_st, st.integers(1, 15))
def test_property_11_results_are_bounded_ordered_complete_and_filtered(docs, query, f, k):
    repo, emb, made = build(docs)
    out = Retriever(repo, emb).retrieve(query, USER, f, k)
    by_id = {d.id: d for d in made}
    assert len(out) <= min(k, 10)
    scores = [s.score for s in out]
    assert scores == sorted(scores, reverse=True)
    for s in out:
        assert isinstance(s, ScoredPassage) and isinstance(s.score, float)
        assert s.document_name and s.category and s.location
        d = by_id[s.document_id]
        assert (s.document_name, s.category) == (d.name, d.category)
        assert f.category in (None, d.category)
        assert f.industry in (None, d.industry)
        assert f.technology in (None, d.technology)
    expected = sum(len(x["texts"]) for x, d in zip(docs, made) if d.status is DocStatus.ACTIVE
                   and f.category in (None, d.category) and f.industry in (None, d.industry)
                   and f.technology in (None, d.technology))
    assert len(out) == min(k, 10, expected)  # vector search ranks every matching passage
# Feature: rfp-analysis-proposal-platform, Property 12: Retrieval respects document status and user access
@settings(max_examples=100, deadline=None)
@given(st.lists(doc_st, min_size=1, max_size=6), query_st, st.sampled_from(list(Role)))
def test_property_12_retrieval_respects_document_status_and_user_access(docs, query, role):
    repo, emb, made = build(docs)
    user = USERS[role]
    retriever = Retriever(repo, emb)
    by_id = {d.id: d for d in made}
    out = retriever.retrieve(query, user)
    for s in out:
        assert by_id[s.document_id].status is DocStatus.ACTIVE
        assert can_access_document(user)
    for d in made:
        repo.set_status(d.id, DocStatus.EXPIRED)
    assert retriever.retrieve(query, user) == []
    # a denying access rule returns nothing even for ACTIVE documents
    for d in made:
        repo.set_status(d.id, DocStatus.ACTIVE)
    assert Retriever(repo, emb, access=lambda u: False).retrieve(query, user) == []
# API -----------------------------------------------------------------------------------------------
class Env:
    def __init__(self, embedder=None):
        self.repo, self.emb = InMemoryKnowledgeRepository(), embedder or FakeEmbeddingProvider()
        app = create_app()
        app.state.user_repository = InMemoryUserRepository(list(USERS.values()))
        app.state.retriever = Retriever(self.repo, self.emb)
        app.state.token_verifier = FakeTokenVerifier({f"tok-{u.id}": u.email for u in USERS.values()})
        self.client = TestClient(app)
    def post(self, body, role=Role.CONSULTANT):
        return self.client.post("/retrieve", json=body,
                                headers={"Authorization": f"Bearer tok-{USERS[role].id}"})
def test_retrieve_endpoint_returns_passages_for_every_role():
    env = Env()
    doc = add_doc(env.repo, env.emb, ["Disaster recovery runbook"], industry="Banking")
    for role in Role:
        body = env.post({"query": "Disaster recovery runbook", "industry": "Banking"}, role).json()
        assert body["passages"][0]["document_id"] == str(doc.id)
        assert set(body["passages"][0]) == {"passage_id", "document_id", "document_name", "category",
                                            "location", "score", "text"}
        assert body["message"] is None and body["notice"] is None
def test_retrieve_endpoint_empty_result_and_validation():
    env = Env()
    r = env.post({"query": "anything"})
    assert r.status_code == 200
    assert r.json() == {"passages": [], "message": "No relevant knowledge found.", "notice": None}
    assert env.post({"query": "  "}).status_code == 422
    assert env.post({"query": "x", "k": 11}).status_code == 422
    assert env.post({"query": "x", "category": "nope"}).status_code == 422
    assert env.client.post("/retrieve", json={"query": "x"}).status_code in (401, 403)
def test_retrieve_endpoint_reports_the_fallback_notice():
    env = Env(Down())
    add_doc(env.repo, env.emb, ["Kubernetes autoscaling"])
    body = env.post({"query": "Kubernetes"}).json()
    assert body["notice"] == FALLBACK_NOTICE and len(body["passages"]) == 1
