"""Requirement extraction, management and RFP summary (tasks 5.1 to 5.8), Properties 4 to 8.
The LLM is FakeLLMProvider and Document AI is FakePdfExtractor: no Google Cloud call is made."""
import json
import re
import string
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from hypothesis import given, strategies as st

from app.infrastructure.documentai import FakePdfExtractor
from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.object_store import InMemoryObjectStore
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.providers.base import ProviderError
from app.infrastructure.providers.fakes import FakeLLMProvider
from app.infrastructure.repositories import (
    InMemoryAuditRepository, InMemoryProjectRepository, InMemoryRequirementRepository,
    InMemorySectionRepository, InMemorySummaryRepository, InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditFilter, AuditService
from app.services.extract_job import ExtractJobHandler, ProjectSections
from app.services.job_wiring import extraction_after_parse
from app.services.jobs import InMemoryJobRepository, JobService
from app.services.parse_job import RfpParseHandler
from app.services.projects import PARSE_JOB, ProjectService
from app.services.requirements import (
    EXTRACT_JOB, MANDATORY_KEYWORDS, OPTIONAL_KEYWORDS, Requirement, RequirementExtractor,
    RequirementService, RequirementType, detect_mandatory, merge_extracted, original_text,
)
from app.services.rfp_parser import RFPParser, Section
from app.services.summary import (
    NOT_FOUND, SUMMARY_KEYS, RfpSummarizer, SummaryGenerationError, SummaryItem, SummaryService,
)
from tests.unit.test_rfp_parsing import make_docx

TYPES = [t.value for t in RequirementType]


def section(title="Security", text="The vendor shall encrypt data.", order=0) -> Section:
    return Section(uuid4(), uuid4(), None, title, text, "Page 1", order, "rfp.docx")


def req_json(*items) -> str:
    return json.dumps({"requirements": [
        {"text": t, "type": ty, "mandatory": m} for t, ty, m in items]})


class Scripted:
    """LLM stand-in that returns the given replies in order, then repeats the last one."""
    model_id = "scripted"

    def __init__(self, *replies: str) -> None:
        self.replies, self.prompts = list(replies), []

    def generate(self, prompt, **kwargs):
        from app.infrastructure.providers.base import LLMResponse
        self.prompts.append(prompt)
        i = min(len(self.prompts), len(self.replies)) - 1
        return LLMResponse(self.replies[i], "scripted")


class Routed(Scripted):
    """Extraction prompts get the scripted replies; summary prompts get ``summary_reply``."""

    def __init__(self, *replies: str, summary_reply: str = '{"items": {}}') -> None:
        super().__init__(*replies)
        self.summary_reply = summary_reply

    def generate(self, prompt, **kwargs):
        if "<rfp_sections>" in prompt:
            from app.infrastructure.providers.base import LLMResponse
            return LLMResponse(self.summary_reply, "routed")
        return super().generate(prompt, **kwargs)


# --- 5.1 extractor ---------------------------------------------------------------------------

def test_extracts_typed_requirements_with_source_and_span():
    s = section(text="Intro line.\nThe vendor shall encrypt data at rest.\nOptional: a demo.")
    llm = Scripted(req_json(("The vendor shall encrypt data at rest.", "non_functional", True)))
    (r,) = RequirementExtractor(llm).extract_section(uuid4(), s)
    assert (r.type, r.mandatory, r.section_id, r.user_edited) == (
        RequirementType.NON_FUNCTIONAL, True, s.id, False)
    assert s.text[r.source_span["start"]:r.source_span["end"]] == "The vendor shall encrypt data at rest."
    assert original_text(r, {s.id: s}) == "The vendor shall encrypt data at rest."
    assert llm.prompts[0].count("<section_text>") == 1


def test_unlocated_quote_shows_the_whole_section():
    s = section(text="Provide 24x7 support.")
    (r,) = RequirementExtractor(Scripted(req_json(("Round the clock support", "functional", False)))
                                ).extract_section(uuid4(), s)
    assert r.source_span == {"start": None, "end": None}
    assert original_text(r, {s.id: s}) == "Provide 24x7 support."


def test_invalid_output_gets_one_repair_retry_with_the_error():
    llm = Scripted("not json", req_json(("Must log in", "functional", True)))
    out = RequirementExtractor(llm).extract_section(uuid4(), section())
    assert [r.text for r in out] == ["Must log in"] and len(llm.prompts) == 2
    assert "rejected" in llm.prompts[1] and "not json" in llm.prompts[1]


def test_second_invalid_output_marks_the_section_failed_and_saves_nothing():
    llm = Scripted("nope", req_json(("x", "bogus_type", True)))
    s = section()
    result = RequirementExtractor(llm).extract(uuid4(), [s], [])
    assert len(llm.prompts) == 2
    assert result.requirements == [] and result.failed_section_ids == [s.id]


@pytest.mark.parametrize("bad", [
    "[]", '{"requirements": "x"}', '{"requirements": [1]}',
    req_json(("  ", "functional", True)), req_json(("a", "Functional", True)),
    json.dumps({"requirements": [{"text": "a", "type": "functional", "mandatory": "yes"}]}),
    json.dumps({"requirements": [{"text": "a", "type": "functional"}]}),
])
def test_schema_rejects_bad_items(bad):
    llm = Scripted(bad)
    assert RequirementExtractor(llm).extract_section(uuid4(), section()) is None


def test_empty_section_skips_the_llm_and_empty_list_is_valid():
    llm = Scripted('{"requirements": []}')
    ex = RequirementExtractor(llm)
    assert ex.extract(uuid4(), [section(text="  ")], []).requirements == []
    assert llm.prompts == []
    assert ex.extract_section(uuid4(), section()) == []


def test_provider_errors_are_not_swallowed():
    class Boom:
        model_id = "boom"

        def generate(self, *a, **k):
            raise ProviderError("down")
    with pytest.raises(ProviderError):
        RequirementExtractor(Boom()).extract_section(uuid4(), section())


# --- 5.2 Property 4 --------------------------------------------------------------------------

def _oracle_valid(raw: str) -> bool:
    try:
        data = json.loads(raw)
    except ValueError:
        return False
    if not isinstance(data, dict) or not isinstance(data.get("requirements"), list):
        return False
    return all(isinstance(i, dict) and isinstance(i.get("text"), str) and i["text"].strip()
               and i.get("type") in TYPES and isinstance(i.get("mandatory"), bool)
               for i in data["requirements"])


_item = st.fixed_dictionaries({
    "text": st.one_of(st.text(max_size=40), st.integers(), st.none()),
    "type": st.one_of(st.sampled_from(TYPES), st.sampled_from(TYPES), st.text(max_size=8), st.none()),
    "mandatory": st.one_of(st.booleans(), st.booleans(), st.just("true"), st.none()),
})
_raw = st.one_of(
    st.lists(_item, max_size=4).map(lambda items: json.dumps({"requirements": items})),
    st.lists(st.fixed_dictionaries({
        "text": st.text(min_size=1, max_size=40).filter(lambda t: t.strip()),
        "type": st.sampled_from(TYPES), "mandatory": st.booleans()}), max_size=4
    ).map(lambda items: json.dumps({"requirements": items})),
    st.sampled_from(["", "garbage", "[]", "{}", "null", '{"requirements": null}']),
)


# Feature: rfp-analysis-proposal-platform, Property 4: Extracted Requirements are well-formed
@given(first=_raw, second=_raw)
def test_property_4_extracted_requirements_are_well_formed(first, second):
    s = section(text="Some RFP section text.")
    pid = uuid4()
    result = RequirementExtractor(Scripted(first, second)).extract(pid, [s], [])
    accepted = first if _oracle_valid(first) else second if _oracle_valid(second) else None
    if accepted is None:
        assert result.requirements == [] and result.failed_section_ids == [s.id]  # not saved
        return
    assert result.failed_section_ids == []
    expected, seen = [], set()
    for e in json.loads(accepted)["requirements"]:  # the merge keeps one of identical texts
        if " ".join(e["text"].lower().split()) not in seen:
            seen.add(" ".join(e["text"].lower().split()))
            expected.append(e)
    assert len(result.requirements) == len(expected)
    for r, e in zip(result.requirements, expected):
        assert r.type in set(RequirementType) and r.type.value == e["type"]
        assert isinstance(r.mandatory, bool)
        assert r.section_id == s.id and r.project_id == pid
        assert r.text == e["text"].strip()


# --- 5.3 Property 5 --------------------------------------------------------------------------

_words = st.lists(st.text(alphabet=string.ascii_letters, min_size=1, max_size=8), max_size=8)


# Feature: rfp-analysis-proposal-platform, Property 5: Mandatory detection follows the keyword rules
@given(words=_words, kw=st.sampled_from(MANDATORY_KEYWORDS + OPTIONAL_KEYWORDS + ("",)),
       pos=st.integers(0, 8), upper=st.booleans(), llm_mandatory=st.booleans())
def test_property_5_mandatory_detection_follows_the_keyword_rules(words, kw, pos, upper, llm_mandatory):
    words = list(words)
    if kw:
        words.insert(min(pos, len(words)), kw.upper() if upper else kw)
    text = " ".join(words) or "x"
    tokens = {t.lower() for t in re.findall(r"[A-Za-z]+", text)}
    has_mandatory, has_optional = bool(tokens & set(MANDATORY_KEYWORDS)), bool(tokens & set(OPTIONAL_KEYWORDS))
    # through the extractor, with an LLM that may disagree
    s = section(text=text)
    (r,) = RequirementExtractor(Scripted(req_json((text, "functional", llm_mandatory)))
                                ).extract_section(uuid4(), s) or [None]
    if has_mandatory:
        assert r.mandatory is True  # even when the LLM says optional
        assert r.needs_review == (not llm_mandatory)
    elif has_optional:
        assert r.mandatory == llm_mandatory  # the stricter of the two
        assert r.needs_review == llm_mandatory
    else:
        assert r.mandatory == llm_mandatory and r.needs_review is False
    assert detect_mandatory(text, llm_mandatory) == (r.mandatory, r.needs_review)


# --- 5.4 management and re-extraction ----------------------------------------------------------

_texts = st.sampled_from(["alpha", "beta", "gamma", "Alpha  ", "delta"])
_pool = [uuid4() for _ in range(3)]


@st.composite
def _requirement(draw, edited=None):
    start = draw(st.one_of(st.none(), st.integers(0, 20)))
    span = {"start": None, "end": None} if start is None else {"start": start, "end": start + draw(st.integers(1, 10))}
    return Requirement(
        uuid4(), PID, draw(st.one_of(st.none(), st.sampled_from(_pool))), draw(_texts),
        draw(st.sampled_from(list(RequirementType))), draw(st.booleans()), span,
        user_edited=draw(st.booleans()) if edited is None else edited)


PID = uuid4()


# Feature: rfp-analysis-proposal-platform, Property 6: Re-extraction never changes user-edited Requirements
@given(existing=st.lists(_requirement(), max_size=8), extracted=st.lists(_requirement(edited=False), max_size=8),
       scope=st.sets(st.sampled_from(_pool)))
def test_property_6_reextraction_never_changes_user_edited_requirements(existing, extracted, scope):
    before = {r.id: r for r in existing if r.user_edited}
    result = merge_extracted(existing, extracted, scope)
    after = {r.id: r for r in result if r.user_edited}
    assert after == before
    assert len({r.id for r in result}) == len(result)
    assert not any(r.user_edited for r in extracted)


class Api:
    """The full chain: upload, parse job, extract job (queued by the parse job), REST routes."""

    def __init__(self, llm=None, docai=None):
        self.users = {r: User(uuid4(), f"{r.value.lower()}@example.com", r.value, r) for r in Role}
        self.projects = InMemoryProjectRepository()
        self.sections = InMemorySectionRepository()
        self.reqs = InMemoryRequirementRepository()
        self.summaries = InMemorySummaryRepository()
        self.audit_repo = InMemoryAuditRepository()
        self.audit = AuditService(self.audit_repo)
        self.store, self.queue = InMemoryObjectStore(), FakeJobQueue()
        self.llm = llm or Routed(req_json(("The vendor shall encrypt data.", "non_functional", False)))
        parse = RfpParseHandler(self.projects, self.store, RFPParser(docai or FakePdfExtractor([])),
                                self.sections)
        self.psections = ProjectSections(self.projects, self.sections)
        self.extract = ExtractJobHandler(self.psections, self.reqs, self.summaries,
                                         RequirementExtractor(self.llm), RfpSummarizer(self.llm))
        self.jobs = JobService(InMemoryJobRepository(), self.queue,
                               {PARSE_JOB: parse, EXTRACT_JOB: self.extract})
        parse.on_parsed = extraction_after_parse(self.jobs)
        self.rs = RequirementService(self.reqs, self.psections, self.audit, self.jobs)
        app = create_app()
        app.state.audit_service = self.audit
        app.state.user_repository = InMemoryUserRepository(list(self.users.values()))
        app.state.project_repository = self.projects
        app.state.section_repository = self.sections
        app.state.job_service = self.jobs
        app.state.object_store = self.store
        app.state.project_service = ProjectService(self.projects, self.store, self.jobs, self.audit)
        app.state.requirement_repository = self.reqs
        app.state.requirement_service = self.rs
        app.state.summary_service = SummaryService(self.summaries, self.audit)
        app.state.token_verifier = FakeTokenVerifier(
            {f"tok-{u.id}": u.email for u in self.users.values()})
        self.client = TestClient(app)
        self.pid = self.client.post("/projects", json={"name": "P", "customer_name": "C"},
                                    headers=self.h()).json()["id"]

    def h(self, role=Role.CONSULTANT):
        return {"Authorization": f"Bearer tok-{self.users[role].id}"}

    def upload_and_run(self, name="rfp.docx", data=None):
        data = data or make_docx([("h", 1, "Security"), ("p", "The vendor shall encrypt data.")])
        r = self.client.post(f"/projects/{self.pid}/files", files={"file": (name, data)},
                             headers=self.h())
        assert r.status_code == 202, r.text
        self.queue.drain(self.jobs.run)

    def get(self, path, role=Role.CONSULTANT):
        return self.client.get(f"/projects/{self.pid}{path}", headers=self.h(role))

    def requirements(self):
        r = self.get("/requirements")
        assert r.status_code == 200, r.text
        return r.json()


def test_parse_completion_queues_extraction_and_requirements_show_original_text():
    api = Api()
    api.upload_and_run()
    (r,) = api.requirements()
    assert (r["type"], r["mandatory"], r["user_edited"]) == ("non_functional", True, False)
    assert r["original_text"] == "The vendor shall encrypt data."  # 3.5
    assert r["source"]["section_title"] == "Security" and r["source"]["source_file"] == "rfp.docx"
    assert r["source"]["page_or_sheet"] == "Page 1"
    assert api.client.get(f"/projects/{api.pid}/requirements/{r['id']}", headers=api.h()
                          ).json()["original_text"] == r["original_text"]
    # the extract job reached COMPLETED and the summary was generated after it (4.1)
    assert {i["key"] for i in api.get("/summary").json()} == set(SUMMARY_KEYS)


def test_failed_section_is_reported_in_the_outline():
    api = Api(Routed("bad", "still bad"))
    api.upload_and_run()
    assert api.requirements() == []
    (f,) = api.get("/outline").json()
    assert f["sections"][0]["extraction_failed"] is True


def test_extract_item_is_idempotent_and_a_provider_error_resumes_at_the_failed_item():
    calls = {"n": 0}

    class Flaky(Routed):
        def generate(self, prompt, **kw):
            if "<section_text>" in prompt:
                calls["n"] += 1
                if calls["n"] == 2:
                    raise ProviderError("quota")
            return super().generate(prompt, **kw)

    llm = Flaky(req_json(("A shall do", "functional", True)))
    api = Api(llm)
    data = make_docx([("h", 1, "One"), ("p", "a"), ("h", 1, "Two"), ("p", "b"), ("h", 1, "Three"), ("p", "c")])
    api.upload_and_run(data=data)
    (failed,) = [j for j in api.jobs.repo.jobs.values() if j.status.value == "FAILED"]
    assert failed.type == EXTRACT_JOB and failed.failed_item == 1
    assert len(api.requirements()) == 1  # section 0 stays committed
    api.jobs.resume(failed.id)
    api.queue.drain(api.jobs.run)
    assert api.jobs.get(failed.id).status.value == "COMPLETED"
    # each section produced the same text, so the merge keeps one Requirement per matching text
    assert 1 <= len(api.requirements()) <= 3
    assert calls["n"] == 4  # section 1 was retried, section 0 was not repeated
    n = len(api.requirements())
    api.extract.process_item(0, failed.payload)
    api.extract.process_item(0, failed.payload)  # a repeated item adds nothing
    assert len(api.requirements()) == n


def test_reextract_keeps_edited_and_replaces_unedited():
    llm = Routed(req_json(("The vendor shall encrypt data.", "non_functional", True),
                          ("Provide training.", "functional", False)))
    api = Api(llm)
    api.upload_and_run()
    by_text = {r["text"]: r for r in api.requirements()}
    edit = api.client.patch(f"/projects/{api.pid}/requirements/{by_text['Provide training.']['id']}",
                            json={"text": "Provide on-site training.", "mandatory": True},
                            headers=api.h())
    assert edit.status_code == 200 and edit.json()["user_edited"] is True
    llm.replies = [req_json(("The vendor shall encrypt data.", "non_functional", True),
                            ("Provide hosting.", "functional", False))]
    llm.prompts.clear()
    r = api.client.post(f"/projects/{api.pid}/requirements/reextract", headers=api.h())
    assert r.status_code == 202
    api.queue.drain(api.jobs.run)
    texts = sorted(x["text"] for x in api.requirements())
    assert texts == ["Provide hosting.", "Provide on-site training.", "The vendor shall encrypt data."]
    kept = next(x for x in api.requirements() if x["text"] == "Provide on-site training.")
    assert kept["id"] == by_text["Provide training."]["id"] and kept["mandatory"] is True
    assert next(x for x in api.requirements() if x["text"].startswith("The vendor"))["id"] == \
        by_text["The vendor shall encrypt data."]["id"]  # unchanged unedited one keeps its id


def test_reextract_without_a_parsed_file_is_409_and_needs_edit_permission():
    api = Api()
    assert api.client.post(f"/projects/{api.pid}/requirements/reextract", headers=api.h()).status_code == 409
    assert api.client.post(f"/projects/{api.pid}/requirements/reextract").status_code == 401
    assert api.client.get(f"/projects/{uuid4()}/requirements", headers=api.h()).status_code == 404


def test_routes_add_merge_split_delete_and_audit():
    api = Api(Routed(req_json(("Shall A.", "functional", True), ("Should B.", "commercial", False))))
    api.upload_and_run()
    a, b = sorted(api.requirements(), key=lambda r: r["text"])
    base = f"/projects/{api.pid}/requirements"
    added = api.client.post(base, json={"text": "Must C", "type": "compliance", "mandatory": True},
                            headers=api.h()).json()
    assert added["user_edited"] is True and added["original_text"] == ""
    merged = api.client.post(base + "/merge", json={"ids": [a["id"], b["id"]]}, headers=api.h())
    assert merged.status_code == 200 and merged.json()["id"] == a["id"]
    assert merged.json()["text"] == "Shall A.\nShould B." and merged.json()["mandatory"] is True
    assert merged.json()["original_text"].count("The vendor shall encrypt data.") == 2
    assert api.client.get(f"{base}/{b['id']}", headers=api.h()).status_code == 404
    parts = api.client.post(f"{base}/{a['id']}/split", json={"parts": ["Shall A.", "Should B."]},
                            headers=api.h())
    assert parts.status_code == 200 and len(parts.json()) == 2
    new_id = parts.json()[1]["id"]
    assert api.client.delete(f"{base}/{new_id}", headers=api.h()).status_code == 204
    assert api.client.delete(f"{base}/{new_id}", headers=api.h()).status_code == 404
    actions = [e.action for e in api.audit_repo.entries if e.action.startswith("REQUIREMENT_")]
    assert actions == ["REQUIREMENT_ADDED", "REQUIREMENT_MERGED", "REQUIREMENT_SPLIT",
                       "REQUIREMENT_DELETED"]
    assert all(e.actor_id == api.users[Role.CONSULTANT].id for e in api.audit_repo.entries
               if e.action.startswith("REQUIREMENT_"))


@pytest.mark.parametrize("call, body", [
    ("post:/merge", {"ids": [str(uuid4())]}), ("post:/merge", {"ids": [str(uuid4()), str(uuid4())]}),
    ("patch:/{r}", {}), ("patch:/{r}", {"text": "  "}), ("post:/{r}/split", {"parts": ["a", " "]}),
    ("post:/{r}/split", {"parts": ["a"]}), ("post:", {"text": " ", "type": "functional", "mandatory": True}),
    ("post:", {"text": "x", "type": "nope", "mandatory": True}),
])
def test_invalid_management_requests_are_rejected_and_not_audited(call, body):
    api = Api()
    api.upload_and_run()
    r = api.requirements()[0]
    verb, path = call.split(":", 1)
    before = len(api.audit_repo.entries)
    res = getattr(api.client, verb)(f"/projects/{api.pid}/requirements{path.format(r=r['id'])}",
                                    json=body, headers=api.h())
    assert res.status_code in (404, 422)
    assert len(api.audit_repo.entries) == before


def test_requirements_of_another_project_are_not_reachable():
    api = Api()
    api.upload_and_run()
    r = api.requirements()[0]
    other = api.client.post("/projects", json={"name": "O", "customer_name": "C"},
                            headers=api.h()).json()["id"]
    assert api.client.delete(f"/projects/{other}/requirements/{r['id']}", headers=api.h()).status_code == 404


# --- 5.6 Property 7 --------------------------------------------------------------------------

# Feature: rfp-analysis-proposal-platform, Property 7: Edits are saved and audited
@given(data=st.data())
def test_property_7_edits_are_saved_and_audited(data):
    repo, audit_repo = InMemoryRequirementRepository(), InMemoryAuditRepository()
    audit = AuditService(audit_repo)
    pid = uuid4()
    svc = RequirementService(repo, ProjectSections(InMemoryProjectRepository(), InMemorySectionRepository()), audit)
    repo.save_changes([Requirement(uuid4(), pid, uuid4(), f"seed {i}", RequirementType.FUNCTIONAL, False)
                       for i in range(3)], [], [])
    actors = [uuid4(), uuid4()]
    text = st.text(alphabet=string.ascii_letters + " ", min_size=1, max_size=12).filter(lambda t: t.strip())
    for _ in range(data.draw(st.integers(1, 8))):
        actor = data.draw(st.sampled_from(actors))
        live = {r.id: r for r in repo.list_for_project(pid)}
        ops = ["add"] + (["edit", "split", "delete"] if live else []) + (["merge"] if len(live) > 1 else [])
        op = data.draw(st.sampled_from(ops))
        n_before = len(audit_repo.entries)
        if op == "add":
            t, ty, m = data.draw(text), data.draw(st.sampled_from(list(RequirementType))), data.draw(st.booleans())
            new = svc.add(actor, pid, t, ty, m)
            got = repo.get(new.id)
            assert (got.text, got.type, got.mandatory, got.user_edited) == (t.strip(), ty, m, True)
            action, target = "REQUIREMENT_ADDED", new.id
        elif op == "edit":
            rid = data.draw(st.sampled_from(sorted(live, key=str)))
            t, ty = data.draw(text), data.draw(st.sampled_from(list(RequirementType)))
            svc.edit(actor, pid, rid, text=t, type=ty)
            got = repo.get(rid)
            assert (got.text, got.type, got.user_edited) == (t.strip(), ty, True)
            action, target = "REQUIREMENT_EDITED", rid
        elif op == "delete":
            rid = data.draw(st.sampled_from(sorted(live, key=str)))
            svc.delete(actor, pid, rid)
            assert repo.get(rid) is None
            action, target = "REQUIREMENT_DELETED", rid
        elif op == "split":
            rid = data.draw(st.sampled_from(sorted(live, key=str)))
            parts = data.draw(st.lists(text, min_size=2, max_size=4))
            out = svc.split(actor, pid, rid, parts)
            assert [repo.get(r.id).text for r in out] == [p.strip() for p in parts]
            assert all(repo.get(r.id).user_edited for r in out)
            action, target = "REQUIREMENT_SPLIT", rid
        else:
            ids = data.draw(st.lists(st.sampled_from(sorted(live, key=str)), min_size=2, max_size=3, unique=True))
            merged = svc.merge(actor, pid, ids)
            assert merged.id == ids[0] and all(repo.get(i) is None for i in ids[1:])
            assert repo.get(ids[0]).mandatory == any(live[i].mandatory for i in ids)
            action, target = "REQUIREMENT_MERGED", ids[0]
        assert len(audit_repo.entries) == n_before + 1
        entry = audit.query(AuditFilter(user_id=actor, action=action, project_id=pid), 1000)[-1]
        assert entry.actor_id == actor and entry.target_id == str(target) and entry.id == audit_repo.entries[-1].id


# --- 5.7 summary -----------------------------------------------------------------------------

def summary_json(found: dict[str, tuple[str, str]]) -> str:
    return json.dumps({"items": {k: {"found": True, "value": v, "section": ref}
                                 for k, (v, ref) in found.items()}})


def test_summary_items_have_sources_and_missing_ones_are_not_found():
    api = Api(Routed(req_json(("The vendor shall encrypt data.", "non_functional", True)),
                     summary_reply=summary_json({"objective": ("Replace the CRM", "S1"),
                                                 "contract_terms": ("3 year term", "S1")})))
    api.upload_and_run()
    items = {i["key"]: i for i in api.get("/summary").json()}
    assert set(items) == set(SUMMARY_KEYS)
    assert items["objective"]["value"] == "Replace the CRM" and items["objective"]["found"] is True
    assert items["objective"]["source"]["section_title"] == "Security"
    assert items["objective"]["source"]["source_file"] == "rfp.docx"
    assert items["scope"]["generated_value"] == NOT_FOUND and items["scope"]["found"] is False
    assert items["scope"]["source"] is None
    # edit keeps the generated value (4.5); regeneration leaves an edited item alone
    r = api.client.patch(f"/projects/{api.pid}/summary", headers=api.h(),
                         json={"items": {"objective": "Replace CRM and ERP", "scope": "Phase 1 only"}})
    assert r.status_code == 200
    got = {i["key"]: i for i in r.json()}
    assert got["objective"]["edited_value"] == "Replace CRM and ERP"
    assert got["objective"]["generated_value"] == "Replace the CRM"
    assert got["scope"]["generated_value"] == NOT_FOUND and got["scope"]["found"] is True
    api.rs.reextract(api.users[Role.CONSULTANT].id, UUID(api.pid))
    api.queue.drain(api.jobs.run)
    again = {i["key"]: i for i in api.get("/summary").json()}
    assert again["objective"]["edited_value"] == "Replace CRM and ERP"
    assert again["objective"]["generated_value"] == "Replace the CRM"
    cleared = api.client.patch(f"/projects/{api.pid}/summary", json={"items": {"objective": None}},
                               headers=api.h()).json()
    assert next(i for i in cleared if i["key"] == "objective")["value"] == "Replace the CRM"
    assert sum(e.action == "SUMMARY_EDITED" for e in api.audit_repo.entries) == 3


def test_summary_edit_validation_and_permissions():
    api = Api()
    url = f"/projects/{api.pid}/summary"
    assert api.client.patch(url, json={"items": {"scope": "x"}}, headers=api.h()).status_code == 404  # not generated
    api.upload_and_run()
    assert api.client.patch(url, json={"items": {"nope": "x"}}, headers=api.h()).status_code == 422
    assert api.client.patch(url, json={"items": {"scope": "  "}}, headers=api.h()).status_code == 422
    assert api.client.patch(url, json={"items": {}}, headers=api.h()).status_code == 422
    assert api.client.patch(url, json={"items": {"scope": "x"}}).status_code == 401


def test_summary_with_no_text_is_all_not_found_without_an_llm_call():
    llm = Scripted("x")
    items = RfpSummarizer(llm).summarize(uuid4(), [section(text="")])
    assert {i.generated_value for i in items} == {NOT_FOUND} and llm.prompts == []


def test_summary_repair_retry_then_error():
    s = section()
    good = summary_json({"scope": ("All of it", "S1")})
    ok = RfpSummarizer(Scripted("bad", good)).summarize(uuid4(), [s])
    assert next(i for i in ok if i.key == "scope").source_section_id == s.id
    with pytest.raises(SummaryGenerationError):
        RfpSummarizer(Scripted("bad", summary_json({"scope": ("x", "S9")}))).summarize(uuid4(), [s])


# --- 5.8 Property 8 --------------------------------------------------------------------------

_sum_item = st.one_of(
    st.just(None),
    st.fixed_dictionaries({"found": st.just(False)}),
    st.fixed_dictionaries({"found": st.just(True), "value": st.text(max_size=20),
                           "section": st.sampled_from(["S1", "S2", "S3", "", "X"])}),
    st.fixed_dictionaries({"found": st.just(True), "value": st.text(min_size=1, max_size=20).filter(lambda t: t.strip()),
                           "section": st.sampled_from(["S1", "S2"])}),
)
_sum_raw = st.one_of(
    st.dictionaries(st.sampled_from(SUMMARY_KEYS), _sum_item, max_size=7).map(
        lambda d: json.dumps({"items": {k: v for k, v in d.items() if v is not None}})),
    st.sampled_from(["", "junk", "{}", '{"items": []}']),
)


# Feature: rfp-analysis-proposal-platform, Property 8: Summary items are complete and keep generated values
@given(first=_sum_raw, second=_sum_raw,
       edits=st.dictionaries(st.sampled_from(SUMMARY_KEYS),
                             st.text(min_size=1, max_size=15).filter(lambda t: t.strip()), max_size=7))
def test_property_8_summary_items_are_complete_and_keep_generated_values(first, second, edits):
    secs = [section(f"T{i}", f"text {i}", i) for i in range(3)]
    pid = uuid4()
    try:
        items = RfpSummarizer(Scripted(first, second)).summarize(pid, secs)
    except SummaryGenerationError:
        return  # invalid twice: nothing is stored
    assert [i.key for i in items] == list(SUMMARY_KEYS)  # complete
    ids = {s.id for s in secs}
    for i in items:
        assert i.generated_value == NOT_FOUND and i.source_section_id is None or (
            i.generated_value.strip() and i.generated_value != "" and i.source_section_id in ids)
    repo = InMemorySummaryRepository()
    repo.save_generated(items)
    if edits:
        SummaryService(repo, AuditService(InMemoryAuditRepository())).edit(uuid4(), pid, edits)
    # a later regeneration must not lose either value of an edited item
    repo.save_generated([SummaryItem(pid, k, "regenerated", None, ids.copy().pop()) for k in SUMMARY_KEYS])
    stored = {i.key: i for i in repo.list_for_project(pid)}
    originals = {i.key: i for i in items}
    for key, value in edits.items():
        assert stored[key].edited_value == value.strip()
        assert stored[key].generated_value == originals[key].generated_value
        assert stored[key].source_section_id == originals[key].source_section_id
