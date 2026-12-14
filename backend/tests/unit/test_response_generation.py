"""Response generation (tasks 10.1 to 10.6), Properties 13, 14 and 15.
The LLM is a scripted fake and embeddings are FakeEmbeddingProvider: no Google Cloud call is made."""
import json
import re
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, strategies as st

from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.providers.base import LLMResponse, ProviderError, ProviderRateLimitError
from app.infrastructure.providers.fakes import FakeEmbeddingProvider, FakeLLMProvider
from app.infrastructure.repositories import (
    InMemoryAuditRepository, InMemoryDraftRepository, InMemoryKnowledgeRepository,
    InMemoryProjectRepository, InMemoryRequirementRepository, InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditFilter, AuditService
from app.services.drafts import (
    ComplianceStatus, Confidence, DraftResponse, DraftStatus,
)
from app.services.generate_job import GenerateJobHandler
from app.services.jobs import InMemoryJobRepository, JobService, JobStatus
from app.services.requirements import Requirement, RequirementType
from app.services.response_generator import (
    ALL_CLAIMS_REMOVED_TEXT, GENERATE_JOB, NO_KNOWLEDGE_TEXT, Claim, DraftError, DraftExists,
    GenerationFailed, GenOptions, Length, ParsedOutput, ResponseGenerator, Tone, parse_output,
    score_confidence, validate_claims,
)
from app.services.retriever import Retriever
from tests.unit.test_knowledge_retrieval import add_doc

USERS = {r: User(uuid4(), f"{r.value.lower()}@example.com", r.value, r) for r in Role}
USER = USERS[Role.CONSULTANT]
REQ_TEXT = "The vendor shall provide ISO 27001 certified hosting"
FACT = "We hold ISO 27001 certification"


def make_req(project_id, text=REQ_TEXT, mandatory=True) -> Requirement:
    return Requirement(uuid4(), project_id, None, text, RequirementType.COMPLIANCE, mandatory)


def reply(answer, claims=(), compliance="COMPLIANT") -> str:
    return json.dumps({"answer": answer, "claims": [{"text": t, "passage_ids": ids}
                                                    for t, ids in claims],
                       "suggested_compliance": compliance})


def echo_first_passage(prompt: str) -> str:
    """Answers with one claim that cites every passage shown in the prompt."""
    ids = re.findall(r"passage_id=([0-9a-f-]{36})", prompt)
    return reply(f"{FACT}. We also staff a 24/7 desk.",
                 [(FACT, ids[:1]), ("We also staff a 24/7 desk", ["not-an-id"])])


class Env:
    def __init__(self, responder=echo_first_passage, knowledge=(REQ_TEXT,), llm=None):
        self.kb, self.emb = InMemoryKnowledgeRepository(), FakeEmbeddingProvider()
        self.docs = [add_doc(self.kb, self.emb, [t]) for t in knowledge]
        self.llm = llm or FakeLLMProvider(responder, model_id="fake-model")
        self.requirements, self.drafts = InMemoryRequirementRepository(), InMemoryDraftRepository()
        self.audit = AuditService(InMemoryAuditRepository())
        self.project = uuid4()
        self.jobs = JobService(InMemoryJobRepository(), FakeJobQueue(), {})
        self.gen = ResponseGenerator(self.llm, Retriever(self.kb, self.emb), self.requirements,
                                     self.drafts, self.audit, 0.75, 0.5, self.jobs)
        self.users = InMemoryUserRepository(list(USERS.values()))
        self.handler = GenerateJobHandler(self.gen, self.requirements, self.drafts, self.users)
        self.jobs.handlers[GENERATE_JOB] = self.handler

    def req(self, text=REQ_TEXT) -> Requirement:
        r = make_req(self.project, text)
        self.requirements.save_changes([r], [], [])
        return r

    def run_all(self) -> None:
        self.jobs.queue.drain(self.jobs.run)


# --- 10.1 generator core ---------------------------------------------------------------------
def test_generate_validates_citations_and_moves_unsupported_claims():
    env = Env()
    req = env.req()
    d = env.gen.generate(USER, req.id)
    assert d.status is DraftStatus.DRAFT
    assert d.citation_ids and len(d.citation_ids) == 1
    assert d.unsupported_claims == ("We also staff a 24/7 desk",)
    assert "24/7" not in d.text and FACT in d.text
    assert d.suggested_compliance is ComplianceStatus.COMPLIANT
    stored = env.drafts.get(d.id)
    assert stored == d and env.drafts.list_versions(d.id)[0].model_id == "fake-model"
    entry = env.audit.query(AuditFilter(action="DRAFT_GENERATED"))[0]
    assert entry.details["passage_ids"] == [str(p) for p in d.citation_ids]
    assert entry.details["model_id"] == "fake-model"
    assert entry.details["requirement_id"] == str(req.id)


def test_no_passages_skips_the_llm_and_returns_the_fixed_draft():
    env = Env(knowledge=())
    d = env.gen.generate(USER, env.req().id)
    assert env.llm.calls == []
    assert (d.text, d.confidence, d.suggested_compliance) == (
        NO_KNOWLEDGE_TEXT, Confidence.LOW, ComplianceStatus.NOT_ASSESSED)
    assert d.citation_ids == () and d.status is DraftStatus.DRAFT


def test_access_rule_reaches_retrieval_so_a_denied_user_gets_the_no_knowledge_draft():
    env = Env()
    env.gen.retriever = Retriever(env.kb, env.emb, access=lambda u: False)
    d = env.gen.generate(USER, env.req().id)
    assert d.text == NO_KNOWLEDGE_TEXT and env.llm.calls == []


def test_tone_and_length_reach_the_prompt_and_token_limit():
    env = Env()
    env.gen.generate(USER, env.req().id, GenOptions(Tone.PERSUASIVE, Length.SHORT))
    call = env.llm.calls[0]
    assert "persuasive tone" in call["prompt"] and "about 60 words" in call["prompt"]
    assert "ISO 27001" in call["prompt"] and call["response_schema"]["required"]


def test_invalid_output_gets_one_repair_retry():
    outputs = iter(["not json", echo_first_passage("passage_id=" + str(uuid4()))])
    env = Env(responder=lambda p: next(outputs))
    d = env.gen.generate(USER, env.req().id)
    assert d.status is DraftStatus.DRAFT and len(env.llm.calls) == 2
    assert "rejected" in env.llm.calls[1]["prompt"]


def test_unknown_compliance_value_becomes_not_assessed():
    out = parse_output(reply("x", compliance="MAYBE"))
    assert out.suggested is ComplianceStatus.NOT_ASSESSED


@pytest.mark.parametrize("raw", ["[]", "{}", '{"answer": ""}', '{"answer": "a", "claims": 3}',
                                 '{"answer": "a", "claims": [{"text": 1}]}'])
def test_parse_output_rejects_bad_structure(raw):
    with pytest.raises(ValueError):
        parse_output(raw)


def test_all_claims_unsupported_leaves_a_note_instead_of_empty_text():
    out = validate_claims(ParsedOutput("Only claim.", (Claim("Only claim.", ()),),
                                       ComplianceStatus.NOT_ASSESSED), set())
    assert out.text == ALL_CLAIMS_REMOVED_TEXT and out.unsupported_claims == ("Only claim.",)


# --- 10.5 failure, retry, refine, batch ------------------------------------------------------
class Flaky:
    model_id = "flaky"

    def __init__(self, error):
        self.error, self.calls = error, 0

    def generate(self, prompt, **kwargs):
        self.calls += 1
        if self.error:
            raise self.error
        return LLMResponse(echo_first_passage(prompt), "flaky")


@pytest.mark.parametrize("error", [ProviderError("down"), ProviderRateLimitError("quota")])
def test_llm_error_saves_a_failed_draft_and_retry_repairs_it_in_place(error):
    llm = Flaky(error)
    env = Env(llm=llm)
    req = env.req()
    failed = env.gen.generate(USER, req.id)
    assert failed.status is DraftStatus.FAILED and failed.text == ""
    assert env.audit.query(AuditFilter(action="DRAFT_GENERATION_FAILED"))
    llm.error = None
    retried = env.gen.generate(USER, req.id)
    assert retried.id == failed.id and retried.status is DraftStatus.DRAFT
    assert len(env.drafts.drafts) == 1 and len(env.drafts.list_versions(failed.id)) == 1


def test_generate_on_an_existing_draft_is_refused():
    env = Env()
    req = env.req()
    env.gen.generate(USER, req.id)
    with pytest.raises(DraftExists):
        env.gen.generate(USER, req.id)


def test_refine_appends_a_version_and_keeps_the_old_one():
    env = Env()
    first = env.gen.generate(USER, env.req().id)
    new = env.gen.refine(USER, first.id, "Make it shorter")
    versions = env.drafts.list_versions(first.id)
    assert [v.text for v in versions][0] == first.text and len(versions) == 2
    assert new.current_version_id == versions[-1].id and new.id == first.id
    assert "Make it shorter" in env.llm.calls[-1]["prompt"]
    assert first.text in env.llm.calls[-1]["prompt"]


def test_refine_returns_an_approved_draft_to_draft():
    env = Env()
    first = env.gen.generate(USER, env.req().id)
    from dataclasses import replace
    env.drafts.save(replace(first, status=DraftStatus.APPROVED), None)
    assert env.gen.refine(USER, first.id, "tighten").status is DraftStatus.DRAFT


def test_refine_failure_leaves_the_draft_unchanged():
    llm = Flaky(None)
    env = Env(llm=llm)
    first = env.gen.generate(USER, env.req().id)
    llm.error = ProviderError("down")
    with pytest.raises(GenerationFailed):
        env.gen.refine(USER, first.id, "tighten")
    assert env.drafts.get(first.id) == first and len(env.drafts.list_versions(first.id)) == 1


def test_refine_rejects_blank_instruction_and_failed_draft():
    env = Env(llm=Flaky(ProviderError("x")))
    failed = env.gen.generate(USER, env.req().id)
    with pytest.raises(DraftError):
        env.gen.refine(USER, failed.id, "do it")
    with pytest.raises(DraftError):
        env.gen.refine(USER, failed.id, "  ")


def test_batch_job_is_idempotent_per_item_and_resumes_after_a_failure():
    env = Env()
    reqs = [env.req(f"{REQ_TEXT} {i}") for i in range(3)]
    job = env.gen.start_batch(USER, env.project, GenOptions(Tone.TECHNICAL, Length.DETAILED))
    assert job.total == 3
    payload = job.payload
    env.handler.process_item(0, payload)
    env.handler.process_item(0, payload)  # crash between the save and the cursor repeats the item
    assert len(env.llm.calls) == 1
    env.run_all()
    done = env.jobs.get(job.id)
    assert done.status is JobStatus.COMPLETED and len(env.drafts.drafts) == 3
    assert len(env.llm.calls) == 3
    assert all(env.drafts.get_for_requirement(r.id) for r in reqs)
    assert env.audit.query(AuditFilter(action="BATCH_GENERATION_REQUESTED"))


def test_batch_llm_failure_marks_that_draft_failed_and_the_job_continues():
    llm = Flaky(ProviderError("down"))
    env = Env(llm=llm)
    env.req(), env.req(REQ_TEXT + " again")
    env.gen.start_batch(USER, env.project)
    env.run_all()
    statuses = {d.status for d in env.drafts.drafts.values()}
    assert statuses == {DraftStatus.FAILED}


# --- 10.2 Property 13 ------------------------------------------------------------------------
ids_st = st.lists(st.uuids(), min_size=0, max_size=6, unique=True)


@st.composite
def llm_output(draw):
    retrieved = draw(ids_st)
    pool = [str(i) for i in retrieved] + [str(u) for u in draw(ids_st)] + ["garbage", ""]
    n = draw(st.integers(0, 6))
    claims = [Claim(f"Claim{i}x is true.", tuple(draw(st.lists(st.sampled_from(pool), max_size=3))))
              for i in range(n)] if pool else []
    answer = " ".join(c.text for c in claims) + draw(st.sampled_from(["", " Closing."]))
    return set(retrieved), ParsedOutput(answer or "Answer.", tuple(claims), ComplianceStatus.PARTIAL)


# Feature: rfp-analysis-proposal-platform, Property 13: Generated drafts contain only validated citations
@given(llm_output())
def test_property_13_generated_drafts_contain_only_validated_citations(case):
    retrieved, output = case
    out = validate_claims(output, retrieved)
    assert set(out.citation_ids) <= retrieved and len(set(out.citation_ids)) == len(out.citation_ids)
    kept = [c for c in output.claims
            if any(_uuid(i) in retrieved for i in c.passage_ids)]
    dropped = [c for c in output.claims if c not in kept]
    assert list(out.unsupported_claims) == [c.text for c in dropped]
    for c in dropped:
        assert c.text not in out.text  # unsupported claims are removed from the answer
    for c in kept:  # every remaining claim keeps at least one valid citation
        assert c.text in out.text
        assert {_uuid(i) for i in c.passage_ids} & retrieved <= set(out.citation_ids)
    assert out.text.strip()


def _uuid(raw: str) -> UUID | None:
    try:
        return UUID(raw)
    except ValueError:
        return None


# Feature: rfp-analysis-proposal-platform, Property 13: Generated drafts contain only validated citations
@given(st.lists(st.sampled_from(["unknown", "known"]), min_size=1, max_size=4))
def test_property_13_end_to_end_citations_refer_to_retrieved_passages(kinds):
    def responder(prompt):
        known = re.findall(r"passage_id=([0-9a-f-]{36})", prompt)[0]
        claims = [(f"Claim{i}x holds.", [known if k == "known" else str(uuid4())])
                  for i, k in enumerate(kinds)]
        return reply(" ".join(t for t, _ in claims), claims)
    env = Env(responder)
    d = env.gen.generate(USER, env.req().id)
    retrieved = {p.passage_id for p in env.gen.retriever.retrieve(REQ_TEXT, USER)}
    assert set(d.citation_ids) <= retrieved
    assert len(d.unsupported_claims) == kinds.count("unknown")
    assert bool(d.citation_ids) == ("known" in kinds)


# --- 10.3 / 10.4 confidence ------------------------------------------------------------------
def test_confidence_rule_examples():
    assert score_confidence([0.9, 0.8, 0.75], 0, 0.75, 0.5) is Confidence.HIGH
    assert score_confidence([0.9, 0.8, 0.75], 1, 0.75, 0.5) is Confidence.MEDIUM
    assert score_confidence([0.9, 0.8], 0, 0.75, 0.5) is Confidence.MEDIUM
    assert score_confidence([0.5], 1, 0.75, 0.5) is Confidence.MEDIUM
    assert score_confidence([0.5], 2, 0.75, 0.5) is Confidence.LOW
    assert score_confidence([0.49], 0, 0.75, 0.5) is Confidence.LOW
    assert score_confidence([], 0, 0.75, 0.5) is Confidence.LOW


_RANK = {Confidence.LOW: 0, Confidence.MEDIUM: 1, Confidence.HIGH: 2}
score_st = st.floats(0.0, 1.0, allow_nan=False)
thresholds_st = st.tuples(score_st, score_st).map(lambda t: (max(t), min(t)))


# Feature: rfp-analysis-proposal-platform, Property 14: Confidence scoring is total and monotonic
@given(st.lists(score_st, max_size=10), st.integers(0, 6), thresholds_st, score_st, score_st,
       st.integers(0, 9))
def test_property_14_confidence_scoring_is_total_and_monotonic(scores, unsupported, th, extra,
                                                                 higher_by, index):
    high, medium = th
    base = score_confidence(scores, unsupported, high, medium)
    assert base in Confidence
    # adding a Passage never lowers the indicator, whatever its score
    assert _RANK[score_confidence([*scores, extra], unsupported, high, medium)] >= _RANK[base]
    # raising one Passage score never lowers it
    if scores:
        raised = list(scores)
        i = index % len(raised)
        raised[i] = min(1.0, raised[i] + higher_by)
        assert _RANK[score_confidence(raised, unsupported, high, medium)] >= _RANK[base]
    # removing an unsupported claim never lowers it
    if unsupported:
        assert _RANK[score_confidence(scores, unsupported - 1, high, medium)] >= _RANK[base]


# --- 10.6 Property 15 ------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 15: Batch generation fills only the gaps
@given(st.lists(st.sampled_from(["none", "draft", "failed", "approved"]), min_size=0, max_size=6))
def test_property_15_batch_generation_fills_only_the_gaps(states):
    env = Env()
    reqs = [env.req(f"{REQ_TEXT} {i}") for i in range(len(states))]
    for r, state in zip(reqs, states):
        if state != "none":
            status = {"draft": DraftStatus.DRAFT, "failed": DraftStatus.FAILED,
                      "approved": DraftStatus.APPROVED}[state]
            did = uuid4()
            text = "" if status is DraftStatus.FAILED else f"existing {did}"
            env.drafts.save(DraftResponse(did, r.id, status, None, None, text=text), None)
    before = {d.requirement_id: d for d in env.drafts.drafts.values()}
    env.gen.start_batch(USER, env.project)
    env.run_all()
    assert len(env.drafts.drafts) == len(reqs)
    for r, state in zip(reqs, states):
        d = env.drafts.get_for_requirement(r.id)
        assert d is not None
        if state == "none":
            assert d.status is DraftStatus.DRAFT and d.text
        else:
            assert d == before[r.id]  # existing drafts are untouched
    assert len(env.llm.calls) == states.count("none")


# --- API -------------------------------------------------------------------------------------
class ApiEnv(Env):
    def __init__(self, **kw):
        super().__init__(**kw)
        app = create_app()
        self.members = InMemoryProjectRepository()
        self.project = self.members.create_project("p", "c", USER.id).id
        s = app.state
        s.user_repository, s.project_repository = self.users, self.members
        s.requirement_repository, s.draft_repository = self.requirements, self.drafts
        s.audit_service, s.response_generator = self.audit, self.gen
        s.token_verifier = FakeTokenVerifier({f"tok-{u.id}": u.email for u in USERS.values()})
        self.client = TestClient(app)

    def post(self, path, body=None, role=Role.CONSULTANT):
        return self.client.post(path, json=body if body is not None else {},
                                headers={"Authorization": f"Bearer tok-{USERS[role].id}"})


def test_api_generate_conflict_refine_and_batch():
    env = ApiEnv()
    req = env.req()
    r = env.post(f"/requirements/{req.id}/draft", {"tone": "technical", "length": "short"})
    assert r.status_code == 201
    body = r.json()
    assert body["status"] == "DRAFT" and body["confidence"] in {"HIGH", "MEDIUM", "LOW"}
    assert body["citation_passage_ids"] and body["can_retry"] is False
    assert env.post(f"/requirements/{req.id}/draft").status_code == 409
    assert env.post(f"/drafts/{body['id']}/refine", {"instruction": "shorter"}).status_code == 200
    assert env.post(f"/drafts/{body['id']}/refine", {"instruction": " "}).status_code == 422
    env.req(REQ_TEXT + " two")
    b = env.post(f"/projects/{env.project}/drafts/batch")
    assert b.status_code == 202 and b.json()["total"] == 1
    assert env.post(f"/requirements/{uuid4()}/draft").status_code == 404


def test_api_denies_non_members_and_writes_an_audit_entry():
    env = ApiEnv()
    req = env.req()
    env.requirements.save_changes([], [], [])
    other = Requirement(req.id, env.project, None, req.text, req.type, True)
    env.requirements.save_changes([], [other], [])
    env.members.add_member(env.project, USERS[Role.REVIEWER].id)
    r = env.post(f"/requirements/{req.id}/draft")
    assert r.status_code == 403
    assert env.audit.query(AuditFilter(action="ACCESS_DENIED"))
    assert env.post(f"/projects/{env.project}/drafts/batch").status_code == 403
    assert env.drafts.drafts == {}
