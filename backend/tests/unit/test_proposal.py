"""Compliance matrix, proposal assembly and export (tasks 12.1 to 12.8), Properties 20 to 23.
LLM, object store and PDF converter are fakes: no Google Cloud call is made and LibreOffice is not
run (see ``test_real_libreoffice_conversion``, skipped when ``soffice`` is not installed)."""
import io
import shutil
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from docx import Document
from hypothesis import given, strategies as st
from openpyxl import load_workbook

from app.infrastructure.object_store import InMemoryObjectStore
from app.infrastructure.providers.base import ProviderError
from app.infrastructure.providers.fakes import FakeLLMProvider
from app.infrastructure.repositories import (
    InMemoryDraftRepository, InMemoryProposalRepository, InMemoryRequirementRepository,
    InMemorySummaryRepository, InMemoryTemplateRepository,
)
from app.services.access_control import Role
from app.services.audit import AuditFilter, AuditService
from app.services.compliance import (
    ComplianceService, InvalidStatus, MatrixRow, count_mandatory_not_compliant,
    export_matrix_xlsx, read_matrix_xlsx,
)
from app.services.drafts import ComplianceStatus, DraftResponse, DraftStatus, DraftVersion
from app.services.proposal import (
    NOTHING_TO_SUMMARISE, SECTION_KEYS, SUMMARY_FAILED, ConversionFailed, ConverterUnavailable,
    ExecutiveSummaryWriter, InvalidTemplate, LibreOfficeConverter, PendingConfirmationRequired,
    ProposalAssembler, ProposalService, Template, TemplateNotFound, TemplateService,
    render_docx, section_order, validate_template,
)
from app.services.requirements import Requirement, RequirementNotFound, RequirementType
from app.services.summary import NOT_FOUND, SummaryItem
from tests.unit.test_response_generation import USER, USERS, ApiEnv, make_req

from app.infrastructure.repositories import InMemoryAuditRepository

STATUSES = [s.value for s in ComplianceStatus]


class FakePdf:
    def __init__(self, fail=None):
        self.fail, self.inputs = fail, []

    def convert(self, docx: bytes) -> bytes:
        if self.fail:
            raise self.fail
        self.inputs.append(docx)
        return b"%PDF-fake"


class Env:
    def __init__(self, llm=None, converter=None):
        self.requirements, self.drafts = InMemoryRequirementRepository(), InMemoryDraftRepository()
        self.summaries, self.templates = InMemorySummaryRepository(), InMemoryTemplateRepository()
        self.proposals, self.store = InMemoryProposalRepository(), InMemoryObjectStore()
        self.audit = AuditService(InMemoryAuditRepository())
        self.llm = llm or FakeLLMProvider(lambda p: "EXEC SUMMARY TEXT", model_id="fake-model")
        self.converter = converter or FakePdf()
        self.project = uuid4()
        self.compliance = ComplianceService(self.requirements, self.drafts, self.audit)
        self.assembler = ProposalAssembler(
            self.requirements, self.drafts, self.summaries, self.templates, self.proposals,
            self.compliance, ExecutiveSummaryWriter(self.llm), self.audit)
        self.service = ProposalService(self.proposals, self.templates, self.requirements,
                                       self.store, self.converter, self.audit,
                                       lambda _: "Acme bid")
        self.template_service = TemplateService(self.templates, self.audit)

    def req(self, text="The vendor shall do x", mandatory=True, status="NOT_ASSESSED") -> Requirement:
        r = replace(make_req(self.project, text, mandatory), compliance_status=status)
        self.requirements.save_changes([r], [], [])
        return r

    def draft(self, req: Requirement, status: DraftStatus, text="Our answer",
              suggested=ComplianceStatus.NOT_ASSESSED) -> DraftResponse:
        v = DraftVersion(uuid4(), uuid4(), text, None, datetime.now(UTC), "m")
        d = DraftResponse(uuid4(), req.id, status, v.id, None, suggested, text=text)
        self.drafts.save(d, replace(v, draft_id=d.id))
        return d

    def summary(self, key, value, edited=None):
        self.summaries.items[(self.project, key)] = SummaryItem(
            self.project, key, value, edited)


