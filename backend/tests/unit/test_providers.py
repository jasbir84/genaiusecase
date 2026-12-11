import math

import pytest
from hypothesis import given, strategies as st

from app.config import ConfigurationError, Settings
from app.infrastructure.providers import (
    EmbeddingProvider,
    FakeEmbeddingProvider,
    FakeLLMProvider,
    LLMProvider,
    ProviderError,
    ProviderRateLimitError,
    ProviderTimeoutError,
    build_embedding_provider,
    build_llm_provider,
    call_with_retry,
)
from app.infrastructure.providers.vertex import (
    VertexEmbeddingProvider,
    VertexLLMProvider,
    translate_error,
)


# ---- fakes ----------------------------------------------------------------------------
def test_fakes_satisfy_interfaces():
    assert isinstance(FakeLLMProvider(), LLMProvider)
    assert isinstance(FakeEmbeddingProvider(), EmbeddingProvider)


@given(st.text())
def test_fake_llm_is_deterministic(prompt):
    llm = FakeLLMProvider()
    assert llm.generate(prompt) == llm.generate(prompt)


def test_fake_llm_uses_responder_and_records_calls():
    llm = FakeLLMProvider(responder=lambda p: p.upper(), model_id="m")
    resp = llm.generate("abc", system="s")
    assert (resp.text, resp.model_id) == ("ABC", "m")
    assert llm.calls[0]["system"] == "s"


@given(st.lists(st.text(), max_size=5), st.integers(min_value=1, max_value=64))
def test_fake_embedding_shape_determinism_and_unit_norm(texts, dims):
    emb = FakeEmbeddingProvider(dimensions=dims)
    out = emb.embed(texts)
    assert out == emb.embed(texts, task="query")
    assert len(out) == len(texts)
    for vec in out:
        assert len(vec) == dims
        assert math.isclose(math.sqrt(sum(v * v for v in vec)), 1.0, rel_tol=1e-9)


def test_fake_embedding_distinguishes_texts():
    a, b = FakeEmbeddingProvider().embed(["one", "two"])
    assert a != b


# ---- retry ----------------------------------------------------------------------------
def flaky(errors, result="ok"):
    pending = list(errors)

    def fn():
        if pending:
            raise pending.pop(0)
        return result

    return fn


def test_retry_backs_off_exponentially_then_succeeds():
    sleeps = []
    fn = flaky([ProviderRateLimitError("r"), ProviderTimeoutError("t")])
    assert call_with_retry(fn, base_delay=2.0, sleep=sleeps.append) == "ok"
    assert sleeps == [2.0, 4.0]


def test_retry_gives_up_after_three_attempts():
    calls = []
    sleeps = []

    def fn():
        calls.append(1)
        raise ProviderRateLimitError("limit")

    with pytest.raises(ProviderRateLimitError):
        call_with_retry(fn, max_attempts=3, base_delay=1.0, sleep=sleeps.append)
    assert len(calls) == 3
    assert sleeps == [1.0, 2.0]


def test_retry_does_not_retry_other_errors():
    calls = []

    def fn():
        calls.append(1)
        raise ProviderError("bad request")

    with pytest.raises(ProviderError):
        call_with_retry(fn, sleep=lambda s: None)
    assert len(calls) == 1


# ---- error translation ------------------------------------------------------------------
class CodedError(Exception):
    def __init__(self, code):
        super().__init__(f"code {code}")
        self.code = code


class ReadTimeout(Exception):
    pass


@pytest.mark.parametrize(
    "exc, expected",
    [
        (CodedError(429), ProviderRateLimitError),
        (CodedError(504), ProviderTimeoutError),
        (CodedError(408), ProviderTimeoutError),
        (TimeoutError(), ProviderTimeoutError),
        (ReadTimeout(), ProviderTimeoutError),
        (CodedError(400), ProviderError),
        (ValueError("x"), ProviderError),
    ],
)
def test_translate_error(exc, expected):
    assert type(translate_error(exc)) is expected


