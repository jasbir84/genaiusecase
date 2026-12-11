"""Provider interfaces (design.md: LLMProvider, EmbeddingProvider) and shared errors.

design.md names the two interfaces but does not give method signatures; these are the
smallest signatures that the Extractor, Generator, Ingestor and Retriever need.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol, runtime_checkable

EmbeddingTask = Literal["document", "query"]


class ProviderError(Exception):
    """Any failure from an LLM or embedding provider."""


class ProviderRateLimitError(ProviderError):
    """The provider rejected the call because of quota or rate limits. Retryable."""


class ProviderTimeoutError(ProviderError):
    """The call exceeded its deadline. Retryable."""


@dataclass(frozen=True)
class LLMResponse:
    text: str
    model_id: str


@runtime_checkable
class LLMProvider(Protocol):
    model_id: str

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        response_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Return the model text. With ``response_schema`` the text is JSON for that schema.

        Raises ProviderRateLimitError, ProviderTimeoutError or ProviderError.
        """
        ...


@runtime_checkable
class EmbeddingProvider(Protocol):
    model_id: str
    dimensions: int

    def embed(self, texts: list[str], task: EmbeddingTask = "document") -> list[list[float]]:
        """Return one vector of length ``dimensions`` per input text, in input order."""
        ...
