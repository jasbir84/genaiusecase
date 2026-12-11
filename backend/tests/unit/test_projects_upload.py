"""Projects, members, upload endpoint, object storage, and Properties 1 and 2."""
import io
import zipfile
from uuid import uuid4

from fastapi.testclient import TestClient
from hypothesis import given, strategies as st

from app.config import ConfigurationError, Settings
from app.infrastructure.job_queue import FakeJobQueue
from app.infrastructure.object_store import (
    GcsObjectStore,
    InMemoryObjectStore,
    ObjectNotFound,
    build_object_store,
)
from app.infrastructure.oidc import FakeTokenVerifier
from app.infrastructure.repositories import (
    InMemoryAuditRepository,
    InMemoryProjectRepository,
    InMemoryUserRepository,
)
from app.main import create_app
from app.services.access_control import Role, User
from app.services.audit import ACCESS_DENIED, AuditService
from app.services.jobs import InMemoryJobRepository, JobService, JobStatus
from app.services.parse_job import PlaceholderParseHandler
from app.services.projects import PARSE_JOB, ProjectService
from app.services.uploads import (
    MAX_UPLOAD_BYTES,
    CorruptFile,
    EncryptedFile,
    FileFormat,
    FileTooLarge,
    UnsupportedFormat,
    validate_upload,
)

PDF = b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\ntrailer\n<< /Root 1 0 R >>\n%%EOF\n"


def zipped(names: list[str], encrypted: bool = False) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, b"<x/>")
    data = bytearray(buf.getvalue())
    if encrypted:  # set the "encrypted" flag bit in the local and central headers
        for sig, off in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
            i = 0
            while (i := data.find(sig, i)) != -1:
                data[i + off] |= 1
                i += 4
    return bytes(data)


DOCX = zipped(["[Content_Types].xml", "word/document.xml"])
XLSX = zipped(["[Content_Types].xml", "xl/workbook.xml"])
PPTX = zipped(["[Content_Types].xml", "ppt/presentation.xml"])
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class Env:
    def __init__(self):
        self.users = {r: User(uuid4(), f"{r.value.lower()}@example.com", r.value, r) for r in Role}
        self.repo = InMemoryProjectRepository()
        self.audit_repo = InMemoryAuditRepository()
        self.audit = AuditService(self.audit_repo)
        self.queue = FakeJobQueue()
        self.jobs = JobService(InMemoryJobRepository(), self.queue,
                               {PARSE_JOB: PlaceholderParseHandler()})
        self.store = InMemoryObjectStore()
        app = create_app()
        app.state.audit_service = self.audit
        app.state.user_repository = InMemoryUserRepository(list(self.users.values()))
        app.state.project_repository = self.repo
        app.state.job_service = self.jobs
        app.state.object_store = self.store
        app.state.project_service = ProjectService(self.repo, self.store, self.jobs, self.audit)
        self.verifier = FakeTokenVerifier({f"tok-{u.id}": u.email for u in self.users.values()})
        app.state.token_verifier = self.verifier
        self.client = TestClient(app)

    def h(self, role=Role.CONSULTANT):
        return {"Authorization": f"Bearer tok-{self.users[role].id}"}

    def project(self, role=Role.CONSULTANT):
        r = self.client.post("/projects", json={"name": "P", "customer_name": "C"}, headers=self.h(role))
        assert r.status_code == 201
        return r.json()["id"]

    def upload(self, pid, name, data, role=Role.CONSULTANT):
        return self.client.post(f"/projects/{pid}/files", files={"file": (name, data)},
                                headers=self.h(role))

    def files(self, pid):
        return self.client.get(f"/projects/{pid}/files", headers=self.h()).json()


