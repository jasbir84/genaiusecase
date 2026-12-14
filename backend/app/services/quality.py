"""Quality feedback and reporting (Req 15), Properties 27 and 28.

Rating: one value per draft ("helpful" or "not_helpful"), the last one wins. Edit distance: the
Levenshtein distance between the text before and after an edit or restore, over whitespace and word
tokens, divided by the larger token count (0 = same text, 1 = nothing in common). The report is
computed from the raw draft records at request time. A draft counts as edited when any of its
versions has a recorded distance above 0. The evaluation run answers each reference Requirement
without saving a draft, and reports retrieval hit rate and answer similarity.
"""
import math
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Sequence
from uuid import UUID, uuid4

from app.infrastructure.providers.base import EmbeddingProvider, ProviderError
from app.services.access_control import Action, User, is_permitted
from app.services.audit import AuditService
from app.services.drafts import Confidence, DraftRepository, DraftStatus
from app.services.requirements import Requirement, RequirementRepository, RequirementType
from app.services.response_generator import (
    DraftNotFound, GenOptions, OutputError, ResponseGenerator, build_prompt,
)
from app.services.retriever import MAX_RESULTS

DRAFT_RATED = "DRAFT_RATED"
EVALUATION_RUN = "EVALUATION_RUN"
MAX_EVALUATION_ITEMS = 25
_TOKEN = re.compile(r"\s+|\S+")
_MAX_CELLS = 4_000_000


class Rating(StrEnum):
    HELPFUL = "helpful"
    NOT_HELPFUL = "not_helpful"


class QualityError(ValueError):
    """``str(exc)`` is shown to the user (HTTP 422)."""


class PermissionDenied(Exception):
    pass


# --- Edit distance (15.2, Property 27) -------------------------------------------------------
def _tokens(text: str) -> list[str]:
    return _TOKEN.findall(text)


def _levenshtein(a: Sequence[str], b: Sequence[str]) -> int:
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def normalized_edit_distance(old: str, new: str) -> float:
    """Between 0 and 1; 0 only for identical texts; the same with the arguments swapped. Very long
    texts are compared in blocks of tokens so the cost stays bounded."""
    if old == new:
        return 0.0
    a, b = _tokens(old), _tokens(new)
    size = 1
    if len(a) * len(b) > _MAX_CELLS:
        size = math.ceil(math.sqrt(len(a) * len(b) / _MAX_CELLS))
        a = ["".join(a[i:i + size]) for i in range(0, len(a), size)]
        b = ["".join(b[i:i + size]) for i in range(0, len(b), size)]
    return _levenshtein(a, b) / max(len(a), len(b))


# --- Report (15.3, Property 28) --------------------------------------------------------------
@dataclass(frozen=True)
class QualityReport:
    """Rates are ``None`` when their denominator is 0."""
    helpful_rate: float | None
    rated_count: int
    unedited_approval_rate: float | None
    approved_count: int
    confidence_distribution: dict[str, int]
    confidence_rates: dict[str, float | None]
    draft_count: int


def build_report(records) -> QualityReport:
    records = list(records)
    rated = [r for r in records if r.rating in (Rating.HELPFUL, Rating.NOT_HELPFUL)]
    approved = [r for r in records if r.status is DraftStatus.APPROVED]
    dist = {c.value: sum(1 for r in records if r.confidence is c) for c in Confidence}
    scored = sum(dist.values())
    return QualityReport(
        helpful_rate=(sum(1 for r in rated if r.rating == Rating.HELPFUL) / len(rated)
                      if rated else None),
        rated_count=len(rated),
        unedited_approval_rate=(sum(1 for r in approved if not r.edited) / len(approved)
                                if approved else None),
        approved_count=len(approved),
        confidence_distribution=dist,
        confidence_rates={k: (v / scored if scored else None) for k, v in dist.items()},
        draft_count=len(records))


# --- Evaluation (15.4) -----------------------------------------------------------------------
@dataclass(frozen=True)
class EvalItem:
    requirement_text: str
    reference_answer: str
    source_passage_id: UUID


