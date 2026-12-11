"""RFP parsing (tasks 4.1 to 4.3): format handlers, OCR fallback, outline, parse job, outline route,
and Property 3. Document AI is replaced by FakePdfExtractor; no Google Cloud call is made."""
import io
import string
from types import SimpleNamespace
from uuid import UUID, uuid4

import docx
import openpyxl
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, strategies as st

from app.config import ConfigurationError, Settings
from app.infrastructure.documentai import DocumentAIPdfExtractor, FakePdfExtractor, LazyPdfExtractor
from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.object_store import InMemoryObjectStore
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.repositories import (
    InMemoryAuditRepository, InMemoryProjectRepository, InMemorySectionRepository,
    InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditService
from app.services.jobs import InMemoryJobRepository, JobService, JobStatus
from app.services.parse_job import RfpParseHandler
from app.services.projects import PARSE_JOB, ProjectService
from app.services.rfp_parser import (
    BlockKind, NoReadableContent, PdfBlock, PdfPage, RFPParser, StoredFile, build_outline,
)
from app.services.uploads import CorruptFile, EncryptedFile, FileFormat
from tests.unit.test_projects_upload import DOCX as EMPTY_DOCX_PACKAGE, PDF, zipped

H, P, L, T = BlockKind.HEADING, BlockKind.PARAGRAPH, BlockKind.LIST_ITEM, BlockKind.TABLE


def make_docx(items) -> bytes:
    """items: ("h", level, text) | ("p", text) | ("l", text) | ("t", rows) | ("br",)"""
    d = docx.Document()
    for it in items:
        if it[0] == "h":
            d.add_heading(it[2], level=it[1])
        elif it[0] == "p":
            d.add_paragraph(it[1])
        elif it[0] == "l":
            d.add_paragraph(it[1], style="List Bullet")
        elif it[0] == "t":
            table = d.add_table(rows=len(it[1]), cols=len(it[1][0]))
            for r, row in enumerate(it[1]):
                for c, v in enumerate(row):
                    table.cell(r, c).text = v
        elif it[0] == "br":
            d.add_page_break()
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def make_xlsx(sheets: dict[str, list[list]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def page(n, *blocks):
    return PdfPage(n, [b if isinstance(b, PdfBlock) else PdfBlock(b) for b in blocks])


def parse(name, data, extractor=None):
    return RFPParser(extractor or FakePdfExtractor([])).parse(StoredFile(name, data))


# --- DOCX ---------------------------------------------------------------------------------------


def test_docx_extracts_headings_lists_tables_and_text():
    data = make_docx([
        ("h", 1, "Scope"), ("p", "We need a portal."), ("l", "Single sign-on"),
        ("t", [["Item", "Qty"], ["Seats", "50"]]),
        ("h", 2, "Security"), ("p", "Encrypt data."),
    ])
    doc = parse("rfp.docx", data)
    assert doc.format is FileFormat.DOCX
    assert [(b.kind, b.text) for b in doc.blocks] == [
        (H, "Scope"), (P, "We need a portal."), (L, "Single sign-on"),
        (T, "Item | Qty\nSeats | 50"), (H, "Security"), (P, "Encrypt data."),
    ]
    sections = build_outline(doc, uuid4())
    assert [s.title for s in sections] == ["Scope", "Security"]
    assert sections[1].parent_id == sections[0].id
    assert "Single sign-on" in sections[0].text and "Seats | 50" in sections[0].text


def test_docx_page_numbers_follow_page_breaks_and_text_before_first_heading_is_kept():
    data = make_docx([("p", "Cover note"), ("h", 1, "A"), ("br",), ("h", 1, "B")])
    sections = build_outline(parse("a.docx", data), uuid4())
    assert [(s.title, s.page_or_sheet) for s in sections] == [
        ("Preamble", "Page 1"), ("A", "Page 1"), ("B", "Page 2")]
    assert sections[0].text == "Cover note" and sections[0].parent_id is None


def test_docx_without_headings_becomes_one_section_named_after_the_file():
    sections = build_outline(parse("plain.docx", make_docx([("p", "one"), ("p", "two")])), uuid4())
    assert [(s.title, s.text) for s in sections] == [("plain.docx", "one\ntwo")]


def test_docx_that_is_not_a_word_document_is_corrupt():
    with pytest.raises(CorruptFile):
        parse("a.docx", EMPTY_DOCX_PACKAGE)


# --- XLSX ---------------------------------------------------------------------------------------


def test_xlsx_sheets_become_sections_with_header_row_and_table():
    data = make_xlsx({"Pricing": [["Item", "Cost"], ["Seat", 10], [None, None]], "Empty": []})
    doc = parse("b.xlsx", data)
    assert doc.format is FileFormat.XLSX
    sections = build_outline(doc, uuid4())
    assert [(s.title, s.page_or_sheet) for s in sections] == [
        ("Pricing", "Sheet: Pricing"), ("Empty", "Sheet: Empty")]
    assert sections[0].text == "Item | Cost\nSeat | 10"
    assert sections[1].text == ""


def test_xlsx_with_a_broken_workbook_is_corrupt():
    with pytest.raises(CorruptFile):
        parse("b.xlsx", zipped(["[Content_Types].xml", "xl/workbook.xml"]))


# --- PDF and OCR --------------------------------------------------------------------------------


def test_pdf_headings_from_numbering_font_size_and_extractor_types():
    ex = FakePdfExtractor([
        page(1,
             PdfBlock("Request for Proposal", font_size=24),
             PdfBlock("1. Introduction", font_size=12),
             PdfBlock("This RFP covers a portal for the whole company and its partners.", font_size=12),
             PdfBlock("1.1 Background", font_size=12),
             PdfBlock("- first point", font_size=12),
             PdfBlock("Cost | Qty", BlockKind.TABLE)),
        page(2,
             PdfBlock("Mandatory items", H, level=2),
             PdfBlock("The vendor shall comply with every item listed in this document.", font_size=12)),
    ])
    doc = parse("rfp.pdf", PDF, ex)
    assert [(b.kind, b.text, b.location) for b in doc.blocks] == [
        (H, "Request for Proposal", "Page 1"), (H, "1. Introduction", "Page 1"),
        (P, "This RFP covers a portal for the whole company and its partners.", "Page 1"),
        (H, "1.1 Background", "Page 1"), (L, "- first point", "Page 1"),
        (T, "Cost | Qty", "Page 1"), (H, "Mandatory items", "Page 2"),
        (P, "The vendor shall comply with every item listed in this document.", "Page 2"),
    ]
    levels = [b.level for b in doc.blocks if b.kind is H]
    assert levels == [1, 1, 2, 2]
    titles = [(s.title, s.parent_id is None) for s in build_outline(doc, uuid4())]
    assert titles == [("Request for Proposal", True), ("1. Introduction", True),
                      ("1.1 Background", False), ("Mandatory items", False)]


def test_page_without_text_goes_to_ocr_and_its_text_is_used():
    ex = FakePdfExtractor(
        [page(1, "1. Intro"), page(2), page(3, "3. End")],
        ocr_pages={2: page(2, "2. Scanned section", "Scanned body text of the page.")},
    )
    doc = parse("scan.pdf", PDF, ex)
    assert ex.ocr_calls == [[2]]
    assert [b.text for b in doc.blocks] == [
        "1. Intro", "2. Scanned section", "Scanned body text of the page.", "3. End"]
    assert [b.location for b in doc.blocks] == ["Page 1", "Page 2", "Page 2", "Page 3"]
    assert doc.unreadable_pages == []


def test_ocr_is_not_used_when_every_page_has_text():
    ex = FakePdfExtractor([page(1, "1. A"), page(2, "body")])
    parse("a.pdf", PDF, ex)
    assert ex.ocr_calls == []


def test_unreadable_page_is_recorded_and_the_rest_is_parsed():
    ex = FakePdfExtractor([page(1, "1. A"), page(2), page(3), page(4, "2. B")],
                          ocr_pages={3: page(3, "text from OCR")})
    doc = parse("a.pdf", PDF, ex)
    assert doc.unreadable_pages == [2]
    assert [b.text for b in doc.blocks] == ["1. A", "text from OCR", "2. B"]


def test_ocr_failure_records_pages_unreadable_instead_of_failing_the_file():
    ex = FakePdfExtractor([page(1, "1. A"), page(2)], ocr_error=RuntimeError("ocr down"))
    doc = parse("a.pdf", PDF, ex)
    assert doc.unreadable_pages == [2] and [b.text for b in doc.blocks] == ["1. A"]


def test_pdf_with_no_readable_page_fails_with_the_page_list():
    with pytest.raises(NoReadableContent, match="Unreadable pages: 1, 2"):
        parse("a.pdf", PDF, FakePdfExtractor([page(1), page(2)]))


def test_encrypted_and_corrupt_files_raise_upload_errors():
    with pytest.raises(EncryptedFile):
        parse("a.pdf", b"%PDF-1.7\n/Encrypt 5 0 R\n%%EOF")
    with pytest.raises(CorruptFile):
        parse("a.pdf", b"%PDF-1.7\ntruncated")


# --- Document AI adapter against a fake client --------------------------------------------------


def _tb(text, type_="paragraph"):
    return SimpleNamespace(text_block=SimpleNamespace(text=text, type_=type_, blocks=[]),
                           list_block=None, table_block=None, page_span=SimpleNamespace(page_start=1))


class FakeDocAIClient:
    def __init__(self):
        self.requests = []

    def processor_path(self, project, location, pid):
        return f"projects/{project}/locations/{location}/processors/{pid}"

    def process_document(self, request):
        self.requests.append(request)
        if request["name"].endswith("/layout"):
            list_entry = SimpleNamespace(blocks=[_tb("item one")])
            lst = SimpleNamespace(text_block=None, table_block=None,
                                  list_block=SimpleNamespace(list_entries=[list_entry]),
                                  page_span=SimpleNamespace(page_start=1))
            doc = SimpleNamespace(
                pages=[object(), object()],
                document_layout=SimpleNamespace(blocks=[_tb("Title", "heading-1"), _tb("Body"), lst]))
        else:
            text = "0123456789 scanned text"
            seg = SimpleNamespace(start_index=11, end_index=len(text))
            para = SimpleNamespace(layout=SimpleNamespace(text_anchor=SimpleNamespace(text_segments=[seg])))
            doc = SimpleNamespace(text=text, pages=[SimpleNamespace(page_number=2, paragraphs=[para])])
        return SimpleNamespace(document=doc)


def test_document_ai_adapter_maps_layout_and_ocr_responses():
    client = FakeDocAIClient()
    ex = DocumentAIPdfExtractor("proj", "eu", "layout", "ocr", client=client)
    pages = ex.layout(b"x")
    assert [p.number for p in pages] == [1, 2]
    assert [(b.kind, b.text, b.level) for b in pages[0].blocks] == [
        (H, "Title", 1), (P, "Body", 0), (L, "item one", 0)]
    assert pages[1].blocks == []
    ocr = ex.ocr(b"x", [2])
    assert [b.text for b in ocr[2].blocks] == ["scanned text"]
    assert client.requests[1]["process_options"] == {"individual_page_selector": {"pages": [2]}}


def test_lazy_extractor_refuses_to_run_with_placeholder_settings():
    ex = LazyPdfExtractor(Settings(gcp_project_id="p", gcp_region="europe-west4"))
    with pytest.raises(ConfigurationError, match="DOCAI"):
        ex.layout(b"x")


# --- Parse job, status and outline route --------------------------------------------------------


class Env:
    def __init__(self, extractor=None):
        self.users = {r: User(uuid4(), f"{r.value.lower()}@example.com", r.value, r) for r in Role}
        self.repo = InMemoryProjectRepository()
        self.sections = InMemorySectionRepository()
        self.store = InMemoryObjectStore()
        self.queue = FakeJobQueue()
        self.extractor = extractor or FakePdfExtractor([])
        handler = RfpParseHandler(self.repo, self.store, RFPParser(self.extractor), self.sections)
        self.jobs = JobService(InMemoryJobRepository(), self.queue, {PARSE_JOB: handler})
        audit = AuditService(InMemoryAuditRepository())
        app = create_app()
        app.state.audit_service = audit
        app.state.user_repository = InMemoryUserRepository(list(self.users.values()))
        app.state.project_repository = self.repo
        app.state.section_repository = self.sections
        app.state.job_service = self.jobs
        app.state.object_store = self.store
        app.state.project_service = ProjectService(self.repo, self.store, self.jobs, audit)
        app.state.token_verifier = FakeTokenVerifier(
            {f"tok-{u.id}": u.email for u in self.users.values()})
        self.client = TestClient(app)
        self.pid = self.client.post("/projects", json={"name": "P", "customer_name": "C"},
                                    headers=self.h()).json()["id"]

    def h(self, role=Role.CONSULTANT):
        return {"Authorization": f"Bearer tok-{self.users[role].id}"}

    def upload(self, name, data):
        r = self.client.post(f"/projects/{self.pid}/files", files={"file": (name, data)}, headers=self.h())
        assert r.status_code == 202, r.text
        return r.json()

    def outline(self):
        r = self.client.get(f"/projects/{self.pid}/outline", headers=self.h())
        assert r.status_code == 200
        return r.json()


def test_parse_job_stores_outline_and_exposes_status_and_outline():
    env = Env()
    f = env.upload("rfp.docx", make_docx([("h", 1, "Scope"), ("h", 2, "Security"), ("h", 1, "Price")]))
    (before,) = env.outline()
    assert before["parse_status"] == "PENDING" and before["sections"] == []
    env.queue.drain(env.jobs.run)
    job = env.client.get(f"/jobs/{f['parse_job_id']}", headers=env.h()).json()
    assert job["status"] == "COMPLETED"
    (out,) = env.outline()
    assert out["parse_status"] == "PARSED" and out["failure_reason"] is None
    assert [(s["title"], [c["title"] for c in s["children"]]) for s in out["sections"]] == [
        ("Scope", ["Security"]), ("Price", [])]
    assert out["sections"][0]["source_file"] == "rfp.docx"
    assert out["sections"][0]["children"][0]["page_or_sheet"] == "Page 1"
    assert [s["order"] for s in out["sections"]] == [0, 2]


def test_status_is_parsing_while_the_job_runs():
    env = Env()
    seen = []
    real = env.sections.replace_for_file
    env.sections.replace_for_file = lambda fid, secs: (
        seen.append(env.repo.get_file(fid).parse_status), real(fid, secs))
    env.upload("rfp.docx", make_docx([("h", 1, "A")]))
    env.queue.drain(env.jobs.run)
    assert seen == ["PARSING"]


def test_parse_job_reports_unreadable_pages_in_the_outline():
    env = Env(FakePdfExtractor([page(1, "1. A"), page(2)]))
    env.upload("scan.pdf", PDF)
    env.queue.drain(env.jobs.run)
    (out,) = env.outline()
    assert out["parse_status"] == "PARSED" and out["unreadable_pages"] == [2]
    assert [s["title"] for s in out["sections"]] == ["1. A"]


def test_parse_failure_marks_file_failed_and_job_failed_then_resume_succeeds():
    ex = FakePdfExtractor([])
    env = Env(ex)
    f = env.upload("a.pdf", PDF)
    env.queue.drain(env.jobs.run)  # no pages at all: nothing readable
    (out,) = env.outline()
    assert out["parse_status"] == "FAILED" and "No readable text" in out["failure_reason"]
    job = env.jobs.get(UUID(f["parse_job_id"]))
    assert job.status is JobStatus.FAILED
    ex.pages = [page(1, "1. Now readable")]
    assert env.client.post(f"/jobs/{job.id}/resume", headers=env.h()).status_code in (200, 202)
    env.queue.drain(env.jobs.run)
    (out,) = env.outline()
    assert out["parse_status"] == "PARSED" and out["failure_reason"] is None
    assert [s["title"] for s in out["sections"]] == ["1. Now readable"]


def test_unexpected_parser_error_is_recorded_without_leaking_details():
    class Boom(FakePdfExtractor):
        def layout(self, data):
            raise RuntimeError("secret internals")

    env = Env(Boom([]))
    env.upload("a.pdf", PDF)
    env.queue.drain(env.jobs.run)
    (out,) = env.outline()
    assert out["parse_status"] == "FAILED" and out["failure_reason"] == "Parsing failed: RuntimeError"


def test_running_the_parse_item_twice_leaves_one_outline():
    env = Env()
    f = env.upload("rfp.docx", make_docx([("h", 1, "A"), ("h", 1, "B")]))
    handler = env.jobs.handlers[PARSE_JOB]
    payload = env.jobs.get(UUID(f["parse_job_id"])).payload
    handler.process_item(0, payload)
    handler.process_item(0, payload)
    assert [s.title for s in env.sections.list_for_file(UUID(f["id"]))] == ["A", "B"]


def test_each_file_of_a_project_has_its_own_outline():
    env = Env()
    env.upload("a.docx", make_docx([("h", 1, "A1")]))
    env.upload("b.xlsx", make_xlsx({"Sheet1": [["x"]]}))
    env.queue.drain(env.jobs.run)
    got = {o["name"]: [s["title"] for s in o["sections"]] for o in env.outline()}
    assert got == {"a.docx": ["A1"], "b.xlsx": ["Sheet1"]}


def test_outline_requires_login_and_project_membership():
    env = Env()
    url = f"/projects/{env.pid}/outline"
    assert env.client.get(url).status_code == 401
    other = env.users[Role.REVIEWER]
    env.repo.members[UUID(env.pid)] = {env.users[Role.CONSULTANT].id}
    assert env.client.get(url, headers=env.h(Role.REVIEWER)).status_code == 403
    assert env.client.get(f"/projects/{uuid4()}/outline", headers=env.h()).status_code == 404
    assert other.role is Role.REVIEWER


# --- Property 3 ---------------------------------------------------------------------------------

_word = st.text(string.ascii_letters + string.digits + " ", min_size=1, max_size=15)
_headings = st.lists(st.tuples(st.integers(1, 3), _word, st.booleans()), min_size=1, max_size=12)


def _expected_parents(levels):
    parents = []
    for i, lvl in enumerate(levels):
        j = next((k for k in range(i - 1, -1, -1) if levels[k] < lvl), None)
        parents.append(j)
    return parents


# Feature: rfp-analysis-proposal-platform, Property 3: Parsed outline preserves order and records locations
@given(fmt=st.sampled_from(["DOCX", "XLSX", "PDF"]), spec=_headings)
def test_property_3_outline_preserves_order_and_records_locations(fmt, spec):
    titles = [f"H{i} {w.strip() or 'x'}" for i, (_, w, _) in enumerate(spec)]
    levels = [lvl for lvl, _, _ in spec]
    if fmt == "DOCX":
        items = []
        for title, (lvl, _, body) in zip(titles, spec):
            items.append(("h", lvl, title))
            if body:
                items.append(("p", f"body of {title}"))
        name, data, ex = "src.docx", make_docx(items), None
    elif fmt == "XLSX":
        levels = [1] * len(spec)  # every sheet is a top-level section
        name = "src.xlsx"
        data = make_xlsx({t[:31]: [["a", "b"]] for t in titles})
        titles = [t[:31] for t in titles]
        ex = None
    else:
        blocks = []
        for n, (title, (lvl, _, body)) in enumerate(zip(titles, spec), start=1):
            bl = [PdfBlock(title, H, lvl)]
            if body:
                bl.append(PdfBlock(f"body of {title}"))
            blocks.append(PdfPage(n, bl))
        name, data, ex = "src.pdf", PDF, FakePdfExtractor(blocks)
    file_id = uuid4()
    sections = build_outline(parse(name, data, ex), file_id)
    assert [s.title for s in sections] == titles
    assert [s.order for s in sections] == list(range(len(titles)))
    for s, parent in zip(sections, _expected_parents(levels)):
        assert s.parent_id == (None if parent is None else sections[parent].id)
        assert s.source_file == name and s.page_or_sheet.strip()
        assert s.file_id == file_id