# Feature: rfp-analysis-proposal-platform, Property 1: Upload validation accepts exactly the allowed files
@given(
    content=st.sampled_from([
        (PDF, "PDF"), (DOCX, "DOCX"), (XLSX, "XLSX"),
        (PPTX, None), (b"plain text", None), (b"", None), (b"\x89PNG\r\n\x1a\n" + b"0" * 20, None),
        (b"MZ\x90\x00", None), (OLE + b"doc", None),
    ]),
    size=st.one_of(
        st.integers(0, 3 * MAX_UPLOAD_BYTES),
        st.sampled_from([MAX_UPLOAD_BYTES - 1, MAX_UPLOAD_BYTES, MAX_UPLOAD_BYTES + 1]),
    ),
)
def test_property_1_upload_validation_accepts_exactly_allowed_files(content, size):
    data, fmt = content
    expect_ok = fmt is not None and size <= MAX_UPLOAD_BYTES
    try:
        got = validate_upload(data, size)
    except (UnsupportedFormat, FileTooLarge):
        assert not expect_ok
    else:
        assert expect_ok and got == FileFormat(fmt)


_text = (
    st.text(st.characters(blacklist_categories=("Cs", "Cc")), min_size=1, max_size=40)
    .filter(lambda s: s.strip())
)


# Feature: rfp-analysis-proposal-platform, Property 2: Created projects are retrievable and have unique identifiers
@given(projects=st.lists(st.tuples(_text, _text), min_size=1, max_size=8))
def test_property_2_created_projects_are_retrievable_with_unique_ids(projects):
    env = Env()
    ids = []
    for name, customer in projects:
        r = env.client.post("/projects", json={"name": name, "customer_name": customer}, headers=env.h())
        assert r.status_code == 201
        ids.append(r.json()["id"])
    assert len(set(ids)) == len(ids)
    for pid, (name, customer) in zip(ids, projects):
        got = env.client.get(f"/projects/{pid}", headers=env.h()).json()
        assert got["id"] == pid
        assert got["name"] == name.strip() and got["customer_name"] == customer.strip()


def test_create_project_rejects_blank_names_and_requires_auth():
    env = Env()
    for body in ({"name": " ", "customer_name": "C"}, {"name": "N", "customer_name": ""}, {"name": "N"}):
        assert env.client.post("/projects", json=body, headers=env.h()).status_code == 422
    assert env.client.post("/projects", json={"name": "N", "customer_name": "C"}).status_code == 401


def test_unknown_project_is_404():
    env = Env()
    assert env.client.get(f"/projects/{uuid4()}", headers=env.h()).status_code == 404
    assert env.upload(uuid4(), "a.pdf", PDF).status_code == 404


def test_upload_stores_file_and_enqueues_parse_job():
    env = Env()
    pid = env.project()
    r = env.upload(pid, "rfp.pdf", PDF)
    assert r.status_code == 202
    body = r.json()
    assert body["format"] == "PDF" and body["parse_status"] == "PENDING"
    assert body["size_bytes"] == len(PDF)
    (key,) = env.store.objects
    assert env.store.get(key) == PDF and key.startswith(f"projects/{pid}/")
    (job_id,) = env.queue.enqueued
    job = env.jobs.get(job_id)
    assert job.type == PARSE_JOB and str(job.project_id) == pid
    assert str(job.id) == body["parse_job_id"]
    assert [f["id"] for f in env.files(pid)] == [body["id"]]


def test_parse_job_fails_visibly_until_task_4():
    env = Env()
    pid = env.project()
    env.upload(pid, "rfp.pdf", PDF)
    env.queue.drain(env.jobs.run)
    (job,) = env.jobs.repo.jobs.values()
    assert job.status == JobStatus.FAILED and "not implemented" in job.error


def test_docx_and_xlsx_are_detected_by_content_not_name():
    env = Env()
    pid = env.project()
    assert env.upload(pid, "a.txt", DOCX).json()["format"] == "DOCX"
    assert env.upload(pid, "b.pdf", XLSX).json()["format"] == "XLSX"


def test_additional_files_join_the_same_project():
    env = Env()
    pid = env.project()
    other = env.project()
    for n in ("a.pdf", "b.pdf"):
        assert env.upload(pid, n, PDF).status_code == 202
    assert len(env.files(pid)) == 2
    assert env.files(other) == []


