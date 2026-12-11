"""Vertex AI adapters (Gemini and text embeddings) built on the google-genai SDK.

Vertex AI is used (not the public Gemini API) because Vertex AI does not train on customer
data, which supports Req 12.7. Project, region and model identifiers come from Settings, which
reads environment variables. The SDK import is lazy so the rest of the code runs without it.
"""

from collections.abc import Callable
from typing import Any

from app.config import Settings
from app.infrastructure.providers.base import (
    EmbeddingTask,
    LLMResponse,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from app.infrastructure.providers.retry import call_with_retry

_RATE_LIMIT_CODES = {429}
_TIMEOUT_CODES = {408, 504}
_TIMEOUT_NAMES = {"TimeoutException", "ReadTimeout", "ConnectTimeout", "DeadlineExceeded"}


def translate_error(exc: Exception) -> ProviderError:
    """Map an SDK or transport exception to the provider error types."""
    if isinstance(exc, ProviderError):
        return exc
    code = getattr(exc, "code", None)
    if code in _RATE_LIMIT_CODES:
        return ProviderRateLimitError(str(exc))
    if (
        code in _TIMEOUT_CODES
        or isinstance(exc, TimeoutError)
        or type(exc).__name__ in _TIMEOUT_NAMES
    ):
        return ProviderTimeoutError(str(exc))
    return ProviderError(str(exc))


def _make_client(settings: Settings, timeout_seconds: float) -> Any:
    settings.require_gcp()
    from google import genai
    from google.genai import types

    return genai.Client(
        vertexai=True,
        project=settings.gcp_project_id,
        location=settings.gcp_region,
        http_options=types.HttpOptions(timeout=int(timeout_seconds * 1000)),
    )


class VertexLLMProvider:
    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.model_id = settings.llm_model_id
        self._max_attempts = settings.provider_max_attempts
        self._base_delay = settings.provider_backoff_base_seconds
        self._sleep = sleep
        self._client = client or _make_client(settings, settings.llm_timeout_seconds)

    def generate(
        self,
        prompt: str,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        response_schema: dict[str, Any] | None = None,
    ) -> LLMResponse:
        config: dict[str, Any] = {"temperature": temperature}
        if system:
            config["system_instruction"] = system
        if max_output_tokens:
            config["max_output_tokens"] = max_output_tokens
        if response_schema is not None:
            config["response_mime_type"] = "application/json"
            config["response_json_schema"] = response_schema

        def call() -> LLMResponse:
            try:
                result = self._client.models.generate_content(
                    model=self.model_id, contents=prompt, config=config
                )
            except Exception as exc:  # noqa: BLE001 - translated below
                raise translate_error(exc) from exc
            return LLMResponse(text=result.text or "", model_id=self.model_id)

        return call_with_retry(call, **self._retry_args())

    def _retry_args(self) -> dict[str, Any]:
        args: dict[str, Any] = {
            "max_attempts": self._max_attempts,
            "base_delay": self._base_delay,
        }
        if self._sleep is not None:
            args["sleep"] = self._sleep
        return args


class VertexEmbeddingProvider:
    _TASK_TYPES = {"document": "RETRIEVAL_DOCUMENT", "query": "RETRIEVAL_QUERY"}
    _MAX_BATCH = 250  # Vertex AI limit on inputs per request; the service may lower it per model.

    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.model_id = settings.embedding_model_id
        self.dimensions = settings.embedding_dimensions
        self._max_attempts = settings.provider_max_attempts
        self._base_delay = settings.provider_backoff_base_seconds
        self._sleep = sleep
        self._client = client or _make_client(settings, settings.llm_timeout_seconds)

    def embed(self, texts: list[str], task: EmbeddingTask = "document") -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._MAX_BATCH):
            vectors.extend(self._embed_batch(texts[start : start + self._MAX_BATCH], task))
        return vectors

    def _embed_batch(self, batch: list[str], task: EmbeddingTask) -> list[list[float]]:
        config = {
            "task_type": self._TASK_TYPES[task],
            "output_dimensionality": self.dimensions,
        }

        def call() -> list[list[float]]:
            try:
                result = self._client.models.embed_content(
                    model=self.model_id, contents=batch, config=config
                )
            except Exception as exc:  # noqa: BLE001 - translated below
                raise translate_error(exc) from exc
            out = [list(e.values) for e in result.embeddings]
            if len(out) != len(batch) or any(len(v) != self.dimensions for v in out):
                raise ProviderError("embedding response has unexpected shape")
            return out

        args: dict[str, Any] = {"max_attempts": self._max_attempts, "base_delay": self._base_delay}
        if self._sleep is not None:
            args["sleep"] = self._sleep
        return call_with_retry(call, **args)
