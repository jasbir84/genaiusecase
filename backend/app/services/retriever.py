"""Retriever (Req 6): vector and full-text search with SQL filters, merged by reciprocal rank fusion.
Score: RRF with k=60 over the top 50 candidates of each list, divided by the best possible sum
(rank 1 in both lists), so a score is in [0, 1]. ``RELEVANCE_THRESHOLD`` applies to that score.
When the embedding provider fails, only full-text search runs and the result says so (design:
Error Handling)."""
from collections.abc import Callable
from dataclasses import dataclass
from uuid import UUID
from app.config import Settings
from app.infrastructure.providers.base import EmbeddingProvider, ProviderError
from app.services.access_control import User, can_access_document
from app.services.knowledge import (
    CandidateFilters, DocCategory, KnowledgeDocument, KnowledgeRepository, Passage,
)
RRF_K = 60
CANDIDATES = 50
MAX_RESULTS = 10
BEST_RRF = 2 / (RRF_K + 1)
FALLBACK_NOTICE = "Semantic search is unavailable; results may be less complete."
@dataclass(frozen=True)
class RetrievalFilters:
    category: DocCategory | None = None
    industry: str | None = None
    technology: str | None = None
@dataclass(frozen=True)
class ScoredPassage:
    passage_id: UUID
    document_id: UUID
    document_name: str
    category: DocCategory
    location: str
    score: float
    text: str
@dataclass(frozen=True)
class RetrievalResult:
    passages: list[ScoredPassage]
    fallback_used: bool = False
    notice: str | None = None
class Retriever:
    def __init__(self, repo: KnowledgeRepository, embedder: EmbeddingProvider,
                 threshold: float = 0.0,
                 access: Callable[[User], bool] = can_access_document) -> None:
        self.repo, self.embedder, self.threshold, self.access = repo, embedder, threshold, access
    def retrieve(self, query: str, user: User, filters: RetrievalFilters | None = None,
                 k: int = MAX_RESULTS) -> list[ScoredPassage]:
        return self.retrieve_with_notice(query, user, filters, k).passages
    def retrieve_with_notice(self, query: str, user: User, filters: RetrievalFilters | None = None,
                             k: int = MAX_RESULTS) -> RetrievalResult:
        k = max(1, min(int(k), MAX_RESULTS))
        if not query or not query.strip() or not self.access(user):
            return RetrievalResult([])
        f = filters or RetrievalFilters()
        cf = CandidateFilters(f.category, f.industry, f.technology)
        lists: list[list[tuple[Passage, KnowledgeDocument]]] = []
        fallback = False
        try:
            vector = self.embedder.embed([query], task="query")[0]
            lists.append(self.repo.vector_candidates(vector, cf, CANDIDATES))
        except ProviderError:
            fallback = True
        lists.append(self.repo.text_candidates(query, cf, CANDIDATES))
        notice = FALLBACK_NOTICE if fallback else None
        merged: dict[UUID, float] = {}
        found: dict[UUID, tuple[Passage, KnowledgeDocument]] = {}
        for ranked in lists:
            for rank, (passage, doc) in enumerate(ranked, start=1):
                found[passage.id] = (passage, doc)
                merged[passage.id] = merged.get(passage.id, 0.0) + 1 / (RRF_K + rank)
        ordered = sorted(merged.items(), key=lambda item: (-item[1], str(item[0])))
        results: list[ScoredPassage] = []
        for passage_id, total in ordered:
            passage, doc = found[passage_id]
            score = min(1.0, total / BEST_RRF)
            if score < self.threshold:
                continue
            results.append(ScoredPassage(passage.id, doc.id, doc.name, doc.category,
                                         passage.location, score, passage.text))
            if len(results) == k:
                break
        return RetrievalResult(results, fallback, notice)
def build_retriever(settings: Settings) -> Retriever:
    """Real collaborators. Nothing connects until the first call."""
    from app.infrastructure.providers import build_embedding_provider
    from app.infrastructure.repositories import PostgresKnowledgeRepository
    return Retriever(PostgresKnowledgeRepository(settings.database_url),
                     build_embedding_provider(settings), settings.relevance_threshold)