def test_unsupported_format_is_rejected_with_supported_list_and_not_stored():
    env = Env()
    pid = env.project()
    for data in (b"hello", PPTX, OLE + b"x"):
        r = env.upload(pid, "x.pptx", data)
        assert r.status_code == 415
        assert "PDF, DOCX, XLSX" in r.json()["detail"]
    assert not env.store.objects and not env.queue.enqueued and env.files(pid) == []


def test_oversized_file_is_rejected_with_max_size():
    env = Env()
    pid = env.project()
    r = env.upload(pid, "big.pdf", PDF + b"0" * MAX_UPLOAD_BYTES)
    assert r.status_code == 413 and "50 MB" in r.json()["detail"]
    assert not env.store.objects and not env.queue.enqueued


def test_exactly_50_mb_is_accepted():
    env = Env()
    pid = env.project()
    data = PDF[:-6] + b"0" * (MAX_UPLOAD_BYTES - len(PDF)) + b"%%EOF\n"
    assert len(data) == MAX_UPLOAD_BYTES
    assert env.upload(pid, "edge.pdf", data).status_code == 202


def test_encrypted_files_are_marked_failed_with_reason():
    env = Env()
    pid = env.project()
    cases = {
        "a.pdf": PDF.replace(b"/Root 1 0 R", b"/Root 1 0 R /Encrypt 5 0 R"),
        "b.docx": zipped(["[Content_Types].xml", "word/document.xml"], encrypted=True),
        "c.xlsx": OLE + b"0" * 20,
    }
    for name, data in cases.items():
        r = env.upload(pid, name, data)
        assert r.status_code == 422
        assert "password" in r.json()["detail"]["message"]
    files = env.files(pid)
    assert len(files) == 3
    assert all(f["parse_status"] == "FAILED" and "password" in f["failure_reason"] for f in files)
    assert not env.store.objects and not env.queue.enqueued


