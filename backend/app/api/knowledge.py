"""Knowledge base routes, Administrator only (Req 5, 12)."""
from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.api.deps import get_audit_service, require_action
from app.services.access_control import Action, User
from app.services.audit import AuditService
from app.services.knowledge import (
    DocCategory, DocMeta, DocumentNotFound, DocStatus, DuplicateDocument, IngestionFailed,
    IngestResult, InvalidCategory, InvalidOperation, InvalidStatus, KnowledgeDocument, KnowledgeIngestor,
)
from app.services.rfp_parser import StoredFile
from app.services.uploads import MAX_UPLOAD_BYTES, FileTooLarge

router = APIRouter(prefix="/kb")

KB_INGESTED = "KB_DOCUMENT_INGESTED"
KB_DUPLICATE = "KB_DOCUMENT_DUPLICATE_SKIPPED"
KB_FAILED = "KB_DOCUMENT_FAILED"
KB_REPLACED = "KB_DOCUMENT_REPLACED"
KB_DELETED = "KB_DOCUMENT_DELETED"
KB_STATUS = "KB_DOCUMENT_STATUS_CHANGED"

Admin = Annotated[User, Depends(require_action(Action.MANAGE_KNOWLEDGE_BASE))]
Audit = Annotated[AuditService, Depends(get_audit_service)]


def get_ingestor(request: Request) -> KnowledgeIngestor:
    return request.app.state.knowledge_ingestor


Ingestor = Annotated[KnowledgeIngestor, Depends(get_ingestor)]


class DocumentOut(BaseModel):
    id: UUID
    name: str
    category: DocCategory
    industry: str | None
    technology: str | None
    owner: str | None
    effective_date: date | None
    status: DocStatus
    version: int
    failure_reason: str | None

    @classmethod
    def of(cls, d: KnowledgeDocument) -> "DocumentOut":
        return cls(id=d.id, name=d.name, category=d.category, industry=d.industry,
                   technology=d.technology, owner=d.owner, effective_date=d.effective_date,
                   status=d.status, version=d.version, failure_reason=d.failure_reason)


class IngestOut(BaseModel):
    duplicate: bool
    document: DocumentOut
    unreadable_pages: list[int]


class StatusIn(BaseModel):
    status: str


def _read(request: Request, file: UploadFile) -> StoredFile:
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES + 1024 * 1024:
        raise HTTPException(413, str(FileTooLarge()))
    return StoredFile(file.filename or "file", file.file.read(MAX_UPLOAD_BYTES + 1))


def _failure(reason: str, doc: KnowledgeDocument | None) -> JSONResponse:
    body = {"detail": reason, "failure_reason": reason}
    if doc is not None:
        body["document_id"] = str(doc.id)
    return JSONResponse(body, status_code=422)


def _result(result: IngestResult) -> IngestOut:
    return IngestOut(duplicate=result.duplicate, document=DocumentOut.of(result.document),
                     unreadable_pages=result.unreadable_pages)


@router.post("/documents", response_model=IngestOut, status_code=201,
             responses={200: {"model": IngestOut}, 413: {}, 415: {}, 422: {}})
def ingest_document(
    request: Request, response: Response, user: Admin, ingestor: Ingestor, audit: Audit,
    file: Annotated[UploadFile, File()], category: Annotated[str, Form()],
    industry: Annotated[str | None, Form()] = None,
    technology: Annotated[str | None, Form()] = None,
    owner: Annotated[str | None, Form()] = None,
    effective_date: Annotated[date | None, Form()] = None,
):
    stored = _read(request, file)
    try:
        result = ingestor.ingest(stored, category,
                                 DocMeta(industry, technology, owner, effective_date))
    except InvalidCategory as exc:
        raise HTTPException(422, str(exc)) from None
    except FileTooLarge as exc:
        raise HTTPException(413, str(exc)) from None
    doc = result.document
    target = ("kb_document", str(doc.id))
    if result.duplicate:
        audit.record(user.id, KB_DUPLICATE, target, {"name": stored.name})
        response.status_code = 200
    elif doc.status is DocStatus.FAILED:
        audit.record(user.id, KB_FAILED, target, {"name": doc.name, "reason": doc.failure_reason})
        return _failure(doc.failure_reason or "Ingestion failed", doc)
    else:
        audit.record(user.id, KB_INGESTED, target,
                     {"name": doc.name, "category": doc.category.value})
    return _result(result)


@router.get("/documents", response_model=list[DocumentOut])
def list_documents(_: Admin, ingestor: Ingestor):
    return [DocumentOut.of(d) for d in ingestor.list_documents()]


@router.get("/documents/{doc_id}", response_model=DocumentOut)
def get_document(doc_id: UUID, _: Admin, ingestor: Ingestor):
    try:
        return DocumentOut.of(ingestor.get_document(doc_id))
    except DocumentNotFound:
        raise HTTPException(404, "Document not found") from None


@router.put("/documents/{doc_id}", response_model=IngestOut, responses={409: {}, 413: {}, 422: {}})
def replace_document(doc_id: UUID, request: Request, user: Admin, ingestor: Ingestor,
                     audit: Audit, file: Annotated[UploadFile, File()]):
    stored = _read(request, file)
    try:
        result = ingestor.replace_version(doc_id, stored)
    except DocumentNotFound:
        raise HTTPException(404, "Document not found") from None
    except (InvalidOperation, DuplicateDocument) as exc:
        raise HTTPException(409, str(exc)) from None
    except FileTooLarge as exc:
        raise HTTPException(413, str(exc)) from None
    except IngestionFailed as exc:
        audit.record(user.id, KB_FAILED, ("kb_document", str(doc_id)),
                     {"reason": exc.reason, "operation": "replace"})
        return _failure(exc.reason, exc.document)
    doc = result.document
    if result.duplicate:
        audit.record(user.id, KB_DUPLICATE, ("kb_document", str(doc.id)),
                     {"name": stored.name, "operation": "replace"})
    else:
        audit.record(user.id, KB_REPLACED, ("kb_document", str(doc.id)),
                     {"name": doc.name, "version": doc.version})
    return _result(result)


@router.delete("/documents/{doc_id}", status_code=204)
def delete_document(doc_id: UUID, user: Admin, ingestor: Ingestor, audit: Audit):
    try:
        doc = ingestor.delete(doc_id)
    except DocumentNotFound:
        raise HTTPException(404, "Document not found") from None
    audit.record(user.id, KB_DELETED, ("kb_document", str(doc.id)), {"name": doc.name})
    return Response(status_code=204)


@router.patch("/documents/{doc_id}/status", response_model=DocumentOut)
def set_status(doc_id: UUID, body: StatusIn, user: Admin, ingestor: Ingestor, audit: Audit):
    try:
        before = ingestor.get_document(doc_id)
        doc = ingestor.set_status(doc_id, body.status)
    except DocumentNotFound:
        raise HTTPException(404, "Document not found") from None
    except InvalidStatus as exc:
        raise HTTPException(422, str(exc)) from None
    except InvalidOperation as exc:
        raise HTTPException(409, str(exc)) from None
    audit.record(user.id, KB_STATUS, ("kb_document", str(doc.id)),
                 {"from": before.status.value, "to": doc.status.value})
    return DocumentOut.of(doc)
