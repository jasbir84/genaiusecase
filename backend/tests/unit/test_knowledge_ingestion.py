"""Knowledge base ingestion (tasks 7.1 to 7.4), Properties 9 and 10.
Embeddings come from FakeEmbeddingProvider and PDF text from FakePdfExtractor: no Google Cloud call."""
import io
import string
from uuid import UUID, uuid4

import docx
import pytest
from fastapi.testclient import TestClient
from hypothesis import given, settings, strategies as st
from pptx import Presentation
from pptx.util import Inches

from app.config import ConfigurationError
from app.infrastructure.documentai import FakePdfExtractor
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.providers.base import ProviderError
from app.infrastructure.providers.fakes import FakeEmbeddingProvider
from app.infrastructure.repositories import (
    InMemoryAuditRepository, InMemoryKnowledgeRepository, InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import AuditFilter, AuditService
from app.services.knowledge import (
    EMBED_BATCH_SIZE, DocCategory, DocMeta, DocStatus, DocumentNotFound, DuplicateDocument,
    IngestionFailed, InvalidCategory, InvalidOperation, InvalidStatus, KnowledgeIngestor,
    chunk_section, chunk_sections,
)
from app.services.knowledge_parser import KbUnsupportedFormat, KnowledgeParser
from app.services.rfp_parser import (
    BlockKind, PdfBlock, PdfPage, RFPParser, Section, StoredFile, build_outline,
)
from app.services.uploads import CorruptFile, EncryptedFile, FileTooLarge, MAX_UPLOAD_BYTES
from tests.unit.test_projects_upload import OLE, PDF, PPTX as EMPTY_PPTX_PACKAGE, zipped
from tests.unit.test_rfp_parsing import make_docx, make_xlsx

CAT = DocCategory.CASE_STUDY


def make_pptx(slides) -> bytes:
    """slides: list of (title, [body paragraphs])"""
    prs = Presentation()
    for title, body in slides:
        slide = prs.slides.add_slide(prs.slide_layouts[5])  # title only
        if title is not None:
            slide.shapes.title.text = title
        if body:
            box = slide.shapes.add_textbox(Inches(1), Inches(2), Inches(5), Inches(3))
            box.text_frame.text = body[0]
            for line in body[1:]:
                box.text_frame.add_paragraph().text = line
    buf = io.BytesIO()
    prs.save(buf)
    return buf.getvalue()


def make_ingestor(pdf_pages=None, embedder=None, repo=None):
    repo = repo or InMemoryKnowledgeRepository()
    embedder = embedder or FakeEmbeddingProvider()
    parser = KnowledgeParser(RFPParser(FakePdfExtractor(pdf_pages or [])))
    return KnowledgeIngestor(repo, parser, embedder), repo, embedder


def md(*paragraphs: str, title="Guide") -> bytes:
    return ("# " + title + "\n\n" + "\n\n".join(paragraphs) + "\n").encode()


def words(n: int, prefix="w") -> str:
    return " ".join(f"{prefix}{i}" for i in range(n))


# --- parsing: five formats ----------------------------------------------------------------------
def parse(name, data, pages=None):
    return KnowledgeParser(RFPParser(FakePdfExtractor(pages or []))).parse(StoredFile(name, data))


def test_markdown_headings_lists_and_locations():
    doc = parse("notes.md", b"intro text\n\n# Top\nsome para\nsecond line\n\n- item\n\n"
                            b"## Sub\n```\n# not a heading\n```\n")
    assert doc.format == "Markdown"
    kinds = [(b.kind, b.text, b.location, b.level) for b in doc.blocks]
    assert kinds[0] == (BlockKind.PARAGRAPH, "intro text", "Top of document", 0)
    assert (BlockKind.HEADING, "Top", "Top", 1) in kinds
    assert (BlockKind.PARAGRAPH, "some para second line", "Top", 0) in kinds
    assert (BlockKind.LIST_ITEM, "- item", "Top", 0) in kinds
    assert (BlockKind.HEADING, "Sub", "Sub", 2) in kinds
    assert (BlockKind.PARAGRAPH, "# not a heading", "Sub", 0) in kinds


def test_pptx_slides_give_titles_text_and_slide_locations():
    doc = parse("deck.pptx", make_pptx([("Overview", ["Line one", "Line two"]), (None, ["Only body"])]))
    assert doc.format == "PPTX"
    sections = build_outline(doc, uuid4())
    assert [(s.title, s.page_or_sheet) for s in sections] == [
        ("Overview", "Slide 1"), ("Slide 2", "Slide 2")]
    assert sections[0].text == "Line one\nLine two" and sections[1].text == "Only body"


def test_docx_xlsx_and_pdf_reuse_the_rfp_parser():
    d = parse("a.docx", make_docx([("h", 1, "Scope"), ("p", "Portal text.")]))
    x = parse("b.xlsx", make_xlsx({"Prices": [["Item", "Cost"], ["Seat", 10]]}))
    p = parse("c.pdf", PDF, [PdfPage(1, [PdfBlock("Hello from the PDF")])])
    assert [str(f.format) for f in (d, x, p)] == ["DOCX", "XLSX", "PDF"]
    assert build_outline(d, uuid4())[0].text == "Portal text."
    assert build_outline(x, uuid4())[0].text == "Item | Cost\nSeat | 10"
    assert "Hello from the PDF" in build_outline(p, uuid4())[0].text


def test_encrypted_and_corrupt_pptx():
    with pytest.raises(EncryptedFile):
        parse("deck.pptx", OLE + b"x")
    with pytest.raises(EncryptedFile):
        parse("deck.pptx", zipped(["[Content_Types].xml", "ppt/presentation.xml"], encrypted=True))
    with pytest.raises(CorruptFile):
        parse("deck.pptx", EMPTY_PPTX_PACKAGE)  # a zip with the right names but no real presentation
    with pytest.raises(CorruptFile):
        parse("deck.pptx", b"PK\x03\x04 not a zip")


def test_unsupported_oversize_and_binary_markdown():
    for name, data in [("a.md", b"\x00\x01binary"), ("a.md", b"\xff\xfe\xfa"), ("a.txt", b"hello"),
                       ("a.png", b"\x89PNG\r\n\x1a\n")]:
        with pytest.raises(KbUnsupportedFormat) as exc:
            parse(name, data)
        assert "PPTX" in str(exc.value) and "Markdown" in str(exc.value)
    with pytest.raises(FileTooLarge):
        parse("big.md", b"a" * (MAX_UPLOAD_BYTES + 1))


# --- chunking -----------------------------------------------------------------------------------
def sec(text: str, title="T", where="Page 1") -> Section:
    return Section(uuid4(), uuid4(), None, title, text, where, 0, "f.md")


def toks(s: str) -> int:
    return len(s.split())


def test_short_section_is_one_passage_and_empty_section_none():
    assert [d.tokens for d in chunk_section(sec("a b c"))] == [3]
    assert chunk_section(sec("")) == []
    assert chunk_section(sec("a", title="T", where="Page 1"))[0].location == "T (Page 1)"
    assert chunk_section(sec("a", title="Sheet", where="Sheet"))[0].location == "Sheet"


def test_long_text_is_packed_to_500_new_tokens_with_50_token_overlap():
    drafts = chunk_section(sec("\n".join(words(200, f"p{i}x") for i in range(7))))  # 1400 words
    new = [d.tokens - d.overlap for d in drafts]
    assert new == [400, 400, 400, 200] or sum(new) == 1400
    assert all(d.tokens <= 550 for d in drafts)
    assert drafts[0].overlap == 0 and all(d.overlap == 50 for d in drafts[1:])
    first, second = drafts[0].text.split(), drafts[1].text.split()
    assert second[:50] == first[-50:]


def test_final_chunk_under_300_is_merged_when_it_fits():
    # 250 + 200 new tokens = one chunk; 500 + 100 stays two (merge would exceed 500)
    assert len(chunk_section(sec(words(250, "a") + "\n" + words(200, "b")))) == 1
    two = chunk_section(sec(words(500, "a") + "\n" + words(100, "b")))
    assert [d.tokens - d.overlap for d in two] == [500, 100]


def test_a_long_paragraph_is_split_at_sentence_ends_then_at_500_words():
    sentences = " ".join(words(120, f"s{i}") + "." for i in range(10))  # 1200 words, 10 sentences
    drafts = chunk_section(sec(sentences))
    assert all(d.tokens - d.overlap <= 500 for d in drafts) and len(drafts) >= 3
    assert drafts[0].text.split()[-1].endswith(".")  # cut at a sentence end
    blob = chunk_section(sec(words(1300)))
    assert [d.tokens - d.overlap for d in blob] == [500, 500, 300]


_para = st.lists(st.text(string.ascii_lowercase, min_size=1, max_size=6), min_size=1, max_size=700)


@settings(deadline=None)
@given(paragraphs=st.lists(_para, min_size=1, max_size=6))
def test_chunking_covers_the_text_bounds_passages_and_overlaps_50_tokens(paragraphs):
    text = "\n".join(" ".join(p) for p in paragraphs)
    drafts = chunk_section(sec(text))
    covered, previous = [], []
    for d in drafts:
        w = d.text.split()
        assert len(w) == d.tokens <= 550 and d.tokens - d.overlap <= 500
        if previous:
            assert d.overlap == min(50, len(previous)) and w[:d.overlap] == previous[-d.overlap:]
        else:
            assert d.overlap == 0
        covered += w[d.overlap:]
        previous = w
    assert covered == text.split()


# --- ingestion ----------------------------------------------------------------------------------
def test_ingest_stores_document_passages_and_embeddings():
    ingestor, repo, embedder = make_ingestor()
    result = ingestor.ingest(
        StoredFile("guide.md", md("First para.", "Second para.")), "case_study",
        DocMeta(industry=" Finance ", technology="", owner="Ann", effective_date=None))
    doc = result.document
    assert not result.duplicate and doc.status is DocStatus.ACTIVE and doc.version == 1
    assert (doc.category, doc.industry, doc.technology, doc.owner) == (CAT, "Finance", None, "Ann")
    passages = repo.passages_for(doc.id)
    assert len(passages) == 1 and passages[0].location == "Guide"
    assert "First para." in passages[0].text
    assert len(passages[0].embedding) == 768
    assert embedder.calls == [[passages[0].text]]


def test_embeddings_are_requested_in_batches_of_64():
    ingestor, repo, embedder = make_ingestor()
    sections = "\n\n".join(f"# S{i}\n\ntext {i}" for i in range(130))
    result = ingestor.ingest(StoredFile("many.md", sections.encode()), CAT)
    assert len(repo.passages_for(result.document.id)) == 130
    assert [len(c) for c in embedder.calls] == [EMBED_BATCH_SIZE, EMBED_BATCH_SIZE, 2]


def test_embed_task_is_document():
    class Spy(FakeEmbeddingProvider):
        tasks = []

        def embed(self, texts, task="document"):
            self.tasks.append(task)
            return super().embed(texts, task)

    ingestor, _, spy = make_ingestor(embedder=Spy())
    ingestor.ingest(StoredFile("a.md", md("x")), CAT)
    assert spy.tasks == ["document"]


def test_identical_content_is_skipped_and_keeps_the_first_metadata():
    ingestor, repo, embedder = make_ingestor()
    first = ingestor.ingest(StoredFile("a.md", md("same")), CAT, DocMeta(industry="Bank"))
    again = ingestor.ingest(StoredFile("copy.md", md("same")), "past_proposal", DocMeta(industry="Retail"))
    assert again.duplicate and again.document.id == first.document.id
    assert again.document.industry == "Bank" and again.document.category is CAT
    assert len(repo.documents) == 1 and len(embedder.calls) == 1


def test_category_is_required_and_must_be_valid():
    ingestor, repo, _ = make_ingestor()
    for bad in (None, "", "nonsense"):
        with pytest.raises(InvalidCategory):
            ingestor.ingest(StoredFile("a.md", md("x")), bad)
    assert repo.documents == {}


def test_oversize_file_is_rejected_without_a_record():
    ingestor, repo, _ = make_ingestor()
    with pytest.raises(FileTooLarge):
        ingestor.ingest(StoredFile("big.md", b"a" * (MAX_UPLOAD_BYTES + 1)), CAT)
    assert repo.documents == {}


def test_embedding_failure_records_a_failed_document_and_a_later_retry_works():
    class Flaky(FakeEmbeddingProvider):
        broken = True

        def embed(self, texts, task="document"):
            if self.broken:
                raise ProviderError("quota")
            return super().embed(texts, task)

    embedder = Flaky()
    ingestor, repo, _ = make_ingestor(embedder=embedder)
    failed = ingestor.ingest(StoredFile("a.md", md("x")), CAT).document
    assert failed.status is DocStatus.FAILED and failed.failure_reason
    assert "quota" not in failed.failure_reason
    assert repo.passages_for(failed.id) == []
    embedder.broken = False
    ok = ingestor.ingest(StoredFile("a.md", md("x")), CAT)
    assert not ok.duplicate and ok.document.status is DocStatus.ACTIVE
    assert len(repo.documents) == 2


@pytest.mark.parametrize("name,data,reason", [
    ("deck.pptx", OLE, "password-protected"),
    ("a.zip", zipped(["a.txt"]), "Unsupported file format"),
    ("a.pptx", EMPTY_PPTX_PACKAGE, "corrupted"),
    ("a.txt", b"plain", "Unsupported file format"),
    ("empty.md", b"   \n", "No readable text"),
])
def test_unreadable_file_records_a_failed_document(name, data, reason):
    ingestor, repo, _ = make_ingestor()
    doc = ingestor.ingest(StoredFile(name, data), CAT).document
    assert doc.status is DocStatus.FAILED and reason in doc.failure_reason
    assert repo.get(doc.id) == doc and repo.passages_for(doc.id) == []


def test_unexpected_error_is_recorded_by_type_only():
    class Boom(FakeEmbeddingProvider):
        def embed(self, texts, task="document"):
            raise RuntimeError("secret detail")

    doc = make_ingestor(embedder=Boom())[0].ingest(StoredFile("a.md", md("x")), CAT).document
    assert doc.failure_reason == "Ingestion failed: RuntimeError"


def test_wrong_embedding_dimension_is_a_configuration_error():
    ingestor, repo, _ = make_ingestor(embedder=FakeEmbeddingProvider(dimensions=16))
    with pytest.raises(ConfigurationError):
        ingestor.ingest(StoredFile("a.md", md("x")), CAT)
    assert repo.documents == {}

    class Lying(FakeEmbeddingProvider):
        def embed(self, texts, task="document"):
            return [[0.0] * 3 for _ in texts]

    with pytest.raises(ConfigurationError):
        make_ingestor(embedder=Lying())[0].ingest(StoredFile("a.md", md("x")), CAT)


def test_pdf_ingest_reports_unreadable_pages():
    pages = [PdfPage(1, [PdfBlock("Readable text")]), PdfPage(2, [])]
    result = make_ingestor(pdf_pages=pages)[0].ingest(StoredFile("a.pdf", PDF), CAT)
    assert result.unreadable_pages == [2] and result.document.status is DocStatus.ACTIVE


# --- Property 9 ---------------------------------------------------------------------------------
_word = st.text(string.ascii_lowercase, min_size=1, max_size=8)
_paragraph = st.lists(_word, min_size=1, max_size=30).map(" ".join)
_meta = st.builds(
    DocMeta, industry=st.none() | _word, technology=st.none() | _word, owner=st.none() | _word)


# Feature: rfp-analysis-proposal-platform, Property 9: Ingesting identical content is idempotent
@settings(max_examples=100, deadline=None)
@given(paragraphs=st.lists(_paragraph, min_size=1, max_size=6), as_docx=st.booleans(),
       metas=st.lists(_meta, min_size=2, max_size=5),
       cats=st.lists(st.sampled_from(list(DocCategory)), min_size=5, max_size=5))
def test_property_9_ingesting_identical_content_is_idempotent(paragraphs, as_docx, metas, cats):
    if as_docx:
        name, data = "doc.docx", make_docx([("h", 1, "Title")] + [("p", p) for p in paragraphs])
    else:
        name, data = "doc.md", md(*paragraphs)
    ingestor, repo, embedder = make_ingestor()
    first = ingestor.ingest(StoredFile(name, data), cats[0], metas[0])
    count = len(repo.passages_for(first.document.id))
    assert not first.duplicate and count >= 1
    for meta, cat in zip(metas[1:], cats[1:]):
        again = ingestor.ingest(StoredFile(f"other-{name}", data), cat, meta)
        assert again.duplicate and again.document == first.document
    assert len(repo.documents) == 1
    assert repo.documents[first.document.id] == first.document  # metadata of the first call
    assert len(repo.passages_for(first.document.id)) == count
    assert len(repo.all_passages()) == count and len(embedder.calls) == -(-count // EMBED_BATCH_SIZE)


# --- replace, delete, status --------------------------------------------------------------------
def test_replace_swaps_passages_bumps_version_and_keeps_metadata_and_status():
    ingestor, repo, _ = make_ingestor()
    doc = ingestor.ingest(StoredFile("a.md", md("old text")), CAT, DocMeta(industry="Bank")).document
    ingestor.set_status(doc.id, "EXPIRED")
    result = ingestor.replace_version(doc.id, StoredFile("a2.md", md("new text")))
    new = result.document
    assert (new.id, new.version, new.status, new.industry, new.name) == (
        doc.id, 2, DocStatus.EXPIRED, "Bank", "a.md")
    assert new.content_hash != doc.content_hash
    assert "new text" in repo.passages_for(doc.id)[0].text
    assert all("old text" not in p.text for p in repo.all_passages())


def test_replace_with_same_content_changes_nothing_and_with_other_documents_content_conflicts():
    ingestor, repo, embedder = make_ingestor()
    a = ingestor.ingest(StoredFile("a.md", md("alpha")), CAT).document
    b = ingestor.ingest(StoredFile("b.md", md("beta")), CAT).document
    same = ingestor.replace_version(a.id, StoredFile("a.md", md("alpha")))
    assert same.duplicate and same.document.version == 1
    with pytest.raises(DuplicateDocument) as exc:
        ingestor.replace_version(a.id, StoredFile("x.md", md("beta")))
    assert exc.value.other.id == b.id and repo.get(a.id).version == 1
    with pytest.raises(DocumentNotFound):
        ingestor.replace_version(uuid4(), StoredFile("x.md", md("gamma")))


def test_failed_replace_keeps_old_version_and_records_the_reason_until_next_success():
    class Flaky(FakeEmbeddingProvider):
        broken = False

        def embed(self, texts, task="document"):
            if self.broken:
                raise ProviderError("down")
            return super().embed(texts, task)

    embedder = Flaky()
    ingestor, repo, _ = make_ingestor(embedder=embedder)
    doc = ingestor.ingest(StoredFile("a.md", md("old text")), CAT).document
    before = repo.passages_for(doc.id)
    embedder.broken = True
    with pytest.raises(IngestionFailed) as exc:
        ingestor.replace_version(doc.id, StoredFile("a.md", md("new text")))
    after = repo.get(doc.id)
    assert after.version == 1 and after.status is DocStatus.ACTIVE
    assert after.content_hash == doc.content_hash and after.failure_reason == exc.value.reason
    assert repo.passages_for(doc.id) == before
    embedder.broken = False
    ok = ingestor.replace_version(doc.id, StoredFile("a.md", md("new text"))).document
    assert ok.version == 2 and ok.failure_reason is None


def test_failed_document_cannot_be_replaced_or_change_status():
    ingestor, _, _ = make_ingestor()
    failed = ingestor.ingest(StoredFile("a.txt", b"plain"), CAT).document
    with pytest.raises(InvalidOperation):
        ingestor.replace_version(failed.id, StoredFile("a.md", md("x")))
    with pytest.raises(InvalidOperation):
        ingestor.set_status(failed.id, "ACTIVE")
    ingestor.delete(failed.id)  # failed documents can be deleted


def test_delete_removes_document_and_passages_and_status_rules():
    ingestor, repo, _ = make_ingestor()
    keep = ingestor.ingest(StoredFile("k.md", md("keep")), CAT).document
    gone = ingestor.ingest(StoredFile("g.md", md("gone")), CAT).document
    ingestor.delete(gone.id)
    assert repo.get(gone.id) is None and repo.passages_for(gone.id) == []
    assert [p.document_id for p in repo.all_passages()] == [keep.id]
    with pytest.raises(DocumentNotFound):
        ingestor.delete(gone.id)
    for status in ("EXPIRED", "DEPRECATED", "ACTIVE"):
        assert ingestor.set_status(keep.id, status).status.value == status
    for bad in ("FAILED", "bogus"):
        with pytest.raises(InvalidStatus):
            ingestor.set_status(keep.id, bad)
    # deleting frees the hash for a new ingest
    assert not ingestor.ingest(StoredFile("g.md", md("gone")), CAT).duplicate


# --- Property 10 --------------------------------------------------------------------------------
def passage_view(passages):
    return sorted((p.text, p.location) for p in passages)


# Feature: rfp-analysis-proposal-platform, Property 10: Version replacement and deletion leave no stale Passages
@settings(max_examples=100, deadline=None)
@given(a=st.lists(_paragraph, min_size=1, max_size=5), b=st.lists(_paragraph, min_size=1, max_size=5),
       others=st.lists(_paragraph, min_size=0, max_size=3))
def test_property_10_replacement_and_deletion_leave_no_stale_passages(a, b, others):
    if a == b:
        b = b + ["extra paragraph that makes the content different"]
    ingestor, repo, _ = make_ingestor()
    other = None
    if others:
        other = ingestor.ingest(StoredFile("o.md", md(*others, title="Other")), CAT).document
    doc = ingestor.ingest(StoredFile("a.md", md(*a, title="DocA")), CAT).document
    old_texts = {p.id for p in repo.passages_for(doc.id)}
    # what the ingestor would build for B, from a separate ingestor
    expected_ing, expected_repo, _ = make_ingestor()
    expected = expected_ing.ingest(StoredFile("b.md", md(*b, title="DocA")), CAT).document
    ingestor.replace_version(doc.id, StoredFile("b.md", md(*b, title="DocA")))
    new = repo.passages_for(doc.id)
    assert passage_view(new) == passage_view(expected_repo.passages_for(expected.id))
    assert not old_texts & {p.id for p in repo.all_passages()}
    assert all(p.document_id == doc.id for p in new)
    assert repo.get(doc.id).version == 2
    ingestor.delete(doc.id)
    assert all(p.document_id != doc.id for p in repo.all_passages())
    if other:
        assert len(repo.passages_for(other.id)) >= 1  # other documents are untouched


# --- API ----------------------------------------------------------------------------------------
class Env:
    def __init__(self, embedder=None):
        self.users = {r: User(uuid4(), f"{r.value.lower()}@example.com", r.value, r) for r in Role}
        self.audit_repo = InMemoryAuditRepository()
        self.repo = InMemoryKnowledgeRepository()
        self.embedder = embedder or FakeEmbeddingProvider()
        app = create_app()
        app.state.audit_service = AuditService(self.audit_repo)
        app.state.user_repository = InMemoryUserRepository(list(self.users.values()))
        app.state.knowledge_ingestor = KnowledgeIngestor(
            self.repo, KnowledgeParser(RFPParser(FakePdfExtractor([]))), self.embedder)
        app.state.token_verifier = FakeTokenVerifier(
            {f"tok-{u.id}": u.email for u in self.users.values()})
        self.client = TestClient(app)

    def h(self, role=Role.ADMIN):
        return {"Authorization": f"Bearer tok-{self.users[role].id}"}

    def post(self, data=None, name="a.md", content=None, role=Role.ADMIN):
        content = md("hello world") if content is None else content
        return self.client.post("/kb/documents", files={"file": (name, content)},
                                data={"category": "case_study"} if data is None else data,
                                headers=self.h(role))

    def actions(self, action):
        return [e for e in self.audit_repo.query(AuditFilter(action=action), 100, 0)]


def test_every_route_is_administrator_only():
    env = Env()
    doc = env.post().json()["document"]["id"]
    calls = [
        ("post", "/kb/documents", {"files": {"file": ("a.md", md("zzz"))}, "data": {"category": "case_study"}}),
        ("put", f"/kb/documents/{doc}", {"files": {"file": ("a.md", md("zzz"))}}),
        ("delete", f"/kb/documents/{doc}", {}),
        ("patch", f"/kb/documents/{doc}/status", {"json": {"status": "EXPIRED"}}),
        ("get", "/kb/documents", {}),
        ("get", f"/kb/documents/{doc}", {}),
    ]
    for role in (Role.CONSULTANT, Role.REVIEWER):
        for method, url, kwargs in calls:
            r = getattr(env.client, method)(url, headers=env.h(role), **kwargs)
            assert r.status_code == 403, (role, method, url)
    assert len(env.actions("ACCESS_DENIED")) == 12
    assert getattr(env.client, "get")("/kb/documents").status_code == 401
    assert len(env.repo.documents) == 1 and env.repo.get(UUID(doc)).version == 1


def test_ingest_then_duplicate_then_list_and_get():
    env = Env()
    r = env.post({"category": "case_study", "industry": "Bank", "owner": "Ann",
                  "effective_date": "2025-01-31"})
    assert r.status_code == 201
    body = r.json()
    assert body["duplicate"] is False and body["document"]["industry"] == "Bank"
    assert body["document"]["effective_date"] == "2025-01-31" and body["document"]["status"] == "ACTIVE"
    dup = env.post({"category": "pricing_guideline"}, name="copy.md")
    assert dup.status_code == 200 and dup.json()["duplicate"] is True
    assert dup.json()["document"]["id"] == body["document"]["id"]
    listing = env.client.get("/kb/documents", headers=env.h()).json()
    assert [d["id"] for d in listing] == [body["document"]["id"]]
    assert env.client.get(f"/kb/documents/{body['document']['id']}", headers=env.h()).status_code == 200
    assert env.client.get(f"/kb/documents/{uuid4()}", headers=env.h()).status_code == 404
    assert len(env.actions("KB_DOCUMENT_INGESTED")) == 1
    assert len(env.actions("KB_DOCUMENT_DUPLICATE_SKIPPED")) == 1


def test_category_validation_and_size_limits():
    env = Env()
    assert env.post(data={}).status_code == 422
    assert env.post(data={"category": "bogus"}).status_code == 422
    assert env.repo.documents == {}
    r = env.client.post("/kb/documents", files={"file": ("a.md", b"x")}, data={"category": "case_study"},
                        headers={**env.h(), "Content-Length": str(51 * 1024 * 1024 + 1)})
    assert r.status_code == 413
    big = env.post(content=b"a" * (MAX_UPLOAD_BYTES + 1))
    assert big.status_code == 413 and env.repo.documents == {}


def test_failed_ingest_returns_422_with_reason_and_is_listed():
    env = Env()
    r = env.post(name="a.txt", content=b"plain text")
    assert r.status_code == 422
    body = r.json()
    assert "Unsupported file format" in body["failure_reason"] and body["document_id"]
    listing = env.client.get("/kb/documents", headers=env.h()).json()
    assert listing[0]["status"] == "FAILED" and listing[0]["failure_reason"] == body["failure_reason"]
    assert len(env.actions("KB_DOCUMENT_FAILED")) == 1


def test_replace_status_delete_and_their_audit_entries():
    env = Env()
    doc = env.post().json()["document"]["id"]
    r = env.client.put(f"/kb/documents/{doc}", files={"file": ("n.md", md("new content"))}, headers=env.h())
    assert r.status_code == 200 and r.json()["document"]["version"] == 2
    same = env.client.put(f"/kb/documents/{doc}", files={"file": ("n.md", md("new content"))}, headers=env.h())
    assert same.json()["duplicate"] is True
    other = env.post(content=md("another one")).json()["document"]["id"]
    clash = env.client.put(f"/kb/documents/{doc}", files={"file": ("n.md", md("another one"))}, headers=env.h())
    assert clash.status_code == 409
    assert env.client.put(f"/kb/documents/{uuid4()}", files={"file": ("n.md", md("q"))},
                          headers=env.h()).status_code == 404
    s = env.client.patch(f"/kb/documents/{doc}/status", json={"status": "EXPIRED"}, headers=env.h())
    assert s.status_code == 200 and s.json()["status"] == "EXPIRED"
    assert env.client.patch(f"/kb/documents/{doc}/status", json={"status": "FAILED"},
                            headers=env.h()).status_code == 422
    assert env.client.delete(f"/kb/documents/{other}", headers=env.h()).status_code == 204
    assert env.client.delete(f"/kb/documents/{other}", headers=env.h()).status_code == 404
    assert len(env.actions("KB_DOCUMENT_REPLACED")) == 1
    assert len(env.actions("KB_DOCUMENT_STATUS_CHANGED")) == 1
    assert len(env.actions("KB_DOCUMENT_DELETED")) == 1
    assert len(env.actions("KB_DOCUMENT_DUPLICATE_SKIPPED")) == 1


def test_failed_replace_returns_422_and_keeps_the_old_version():
    class Flaky(FakeEmbeddingProvider):
        broken = False

        def embed(self, texts, task="document"):
            if self.broken:
                raise ProviderError("down")
            return super().embed(texts, task)

    env = Env(Flaky())
    doc = env.post().json()["document"]["id"]
    env.embedder.broken = True
    r = env.client.put(f"/kb/documents/{doc}", files={"file": ("n.md", md("new"))}, headers=env.h())
    assert r.status_code == 422 and r.json()["document_id"] == doc
    got = env.client.get(f"/kb/documents/{doc}", headers=env.h()).json()
    assert got["version"] == 1 and got["failure_reason"] == r.json()["failure_reason"]
    assert len(env.actions("KB_DOCUMENT_FAILED")) == 1