@dataclass(frozen=True)
class EvalItemResult:
    index: int
    retrieved_passage_ids: tuple[UUID, ...]
    hit: bool
    answer: str | None  # None: the draft could not be generated
    similarity: float | None
    model_id: str | None


@dataclass(frozen=True)
class EvaluationReport:
    """``similarity`` is the mean cosine of answer and reference embeddings over the items that
    got an answer (negative values count as 0)."""
    retrieval_hit_rate: float
    answer_similarity: float | None
    item_count: int
    answered_count: int
    items: tuple[EvalItemResult, ...]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return max(0.0, min(1.0, sum(x * y for x, y in zip(a, b)) / (na * nb)))


class QualityService:
    def __init__(self, drafts: DraftRepository, requirements: RequirementRepository,
                 generator: ResponseGenerator, embedder: EmbeddingProvider,
                 audit: AuditService) -> None:
        self.drafts, self.requirements = drafts, requirements
        self.generator, self.embedder, self.audit = generator, embedder, audit

    def project_of_draft(self, draft_id: UUID) -> UUID:
        draft = self.drafts.get(draft_id)
        req = None if draft is None else self.requirements.get(draft.requirement_id)
        if req is None:
            raise DraftNotFound(str(draft_id))
        return req.project_id

    def rate(self, user: User, draft_id: UUID, rating: str) -> str:
        """15.1: the rating is saved with the draft, replacing an earlier one."""
        if not is_permitted(user.role, Action.EDIT_DRAFT):
            raise PermissionDenied()
        try:
            value = Rating(rating).value
        except ValueError:
            raise QualityError('The rating must be "helpful" or "not_helpful"') from None
        project_id = self.project_of_draft(draft_id)
        self.drafts.set_rating(draft_id, value)
        self.audit.record(user.id, DRAFT_RATED, ("draft", str(draft_id)),
                          {"rating": value}, project_id=project_id)
        return value

    def report(self, user: User) -> QualityReport:
        if not is_permitted(user.role, Action.VIEW_QUALITY_REPORT):
            raise PermissionDenied()
        return build_report(self.drafts.quality_records())

    def evaluate(self, user: User, items: Sequence[EvalItem],
                 opts: GenOptions | None = None) -> EvaluationReport:
        if not is_permitted(user.role, Action.VIEW_QUALITY_REPORT):
            raise PermissionDenied()
        if not items:
            raise QualityError("Provide at least one evaluation requirement")
        if len(items) > MAX_EVALUATION_ITEMS:
            raise QualityError(f"At most {MAX_EVALUATION_ITEMS} evaluation requirements per run")
        opts = opts or GenOptions()
        results: list[EvalItemResult] = []
        for i, item in enumerate(items):
            passages = self.generator.retriever.retrieve(item.requirement_text, user, k=MAX_RESULTS)
            ids = tuple(p.passage_id for p in passages)
            answer, model_id = None, None
            if passages:
                req = Requirement(uuid4(), uuid4(), None, item.requirement_text,
                                  RequirementType.FUNCTIONAL, True)
                try:
                    res = self.generator._ask(build_prompt(req, passages, opts), set(ids), opts)
                    answer, model_id = res.validated.text, res.model_id
                except (ProviderError, OutputError):
                    pass
            sim = None
            if answer is not None:
                try:
                    va, vr = self.embedder.embed([answer, item.reference_answer], task="document")
                    sim = cosine(va, vr)
                except ProviderError:
                    pass
            results.append(EvalItemResult(i, ids, item.source_passage_id in ids, answer, sim,
                                          model_id))
        sims = [r.similarity for r in results if r.similarity is not None]
        report = EvaluationReport(
            sum(r.hit for r in results) / len(results),
            sum(sims) / len(sims) if sims else None, len(results),
            sum(r.answer is not None for r in results), tuple(results))
        self.audit.record(
            user.id, EVALUATION_RUN, ("evaluation", "run"),
            {"items": [{"index": r.index, "passage_ids": [str(p) for p in r.retrieved_passage_ids],
                        "model_id": r.model_id} for r in results],
             "retrieval_hit_rate": report.retrieval_hit_rate,
             "answer_similarity": report.answer_similarity})
        return report