# --- 12.1 matrix and dashboard count -------------------------------------------------------------
def test_status_change_is_saved_and_audited():
    env = Env()
    r = env.req()
    env.compliance.set_status(USER.id, env.project, r.id, "PARTIAL")
    assert env.requirements.get(r.id).compliance_status == "PARTIAL"
    e = env.audit.query(AuditFilter(action="COMPLIANCE_STATUS_CHANGED"))[0]
    assert e.actor_id == USER.id and e.details["from"] == "NOT_ASSESSED" and e.details["to"] == "PARTIAL"
    assert e.project_id == str(env.project)


def test_status_change_rejects_unknown_value_and_foreign_requirement():
    env = Env()
    r = env.req()
    with pytest.raises(InvalidStatus):
        env.compliance.set_status(USER.id, env.project, r.id, "MAYBE")
    with pytest.raises(RequirementNotFound):
        env.compliance.set_status(USER.id, uuid4(), r.id, "COMPLIANT")
    assert env.requirements.get(r.id).compliance_status == "NOT_ASSESSED"
    assert env.audit.query(AuditFilter(action="COMPLIANCE_STATUS_CHANGED")) == []


def test_matrix_shows_suggestion_and_approved_response_only():
    env = Env()
    a, b = env.req("a"), env.req("b")
    env.draft(a, DraftStatus.APPROVED, "approved text", ComplianceStatus.COMPLIANT)
    env.draft(b, DraftStatus.DRAFT, "draft text", ComplianceStatus.PARTIAL)
    rows = {r.requirement_text: r for r in env.compliance.matrix(env.project)}
    assert rows["a"].response == "approved text" and rows["a"].suggested_compliance == "COMPLIANT"
    assert rows["b"].response == "" and rows["b"].response_status == "DRAFT"
    assert rows["a"].compliance_status == rows["b"].compliance_status == "NOT_ASSESSED"
    assert rows["a"].draft_id == str(env.drafts.get_for_requirement(a.id).id)
    assert env.compliance.matrix(env.project)[0].draft_id != ""
    assert env.req("c") and [r for r in env.compliance.matrix(env.project) if r.requirement_text == "c"][0].draft_id == ""


# --- 12.2 Property 20 ----------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 20: Compliance matrix mirrors the Requirements
@given(st.lists(st.tuples(st.text(min_size=1, max_size=20), st.booleans(),
                          st.sampled_from(STATUSES)), max_size=15))
def test_matrix_mirrors_the_requirements(specs):
    env = Env()
    reqs = [env.req(t, m) for t, m, _ in specs]
    rows = env.compliance.matrix(env.project)
    assert sorted(r.requirement_id for r in rows) == sorted(str(r.id) for r in reqs)
    assert all(r.compliance_status == "NOT_ASSESSED" for r in rows)  # new rows (10.2)
    assert env.compliance.dashboard_count(env.project) == sum(m for _, m, _ in specs)
    for r, (_, _, status) in zip(reqs, specs):
        env.compliance.set_status(USER.id, env.project, r.id, status)
    rows = env.compliance.matrix(env.project)
    assert len(rows) == len(specs)
    assert env.compliance.dashboard_count(env.project) == sum(
        1 for _, m, s in specs if m and s != "COMPLIANT")
    assert count_mandatory_not_compliant(rows) == env.compliance.dashboard_count(env.project)


# --- 12.3 / 12.4 XLSX export and Property 21 -----------------------------------------------------
_TEXT = st.text(alphabet=st.characters(blacklist_categories=("Cs", "Cc", "Cn")) | st.just("\n"),
                max_size=40)