# ---- Vertex adapters with a fake SDK client ---------------------------------------------
def vertex_settings(**kw):
    return Settings(
        _env_file=None,
        gcp_project_id="p",
        gcp_region="r",
        embedding_dimensions=3,
        provider_backoff_base_seconds=0.5,
        **kw,
    )


class FakeModels:
    def __init__(self, errors=()):
        self.errors = list(errors)
        self.calls = []

    def _maybe_fail(self):
        if self.errors:
            raise self.errors.pop(0)

    def generate_content(self, model, contents, config):
        self.calls.append((model, contents, config))
        self._maybe_fail()
        return type("R", (), {"text": "hello"})()

    def embed_content(self, model, contents, config):
        self.calls.append((model, contents, config))
        self._maybe_fail()
        emb = [type("E", (), {"values": [0.1, 0.2, 0.3]})() for _ in contents]
        return type("R", (), {"embeddings": emb})()


class FakeClient:
    def __init__(self, errors=()):
        self.models = FakeModels(errors)


def test_vertex_llm_retries_rate_limit_and_passes_config():
    client = FakeClient([CodedError(429), CodedError(429)])
    sleeps = []
    llm = VertexLLMProvider(vertex_settings(), client=client, sleep=sleeps.append)
    resp = llm.generate("hi", system="sys", response_schema={"type": "object"})
    assert resp.text == "hello" and resp.model_id == "gemini-2.5-flash"
    assert sleeps == [0.5, 1.0]
    model, contents, config = client.models.calls[-1]
    assert contents == "hi" and config["system_instruction"] == "sys"
    assert config["response_mime_type"] == "application/json"
    assert len(client.models.calls) == 3


def test_vertex_llm_fails_after_three_timeouts():
    client = FakeClient([TimeoutError()] * 5)
    llm = VertexLLMProvider(vertex_settings(), client=client, sleep=lambda s: None)
    with pytest.raises(ProviderTimeoutError):
        llm.generate("hi")
    assert len(client.models.calls) == 3


def test_vertex_llm_does_not_retry_client_errors():
    client = FakeClient([CodedError(400)])
    llm = VertexLLMProvider(vertex_settings(), client=client, sleep=lambda s: None)
    with pytest.raises(ProviderError):
        llm.generate("hi")
    assert len(client.models.calls) == 1


def test_vertex_embedding_returns_vectors_and_sets_task_type():
    client = FakeClient([CodedError(429)])
    emb = VertexEmbeddingProvider(vertex_settings(), client=client, sleep=lambda s: None)
    out = emb.embed(["a", "b"], task="query")
    assert out == [[0.1, 0.2, 0.3]] * 2
    config = client.models.calls[-1][2]
    assert config["task_type"] == "RETRIEVAL_QUERY" and config["output_dimensionality"] == 3


def test_vertex_embedding_rejects_wrong_dimension():
    emb = VertexEmbeddingProvider(
        Settings(
            _env_file=None, gcp_project_id="p", gcp_region="r", embedding_dimensions=5
        ),
        client=FakeClient(),
        sleep=lambda s: None,
    )
    with pytest.raises(ProviderError):
        emb.embed(["a"])


def test_vertex_embedding_batches_large_inputs():
    client = FakeClient()
    emb = VertexEmbeddingProvider(vertex_settings(), client=client, sleep=lambda s: None)
    assert len(emb.embed([str(i) for i in range(600)])) == 600
    assert len(client.models.calls) == 3


def test_vertex_adapters_refuse_placeholder_project():
    with pytest.raises(ConfigurationError):
        VertexLLMProvider(Settings(_env_file=None))


# ---- factories ----------------------------------------------------------------------------
def test_factories_default_to_fakes():
    s = Settings(_env_file=None)
    assert isinstance(build_llm_provider(s), FakeLLMProvider)
    assert build_embedding_provider(s).dimensions == s.embedding_dimensions


def test_factory_builds_vertex_with_placeholders_fails_without_network():
    s = Settings(_env_file=None, llm_provider="vertex")
    with pytest.raises(ConfigurationError):
        build_llm_provider(s)
