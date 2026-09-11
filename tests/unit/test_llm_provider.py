import sys
from types import ModuleType, SimpleNamespace

import pytest
from anthropic.types import TextBlock
from pydantic import BaseModel

from app.config.settings import Settings
from app.domain.enums import Grade
from app.domain.job import ParsedJob
from app.domain.scoring import FitResult
from app.domain.variants import LLMEnhancement
from app.llm.prompts import cover_letter_prompt, enhancement_prompt, recruiter_message_prompt
from app.llm.provider import (
    AnthropicProvider,
    LLMFailed,
    LLMUnavailable,
    NullProvider,
    get_provider,
)


def test_null_provider_raises_on_text():
    with pytest.raises(LLMUnavailable):
        NullProvider().complete_text("anything")


def test_null_provider_raises_on_structured():
    with pytest.raises(LLMUnavailable):
        NullProvider().complete_structured("anything", LLMEnhancement)


def test_get_provider_returns_null_when_no_key_configured():
    assert isinstance(get_provider(Settings(_env_file=None)), NullProvider)


def test_get_provider_returns_anthropic_when_key_present():
    provider = get_provider(
        Settings(_env_file=None, llm_provider="anthropic", anthropic_api_key="sk-test")
    )
    assert type(provider).__name__ == "AnthropicProvider"


def test_get_provider_returns_null_when_openai_selected_without_openai_key():
    settings = Settings(_env_file=None, llm_provider="openai", anthropic_api_key="sk-test")
    assert isinstance(get_provider(settings), NullProvider)


def _gemini_settings() -> Settings:
    return Settings(
        _env_file=None,
        llm_provider="gemini",
        gemini_api_key="test-key",
        gemini_model="gemini-3.8-flash",
    )


def _install_fake_gemini(monkeypatch, interactions):
    fake_client = SimpleNamespace(interactions=interactions)
    fake_google = ModuleType("google")
    fake_google.genai = SimpleNamespace(Client=lambda *, api_key: fake_client)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "google", fake_google)
    return fake_client


def test_get_provider_returns_gemini_and_completes_text(monkeypatch):
    calls: list[dict[str, object]] = []

    class FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_text="Gemini response")

    _install_fake_gemini(monkeypatch, FakeInteractions())
    provider = get_provider(_gemini_settings())

    assert type(provider).__name__ == "GeminiProvider"
    assert provider.complete_text("hello") == "Gemini response"
    assert calls == [
        {"model": "gemini-3.8-flash", "input": "hello", "store": False},
    ]


def test_gemini_complete_structured_uses_native_json_schema(monkeypatch):
    calls: list[dict[str, object]] = []

    class FakeInteractions:
        def create(self, **kwargs):
            calls.append(kwargs)
            return SimpleNamespace(output_text='{"value": 7}')

    _install_fake_gemini(monkeypatch, FakeInteractions())
    provider = get_provider(_gemini_settings())

    assert provider.complete_structured("choose", _Choice) == _Choice(value=7)
    assert calls == [
        {
            "model": "gemini-3.8-flash",
            "input": "choose",
            "store": False,
            "response_format": {
                "type": "text",
                "mime_type": "application/json",
                "schema": _Choice.model_json_schema(),
            },
        }
    ]


def test_gemini_wraps_sdk_failures_without_exposing_provider_message(monkeypatch):
    class FakeInteractions:
        def create(self, **kwargs):
            raise RuntimeError("provider echoed a sensitive request")

    _install_fake_gemini(monkeypatch, FakeInteractions())
    provider = get_provider(_gemini_settings())

    with pytest.raises(LLMFailed, match="Gemini request failed: RuntimeError") as exc_info:
        provider.complete_text("hello")
    assert "sensitive request" not in str(exc_info.value)


def test_gemini_rejects_empty_text_response(monkeypatch):
    class FakeInteractions:
        def create(self, **kwargs):
            return SimpleNamespace(output_text="")

    _install_fake_gemini(monkeypatch, FakeInteractions())
    provider = get_provider(_gemini_settings())

    with pytest.raises(LLMFailed, match="Gemini response contained no text"):
        provider.complete_text("hello")


def test_enhancement_prompt_contains_job_and_score_context():
    job = ParsedJob(
        role_title="AI QA Engineer", description_raw="raw text", description_clean="clean text"
    )
    fit = FitResult(total=88, grade=Grade.A, components=[])
    prompt = enhancement_prompt(job, fit, variant_name="AI Quality Engineer / LLM Evaluation")
    assert "AI QA Engineer" in prompt
    assert "88" in prompt
    assert "AI Quality Engineer" in prompt


def test_enhancement_prompt_forbids_fabrication_and_scoring():
    prompt = enhancement_prompt(
        ParsedJob(description_raw="r", description_clean="c"),
        FitResult(total=50, grade=Grade.D, components=[]),
        variant_name="Senior SDET / QA Automation",
    )
    lowered = prompt.lower()
    assert "do not fabricate" in lowered
    assert "do not assign" in lowered or "do not score" in lowered


def test_recruiter_message_prompt_forbids_fabrication():
    job = ParsedJob(role_title="SDET", company="Acme", description_raw="r", description_clean="c")
    prompt = recruiter_message_prompt(job, top_matches=["API testing", "CI/CD"])
    lowered = prompt.lower()
    assert "do not fabricate" in lowered
    assert "acme" in lowered
    assert "api testing" in lowered


def test_cover_letter_prompt_forbids_fabrication():
    job = ParsedJob(role_title="SDET", company="Acme", description_raw="r", description_clean="c")
    prompt = cover_letter_prompt(job, variant_summary="Senior SDET focused on AI quality")
    lowered = prompt.lower()
    assert "do not fabricate" in lowered