_ROWS = st.lists(st.builds(
    MatrixRow, st.uuids().map(str), _TEXT, st.sampled_from([t.value for t in RequirementType]),
    st.booleans(), st.sampled_from(STATUSES), st.sampled_from(STATUSES),
    st.sampled_from(["", "DRAFT", "APPROVED", "FAILED"]), _TEXT), max_size=12)


# Feature: rfp-analysis-proposal-platform, Property 21: Matrix export round trip
@given(_ROWS)
def test_matrix_export_round_trip(rows):
    assert read_matrix_xlsx(export_matrix_xlsx(rows)) == rows


def test_export_never_writes_a_formula_and_drops_control_characters():
    row = MatrixRow("1", "=1+1", "functional", True, "COMPLIANT", response="a\x00b\x1fc")
    data = export_matrix_xlsx([row])
    ws = load_workbook(io.BytesIO(data)).active
    assert ws["B2"].data_type != "f" and ws["B2"].value == "=1+1"
    assert read_matrix_xlsx(data)[0].response == "abc"


def test_reader_rejects_a_foreign_workbook():
    from openpyxl import Workbook
    wb = Workbook()
    wb.active.title = "Compliance matrix"
    wb.active.append(["nope"])
    out = io.BytesIO()
    wb.save(out)
    with pytest.raises(ValueError):
        read_matrix_xlsx(out.getvalue())


# --- 12.5 assembler and templates ----------------------------------------------------------------
def test_assembly_has_the_five_sections_in_default_order():
    env = Env()
    env.req()
    p = env.assembler.assemble(USER.id, env.project)
    assert [s["key"] for s in p.sections] == list(SECTION_KEYS)
    assert env.proposals.get(p.id) == p
    assert env.audit.query(AuditFilter(action="PROPOSAL_ASSEMBLED"))[0].details["pending"] == 1


def test_only_approved_drafts_are_included_and_the_rest_listed_pending():
    env = Env()
    ok, review, none_, failed = (env.req(t) for t in ("ok", "review", "none", "failed"))
    env.draft(ok, DraftStatus.APPROVED, "approved text")
    env.draft(review, DraftStatus.IN_REVIEW, "in review text")
    env.drafts.save(DraftResponse(uuid4(), failed.id, DraftStatus.FAILED, None, None), None)
    p = env.assembler.assemble(USER.id, env.project)
    resp = next(s for s in p.sections if s["key"] == "responses")["responses"]
    assert [r["text"] for r in resp] == ["approved text"]
    assert sorted(p.pending_requirement_ids) == sorted(str(r.id) for r in (review, none_, failed))
    assert "in review text" not in str(p.sections)


def test_template_applies_order_style_and_standard_content():
    env = Env()
    env.req()
    t = env.template_service.save(USERS[Role.ADMIN].id, "Corporate",
                                  ["compliance_matrix", "executive_summary"], "formal",
                                  {"proposed_solution": "Boilerplate about our company."})
    p = env.assembler.assemble(USER.id, env.project, t.id)
    assert [s["key"] for s in p.sections] == [
        "compliance_matrix", "executive_summary", "customer_need", "proposed_solution",
        "responses"]
    sol = next(s for s in p.sections if s["key"] == "proposed_solution")
    assert sol["standard_content"] == "Boilerplate about our company."
    docx = Document(io.BytesIO(render_docx(p, t.style_ref)))
    assert docx.styles["Normal"].font.name == "Times New Roman"
    assert "Boilerplate about our company." in [x.text for x in docx.paragraphs]
    assert env.audit.query(AuditFilter(action="TEMPLATE_SAVED"))


