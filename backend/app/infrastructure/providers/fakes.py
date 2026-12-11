"""Deterministic offline providers for tests and local runs."""

import hashlib
import math
from collections.abc import Callable
from typing import Any

from app.infrastructure.providers.base import EmbeddingTask, LLMResponse


class FakeLLMProvider:
    """Returns a canned or computed reply and records every call.

    ``responder`` maps the prompt to the reply. By default the reply is a stable string derived
    from the prompt hash, so equal prompts always give equal output.
    """

    def __init__(
        self,
        responder: Callable[[str], str] | None = None,
        model_id: str = "fake-llm",
    ) -> None:
        self.model_id = model_id
        self._responder = responder or self._default_reply
        self.calls: list[dict[str, Any]] = []

    @staticmethod
    def _default_reply(prompt: str) -> str:
        return "fake-answer-" + hashlib.sha256(prompt.encode()).hexdigest()[:16]

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        response_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        self.calls.append(
            {"prompt": prompt, "system": system, "response_schema": response_schema}
        )
        return LLMResponse(text=self._responder(prompt), model_id=self.model_id)


class FakeEmbeddingProvider:
    """Hash-based unit vectors. Equal text gives equal vectors; different text rarely collides.

    The ``task`` argument is ignored so a query and a document with identical text match exactly.
    """

    def __init__(self, dimensions: int = 768, model_id: str = "fake-embedding") -> None:
        if dimensions < 1:
            raise ValueError("dimensions must be at least 1")
        self.dimensions = dimensions
        self.model_id = model_id
        self.calls: list[list[str]] = []

    def _vector(self, text: str) -> list[float]:
        raw: list[float] = []
        counter = 0
        while len(raw) < self.dimensions:
            digest = hashlib.sha256(f"{counter}:{text}".encode()).digest()
            raw.extend((b - 127.5) / 127.5 for b in digest)
            counter += 1
        raw = raw[: self.dimensions]
        norm = math.sqrt(sum(v * v for v in raw)) or 1.0
        return [v / norm for v in raw]

    def embed(self, texts: list[str], task: EmbeddingTask = "document") -> list[list[float]]:
        self.calls.append(list(texts))
        return [self._vector(t) for t in texts]