# --- Structured-output parsing edge cases (Step 2 of "Your Job") ---
#
# These exercise AnthropicProvider.complete_structured's markdown-fence
# stripping and JSON parsing without ever touching the network: a fake
# provider stands in for the Anthropic SDK boundary (permitted under the
# hermetic-tests rule since it's a test double for an *external* system),
# and the private fence-stripping helper is exercised directly for the
# cases that don't need a full provider round trip.


class _Choice(BaseModel):
    value: int


class _FakeAnthropicProvider(AnthropicProvider):
    """Bypasses the real Anthropic client entirely; `complete_text` is
    monkeypatched per-test to return canned model output."""

    def __init__(self) -> None:  # no api key, no network client
        self._model = "claude-sonnet-5"

    def complete_text(self, prompt: str) -> str:
        raise NotImplementedError  # overridden per-test


def test_complete_structured_parses_plain_json_no_fence():
    provider = _FakeAnthropicProvider()
    provider.complete_text = lambda prompt: '{"value": 1}'  # type: ignore[method-assign]
    result = provider.complete_structured("prompt", _Choice)
    assert result == _Choice(value=1)


def test_complete_structured_parses_fenced_json():
    provider = _FakeAnthropicProvider()
    provider.complete_text = lambda prompt: '```json\n{"value": 2}\n```'  # type: ignore[method-assign]
    result = provider.complete_structured("prompt", _Choice)
    assert result == _Choice(value=2)


def test_complete_structured_handles_fence_with_internal_backticks():
    # A naive `raw.split("```")[1]` truncates at the *first* internal
    # ``` -- here that would grab `{"value": 3, "note": "` and drop the
    # rest, breaking the JSON. The real closing fence must be found from
    # the end, not the first split.
    raw = '```json\n{"value": 3, "note": "```python\\nprint(1)\\n```"}\n```'
    provider = _FakeAnthropicProvider()
    provider.complete_text = lambda prompt: raw  # type: ignore[method-assign]
    result = provider.complete_structured("prompt", _Choice)
    assert result.value == 3


def test_complete_structured_handles_truncated_fence_with_no_closing_marker():
    provider = _FakeAnthropicProvider()
    provider.complete_text = lambda prompt: '```json\n{"value": 4}'  # type: ignore[method-assign]
    result = provider.complete_structured("prompt", _Choice)
    assert result.value == 4


def test_complete_structured_raises_llm_unavailable_on_unparseable_json():
    provider = _FakeAnthropicProvider()
    provider.complete_text = lambda prompt: "not json at all"  # type: ignore[method-assign]
    with pytest.raises(LLMUnavailable):
        provider.complete_structured("prompt", _Choice)


def test_complete_structured_raises_llm_unavailable_on_bare_fence_only():
    # Degenerate response: just three backticks and nothing else.
    provider = _FakeAnthropicProvider()
    provider.complete_text = lambda prompt: "```"  # type: ignore[method-assign]
    with pytest.raises(LLMUnavailable):
        provider.complete_structured("prompt", _Choice)


def test_complete_structured_propagates_llm_unavailable_from_complete_text():
    # If the underlying completion call itself fails, complete_structured
    # must not swallow or transform it into a different exception type.
    provider = _FakeAnthropicProvider()

    def _raise(prompt: str) -> str:
        raise LLMUnavailable("boom")

    provider.complete_text = _raise  # type: ignore[method-assign]
    with pytest.raises(LLMUnavailable):
        provider.complete_structured("prompt", _Choice)


# --- max_tokens truncation (complete_text itself, not the fake override) ---
#
# claude-sonnet-5 runs adaptive thinking by default, and max_tokens caps
# thinking *plus* response text combined. When thinking eats most of the
# budget, stop_reason comes back "max_tokens" with whatever text escaped
# before the cutoff -- text_blocks is non-empty, but the answer is cut off
# mid-sentence. These exercise the real `complete_text` method (not an
# override) against a fake `_client.messages.create`, so the stop_reason
# branch itself is under test, not a stand-in for it. No network call:
# `AnthropicProvider.__init__` only stores a key and constructs an SDK
# client object, which does not make a request on its own.


class _FakeAnthropicMessage:
    def __init__(self, content: list[TextBlock], stop_reason: str) -> None:
        self.content = content
        self.stop_reason = stop_reason


class _FakeAnthropicMessagesResource:
    def __init__(self, response: _FakeAnthropicMessage) -> None:
        self._response = response

    def create(self, **kwargs: object) -> _FakeAnthropicMessage:
        return self._response


class _FakeAnthropicClient:
    def __init__(self, response: _FakeAnthropicMessage) -> None:
        self.messages = _FakeAnthropicMessagesResource(response)


def test_complete_text_raises_on_max_tokens_truncation_with_partial_text():
    provider = AnthropicProvider(api_key="sk-test")
    partial = TextBlock(text="This draft got cut off mid-sen", type="text")
    provider._client = _FakeAnthropicClient(  # type: ignore[attr-defined]
        _FakeAnthropicMessage(content=[partial], stop_reason="max_tokens")
    )
    with pytest.raises(LLMUnavailable):
        provider.complete_text("write a cover letter")


def test_complete_text_returns_text_on_normal_end_turn():
    provider = AnthropicProvider(api_key="sk-test")
    full = TextBlock(text="This is a complete answer.", type="text")
    provider._client = _FakeAnthropicClient(  # type: ignore[attr-defined]
        _FakeAnthropicMessage(content=[full], stop_reason="end_turn")
    )
    assert provider.complete_text("write a cover letter") == "This is a complete answer."