def test_unknown_template_and_invalid_template_values():
    env = Env()
    with pytest.raises(TemplateNotFound):
        env.assembler.assemble(USER.id, env.project, uuid4())
    for bad in (dict(name=" ", order=[]), dict(name="n", order=["intro"]),
                dict(name="n", order=["responses", "responses"]),
                dict(name="n", order=[], style_ref="comic"),
                dict(name="n", order=[], standard_content={"intro": "x"})):
        with pytest.raises(InvalidTemplate):
            validate_template(bad["name"], bad["order"], bad.get("style_ref"),
                              bad.get("standard_content", {}))
    with pytest.raises(TemplateNotFound):
        env.template_service.save(USER.id, "n", [], None, {}, uuid4())


# --- 12.6 Property 22 ----------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 22: Proposal includes exactly the approved responses
@given(st.lists(st.sampled_from([None, *DraftStatus]), max_size=12))
def test_proposal_includes_exactly_the_approved_responses(statuses):
    env = Env()
    approved, others = {}, []
    for i, status in enumerate(statuses):
        r = env.req(f"requirement {i}")
        if status is None:
            others.append(r)
        elif status is DraftStatus.FAILED:
            env.drafts.save(DraftResponse(uuid4(), r.id, status, None, None), None)
            others.append(r)
        else:
            env.draft(r, status, f"text {i}")
            (approved.__setitem__(str(r.id), f"text {i}") if status is DraftStatus.APPROVED
             else others.append(r))
    p = env.assembler.assemble(USER.id, env.project)
    assert [s["key"] for s in p.sections] == list(SECTION_KEYS)
    included = {x["requirement_id"]: x["text"]
                for x in next(s for s in p.sections if s["key"] == "responses")["responses"]}
    assert included == approved
    assert sorted(p.pending_requirement_ids) == sorted(str(r.id) for r in others)


# --- 12.7 Property 23 ----------------------------------------------------------------------------
# Feature: rfp-analysis-proposal-platform, Property 23: Template section order is applied
@given(st.lists(st.sampled_from(SECTION_KEYS), unique=True, max_size=5).flatmap(st.permutations))
def test_template_section_order_is_applied(order):
    env = Env()
    env.req()
    t = env.template_service.save(USERS[Role.ADMIN].id, "T", list(order), None, {})
    keys = [s["key"] for s in env.assembler.assemble(USER.id, env.project, t.id).sections]
    assert keys[:len(order)] == list(order)
    assert sorted(keys) == sorted(SECTION_KEYS) and len(keys) == 5
    assert keys[len(order):] == [k for k in SECTION_KEYS if k not in order]
    assert section_order(Template(uuid4(), "T", tuple(order))) == keys


# --- 12.8 executive summary ----------------------------------------------------------------------
def test_executive_summary_uses_rfp_summary_and_approved_drafts_only():
    env = Env()
    ok, rej = env.req("approved req"), env.req("rejected req")
    env.draft(ok, DraftStatus.APPROVED, "APPROVED-ANSWER")
    env.draft(rej, DraftStatus.REJECTED, "REJECTED-ANSWER")
    env.summary("objective", "generated objective", edited="EDITED-OBJECTIVE")
    env.summary("scope", "the scope")
    env.summary("contract_terms", NOT_FOUND)
    p = env.assembler.assemble(USER.id, env.project)
    prompt = env.llm.calls[0]["prompt"]
    assert "APPROVED-ANSWER" in prompt and "EDITED-OBJECTIVE" in prompt and "the scope" in prompt
    assert "REJECTED-ANSWER" not in prompt and "generated objective" not in prompt
    assert NOT_FOUND not in prompt
    es = p.sections[0]
    assert es["text"] == "EXEC SUMMARY TEXT" and es["note"] == ""
    need = next(s for s in p.sections if s["key"] == "customer_need")["text"]
    assert "EDITED-OBJECTIVE" in need and "the scope" in need


def test_no_llm_call_without_summary_or_approved_drafts_and_failure_is_noted():
    env = Env()
    env.req()
    p = env.assembler.assemble(USER.id, env.project)
    assert env.llm.calls == [] and p.sections[0]["note"] == NOTHING_TO_SUMMARISE

    def boom(_):
        raise ProviderError("down")
    env = Env(llm=FakeLLMProvider(boom))
    env.summary("objective", "o")
    p = env.assembler.assemble(USER.id, env.project)
    assert p.sections[0]["text"] == "" and p.sections[0]["note"] == SUMMARY_FAILED
    assert env.proposals.get(p.id) is not None