def test_corrupt_files_are_marked_failed_with_reason():
    env = Env()
    pid = env.project()
    cases = {"a.pdf": PDF[:30], "b.docx": DOCX[: len(DOCX) // 2], "c.xlsx": b"PK\x03\x04garbage"}
    for name, data in cases.items():
        r = env.upload(pid, name, data)
        assert r.status_code == 422 and "corrupted" in r.json()["detail"]["message"]
    assert [f["parse_status"] for f in env.files(pid)] == ["FAILED"] * 3
    assert not env.store.objects and not env.queue.enqueued


def _error(data, size=None):
    try:
        validate_upload(data, size)
    except Exception as exc:  # noqa: BLE001
        return exc


def test_validator_error_types():
    assert isinstance(_error(PDF[:30]), CorruptFile)
    assert isinstance(_error(PDF.replace(b"/Root", b"/Encrypt 1 0 R /Root")), EncryptedFile)
    assert isinstance(_error(b"x"), UnsupportedFormat)
    assert isinstance(_error(PDF, MAX_UPLOAD_BYTES + 1), FileTooLarge)


def test_upload_is_audited_and_filename_is_sanitised():
    env = Env()
    pid = env.project()
    env.upload(pid, "../../etc/pass wd?.pdf", PDF)
    (key,) = env.store.objects
    assert ".." not in key and "?" not in key
    actions = [e.action for e in env.audit_repo.entries]
    assert "PROJECT_CREATED" in actions and "RFP_FILE_UPLOADED" in actions


def test_members_restrict_access_and_creator_is_kept():
    env = Env()
    pid = env.project()  # created by the consultant
    reviewer = env.users[Role.REVIEWER]
    assert env.client.get(f"/projects/{pid}", headers=env.h(Role.REVIEWER)).status_code == 200  # open
    r = env.client.put(f"/projects/{pid}/members", json={"user_id": str(reviewer.id)}, headers=env.h())
    assert r.status_code == 204
    members = set(env.client.get(f"/projects/{pid}/members", headers=env.h()).json())
    assert members == {str(env.users[Role.CONSULTANT].id), str(reviewer.id)}
    assert env.client.get(f"/projects/{pid}", headers=env.h()).status_code == 200
    assert env.client.get(f"/projects/{pid}", headers=env.h(Role.ADMIN)).status_code == 200
    other = User(uuid4(), "other@example.com", "o", Role.CONSULTANT)
    env.client.app.state.user_repository.by_email[other.email] = other
    env.verifier.tokens["tok-o"] = other.email
    bad = {"Authorization": "Bearer tok-o"}
    assert env.client.get(f"/projects/{pid}", headers=bad).status_code == 403
    assert env.client.post(f"/projects/{pid}/files", files={"file": ("a.pdf", PDF)},
                           headers=bad).status_code == 403
    assert sum(e.action == ACCESS_DENIED for e in env.audit_repo.entries) == 2
    assert not env.store.objects
    r = env.client.delete(f"/projects/{pid}/members/{reviewer.id}", headers=env.h())
    assert r.status_code == 204
    assert env.client.get(f"/projects/{pid}", headers=env.h(Role.REVIEWER)).status_code == 403


def test_only_creator_or_admin_manage_members_and_user_must_exist():
    env = Env()
    pid = env.project()
    target = {"user_id": str(env.users[Role.REVIEWER].id)}
    assert env.client.put(f"/projects/{pid}/members", json=target, headers=env.h()).status_code == 204
    assert env.client.put(f"/projects/{pid}/members", json=target,
                          headers=env.h(Role.REVIEWER)).status_code == 403
    assert env.client.put(f"/projects/{pid}/members", json=target,
                          headers=env.h(Role.ADMIN)).status_code == 204
    r = env.client.put(f"/projects/{pid}/members", json={"user_id": str(uuid4())}, headers=env.h())
    assert r.status_code == 404
    assert any(e.action == "PROJECT_MEMBER_ADDED" for e in env.audit_repo.entries)


def test_member_routes_unknown_project():
    env = Env()
    r = env.client.put(f"/projects/{uuid4()}/members", json={"user_id": str(uuid4())},
                       headers=env.h())
    assert r.status_code == 404


class _Blob:
    def __init__(self, bucket, key, kms):
        self.bucket, self.key, self.kms = bucket, key, kms

    def upload_from_string(self, data, content_type):
        self.bucket.data[self.key] = (data, content_type, self.kms)

    def exists(self):
        return self.key in self.bucket.data

    def download_as_bytes(self):
        return self.bucket.data[self.key][0]


class _Bucket:
    def __init__(self):
        self.data = {}

    def blob(self, key, kms_key_name=None):
        return _Blob(self, key, kms_key_name)


class _Client:
    def __init__(self):
        self.b = _Bucket()

    def bucket(self, name):
        assert name == "bkt"
        return self.b


def test_in_memory_store_round_trip_and_missing_key():
    store = InMemoryObjectStore()
    store.put("k", b"v")
    assert store.get("k") == b"v"
    try:
        store.get("missing")
    except ObjectNotFound:
        pass
    else:
        raise AssertionError("expected ObjectNotFound")


def test_gcs_adapter_with_fake_client_pins_kms_key():
    client = _Client()
    gcs = GcsObjectStore("bkt", "projects/p/keys/k", client=client)
    gcs.put("a", b"1", "application/pdf")
    assert gcs.get("a") == b"1"
    assert client.b.data["a"] == (b"1", "application/pdf", "projects/p/keys/k")
    try:
        gcs.get("nope")
    except ObjectNotFound:
        pass
    else:
        raise AssertionError("expected ObjectNotFound")


def test_build_object_store_refuses_placeholder_bucket():
    try:
        build_object_store(Settings(gcs_rfp_bucket="REPLACE_WITH_RFP_BUCKET"))
    except ConfigurationError:
        pass
    else:
        raise AssertionError("expected ConfigurationError")
