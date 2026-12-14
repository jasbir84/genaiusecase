"""Free-text knowledge retrieval, any authenticated user (Req 6.4, 6.6)."""
from typing import Annotated
from uuid import UUID
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, field_validator
from app.api.deps import CurrentUser
from app.services.knowledge import DocCategory
from app.services.retriever import RetrievalFilters, Retriever
router = APIRouter()
NO_RESULTS = "No relevant knowledge found."
def get_retriever(request: Request) -> Retriever:
    return request.app.state.retriever
class RetrieveIn(BaseModel):
    query: str = Field(min_length=1)
    category: DocCategory | None = None
    industry: str | None = None
    technology: str | None = None
    k: int = Field(default=10, ge=1, le=10)
    @field_validator("query")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Query must not be blank")
        return v
class PassageOut(BaseModel):
    passage_id: UUID
    document_id: UUID
    document_name: str
    category: DocCategory
    location: str
    score: float
    text: str
class RetrieveOut(BaseModel):
    passages: list[PassageOut]
    message: str | None = None
    notice: str | None = None
@router.post("/retrieve", response_model=RetrieveOut)
def retrieve(body: RetrieveIn, user: CurrentUser,
             retriever: Annotated[Retriever, Depends(get_retriever)]):
    industry = (body.industry or "").strip() or None
    technology = (body.technology or "").strip() or None
    result = retriever.retrieve_with_notice(
        body.query, user, RetrievalFilters(body.category, industry, technology), body.k)
    passages = [PassageOut(**vars(p)) for p in result.passages]
    return RetrieveOut(passages=passages, message=None if passages else NO_RESULTS,
                       notice=result.notice)