def test_regenerate_replaces_only_the_executive_summary_and_failure_keeps_it():
    texts = iter(["first", "second"])
    env = Env(llm=FakeLLMProvider(lambda p: next(texts)))
    env.summary("objective", "o")
    p = env.assembler.assemble(USER.id, env.project)
    again = env.assembler.regenerate_executive_summary(USER.id, p.id)
    assert again.sections[0]["text"] == "second" and again.sections[1:] == p.sections[1:]
    assert env.proposals.get(p.id) == again
    assert env.audit.query(AuditFilter(action="EXECUTIVE_SUMMARY_GENERATED"))
    env.llm._responder = lambda _: (_ for _ in ()).throw(ProviderError("down"))
    with pytest.raises(ProviderError):
        env.assembler.regenerate_executive_summary(USER.id, p.id)
    assert env.proposals.get(p.id) == again


# --- 12.8 export ---------------------------------------------------------------------------------
def _paragraph_texts(data: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(data)).paragraphs]


def test_export_needs_confirmation_when_requirements_are_pending():
    env = Env()
    ok, pending = env.req("approved req"), env.req("pending req")
    env.draft(ok, DraftStatus.APPROVED, "the approved answer")
    p = env.assembler.assemble(USER.id, env.project)
    with pytest.raises(PendingConfirmationRequired) as exc:
        env.service.export(USER.id, p.id, "docx")
    assert exc.value.pending == [(str(pending.id), "pending req")]
    assert env.store.objects == {}
    f = env.service.export(USER.id, p.id, "docx", confirm_pending=True)
    assert "the approved answer" in _paragraph_texts(f.data)
    assert env.store.objects[f.key] == f.data and f.key.endswith(".docx")
    e = env.audit.query(AuditFilter(action="PROPOSAL_EXPORTED"))[0]
    assert e.details["format"] == "docx" and e.details["pending"] == 1
    assert e.details["confirmed_pending"] is True and e.project_id == str(env.project)


def test_export_without_pending_needs_no_confirmation_and_pdf_uses_the_converter():
    env = Env()
    env.draft(env.req("only"), DraftStatus.APPROVED, "answer")
    p = env.assembler.assemble(USER.id, env.project)
    docx = env.service.export(USER.id, p.id, "docx")
    pdf = env.service.export(USER.id, p.id, "pdf")
    assert docx.data[:2] == b"PK" and pdf.data == b"%PDF-fake" and pdf.content_type == "application/pdf"
    assert env.converter.inputs and env.converter.inputs[0][:2] == b"PK"
    assert env.store.objects[pdf.key] == b"%PDF-fake"


def test_docx_lists_sections_in_order_with_matrix_table():
    env = Env()
    env.draft(env.req("Need A"), DraftStatus.APPROVED, "Answer A")
    p = env.assembler.assemble(USER.id, env.project)
    doc = Document(io.BytesIO(render_docx(p, None, "Acme bid")))
    headings = [x.text for x in doc.paragraphs if x.style.name == "Heading 1"]
    assert headings == ["Executive summary", "Understanding of the customer need",
                        "Proposed solution", "Responses to Requirements", "Compliance matrix"]
    assert doc.tables[0].rows[1].cells[0].text == "Need A"


def test_failed_conversion_stores_nothing():
    env = Env(converter=FakePdf(fail=ConverterUnavailable("no soffice")))
    p = env.assembler.assemble(USER.id, env.project)
    with pytest.raises(ConverterUnavailable):
        env.service.export(USER.id, p.id, "pdf")
    assert env.store.objects == {} and not env.audit.query(AuditFilter(action="PROPOSAL_EXPORTED"))


