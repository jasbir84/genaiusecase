from app.config import Settings
from app.infrastructure.providers.base import (
    EmbeddingProvider,
    EmbeddingTask,
    LLMProvider,
    LLMResponse,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from app.infrastructure.providers.fakes import FakeEmbeddingProvider, FakeLLMProvider
from app.infrastructure.providers.retry import call_with_retry

__all__ = [
    "EmbeddingProvider",
    "EmbeddingTask",
    "FakeEmbeddingProvider",
    "FakeLLMProvider",
    "LLMProvider",
    "LLMResponse",
    "ProviderError",
    "ProviderRateLimitError",
    "ProviderTimeoutError",
    "build_embedding_provider",
    "build_llm_provider",
    "call_with_retry",
]


def build_llm_provider(settings: Settings) -> LLMProvider:
    if settings.llm_provider == "vertex":
        from app.infrastructure.providers.vertex import VertexLLMProvider

        return VertexLLMProvider(settings)
    return FakeLLMProvider()


def build_embedding_provider(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_provider == "vertex":
        from app.infrastructure.providers.vertex import VertexEmbeddingProvider

        return VertexEmbeddingProvider(settings)
    return FakeEmbeddingProvider(dimensions=settings.embedding_dimensions)