# --- PDF converter (fake runner; the real conversion is not run here) ----------------------------
def test_libreoffice_converter_builds_the_headless_command_and_reads_the_pdf():
    seen = {}

    def runner(cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        outdir = cmd[cmd.index("--outdir") + 1]
        open(f"{outdir}/proposal.pdf", "wb").write(b"%PDF-out")
        return subprocess.CompletedProcess(cmd, 0)
    out = LibreOfficeConverter("soffice", 5, runner).convert(b"docx-bytes")
    cmd = seen["cmd"]
    assert out == b"%PDF-out" and cmd[0] == "soffice" and "--headless" in cmd
    assert cmd[cmd.index("--convert-to") + 1] == "pdf"
    assert any(a.startswith("-env:UserInstallation=file://") for a in cmd)
    assert seen["kw"]["timeout"] == 5


def test_libreoffice_converter_errors():
    def missing(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    def failing(cmd, **kw):
        return subprocess.CompletedProcess(cmd, 1)

    def slow(cmd, **kw):
        raise subprocess.TimeoutExpired(cmd, 1)
    with pytest.raises(ConverterUnavailable):
        LibreOfficeConverter(runner=missing).convert(b"x")
    with pytest.raises(ConversionFailed):
        LibreOfficeConverter(runner=failing).convert(b"x")
    with pytest.raises(ConversionFailed):
        LibreOfficeConverter(runner=slow).convert(b"x")


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is not installed")
def test_real_libreoffice_conversion():
    env = Env()
    env.draft(env.req("Need"), DraftStatus.APPROVED, "Answer")
    p = env.assembler.assemble(USER.id, env.project)
    assert LibreOfficeConverter().convert(render_docx(p)).startswith(b"%PDF")


# --- API -----------------------------------------------------------------------------------------
class ProposalApi(ApiEnv):
    def __init__(self, converter=None):
        super().__init__()
        self.p = Env(converter=converter)
        self.p.requirements, self.p.drafts = self.requirements, self.drafts
        self.p.audit, self.p.project = self.audit, self.project
        self.p.compliance = ComplianceService(self.requirements, self.drafts, self.audit)
        self.p.assembler = ProposalAssembler(
            self.requirements, self.drafts, self.p.summaries, self.p.templates, self.p.proposals,
            self.p.compliance, ExecutiveSummaryWriter(self.p.llm), self.audit)
        self.p.service = ProposalService(self.p.proposals, self.p.templates, self.requirements,
                                         self.p.store, self.p.converter, self.audit)
        self.p.template_service = TemplateService(self.p.templates, self.audit)
        s = self.client.app.state
        s.compliance_service, s.proposal_assembler = self.p.compliance, self.p.assembler
        s.proposal_service, s.template_service = self.p.service, self.p.template_service

    def call(self, method, path, body=None, role=Role.CONSULTANT):
        return self.client.request(method, path, json=body,
                                   headers={"Authorization": f"Bearer tok-{USERS[role].id}"})


def test_api_matrix_status_dashboard_and_xlsx():
    env = ProposalApi()
    a, b = env.req("a req"), env.req("b req")
    m = env.call("GET", f"/projects/{env.project}/matrix").json()
    assert len(m["rows"]) == 2 and m["non_compliant_mandatory_count"] == 2
    r = env.call("PUT", f"/projects/{env.project}/requirements/{a.id}/compliance",
                 {"status": "COMPLIANT"})
    assert r.status_code == 200 and r.json()["non_compliant_mandatory_count"] == 1
    assert env.call("PUT", f"/projects/{env.project}/requirements/{a.id}/compliance",
                    {"status": "NOPE"}).status_code == 422
    assert env.call("PUT", f"/projects/{env.project}/requirements/{uuid4()}/compliance",
                    {"status": "COMPLIANT"}).status_code == 404
    d = env.call("GET", f"/projects/{env.project}/dashboard").json()
    assert d == {"requirements_total": 2, "non_compliant_mandatory_count": 1}
    x = env.call("GET", f"/projects/{env.project}/matrix.xlsx")
    assert x.status_code == 200 and x.headers["content-type"].startswith("application/vnd.openxml")
    assert {r.requirement_text: r.compliance_status for r in read_matrix_xlsx(x.content)} == {
        "a req": "COMPLIANT", "b req": "NOT_ASSESSED"}


def test_api_templates_are_admin_only_to_change():
    env = ProposalApi()
    body = {"name": "T", "section_order": ["responses"], "style_ref": "compact",
            "standard_content": {"responses": "Intro"}}
    assert env.call("POST", "/templates", body).status_code == 403
    r = env.call("POST", "/templates", body, Role.ADMIN)
    assert r.status_code == 201
    tid = r.json()["id"]
    assert env.call("PUT", f"/templates/{tid}", {**body, "name": "T2"}, Role.ADMIN).json()["name"] == "T2"
    assert env.call("PUT", f"/templates/{uuid4()}", body, Role.ADMIN).status_code == 404
    assert env.call("POST", "/templates", {**body, "section_order": ["x"]}, Role.ADMIN).status_code == 422
    assert [t["name"] for t in env.call("GET", "/templates").json()] == ["T2"]


def test_api_assemble_export_confirmation_and_errors():
    env = ProposalApi()
    ok, pending = env.req("ok req"), env.req("pending req")
    env.p.draft(ok, DraftStatus.APPROVED, "approved answer")
    pr = env.call("POST", f"/projects/{env.project}/proposal", {})
    assert pr.status_code == 201 and pr.json()["pending_requirement_ids"] == [str(pending.id)]
    pid = pr.json()["id"]
    assert env.call("GET", f"/proposals/{pid}").status_code == 200
    first = env.call("POST", f"/proposals/{pid}/export", {"format": "docx"})
    assert first.status_code == 409
    detail = first.json()["detail"]
    assert detail["requires_confirmation"] and detail["pending"][0]["text"] == "pending req"
    done = env.call("POST", f"/proposals/{pid}/export", {"format": "docx", "confirm_pending": True})
    assert done.status_code == 200 and done.content[:2] == b"PK"
    pdf = env.call("POST", f"/proposals/{pid}/export", {"format": "pdf", "confirm_pending": True})
    assert pdf.status_code == 200 and pdf.content == b"%PDF-fake"
    assert env.call("POST", f"/proposals/{pid}/export", {"format": "odt"}).status_code == 422
    assert env.call("GET", f"/proposals/{uuid4()}").status_code == 404
    assert env.call("POST", f"/projects/{env.project}/proposal",
                    {"template_id": str(uuid4())}).status_code == 404
    assert env.call("POST", f"/proposals/{pid}/executive-summary").status_code == 200


def test_api_pdf_without_libreoffice_is_503_and_non_members_are_denied():
    env = ProposalApi(converter=FakePdf(fail=ConverterUnavailable("LibreOffice is not installed")))
    env.p.draft(env.req("r"), DraftStatus.APPROVED, "a")
    pid = env.call("POST", f"/projects/{env.project}/proposal", {}).json()["id"]
    r = env.call("POST", f"/proposals/{pid}/export", {"format": "pdf"})
    assert r.status_code == 503
    env.members.add_member(env.project, USERS[Role.REVIEWER].id)
    for method, path in (("GET", f"/projects/{env.project}/matrix"),
                         ("GET", f"/projects/{env.project}/matrix.xlsx"),
                         ("POST", f"/projects/{env.project}/proposal"),
                         ("GET", f"/proposals/{pid}"),
                         ("POST", f"/proposals/{pid}/export")):
        assert env.call(method, path, {} if method == "POST" else None).status_code == 403
    assert env.audit.query(AuditFilter(action="ACCESS_DENIED"))
