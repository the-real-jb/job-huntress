"""Pluggable LLM provider abstraction.

This is the project's only outbound network boundary, and it is
deliberately optional: the core loop (parse -> score -> template) must
work with no API key configured at all. `get_provider` returns
`NullProvider` in that case, and every provider failure -- missing key,
timeout, refusal, unparseable response -- surfaces as `LLMUnavailable`
rather than leaking an SDK-specific exception. Callers catch
`LLMUnavailable` and fall back to deterministic templates.

The LLM never scores: `total_score`/`grade` belong to the deterministic
rules engine in `app.scoring`. See `app.llm.prompts` for the instructions
that keep the model out of that lane.

Provider clients are isolated here so deterministic parsing and scoring do
not import an SDK or make a network request.
"""

from __future__ import annotations

import json
from typing import Any, Protocol, TypeVar, cast

from anthropic.types import TextBlock
from pydantic import BaseModel

from app.config.settings import Settings

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """Raised when no LLM is configured, or a provider call fails for any
    reason (network, auth, refusal, malformed response).

    Callers that only need to degrade gracefully can keep catching this
    base class -- both subclasses below inherit from it, so no existing
    `except LLMUnavailable` needs to change. Callers that want to log a
    real failure while staying silent about the expected "no key
    configured" case (see `app.documents.jd_parser` and
    `app.documents.company_recon`) can distinguish the two subclasses
    instead.
    """


class LLMNotConfigured(LLMUnavailable):
    """No API key is configured for the selected provider.

    Expected and silent: every enrichment caller must degrade without a
    key, so this case is not worth logging -- it is the normal state for
    anyone who has not set one up.
    """


class LLMFailed(LLMUnavailable):
    """A configured LLM call failed: auth, network, refusal, truncation, or
    a response that did not parse.

    Unlike `LLMNotConfigured`, this means a user who *has* set up and is
    presumably paying for a key got nothing back -- worth surfacing (e.g.
    a WARNING log line), not silently swallowing.
    """


class LLMProvider(Protocol):
    def complete_text(self, prompt: str) -> str: ...
    def complete_structured(self, prompt: str, schema: type[T]) -> T: ...


class NullProvider:
    """Used whenever no API key is configured for the selected provider.

    Both methods simply raise so callers can catch `LLMUnavailable` and
    fall back to templates -- this is what makes the LLM boundary
    optional rather than a hard dependency of the core loop.
    """

    def complete_text(self, prompt: str) -> str:
        raise LLMNotConfigured("No LLM provider configured")

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        raise LLMNotConfigured("No LLM provider configured")


def _build_structured_instruction(prompt: str, schema: type[BaseModel]) -> str:
    return (
        f"{prompt}\n\nReturn only valid JSON matching this schema, with no prose "
        f"and no markdown fences:\n{json.dumps(schema.model_json_schema())}"
    )


def _strip_markdown_fence(raw: str) -> str:
    """Remove a leading/trailing markdown code fence, if present.

    A naive ``raw.split("```")[1]`` breaks the moment the payload itself
    contains a ``` sequence -- e.g. a JSON string value that happens to
    hold example code -- because it grabs only the text up to the
    *first* internal fence, silently truncating the real JSON. This
    instead strips the opening fence line, then removes only the *last*
    ``` found in what remains (the true closing fence), so:

    * no fence at all -> returned unchanged
    * a normal ```json ... ``` block -> unwrapped correctly
    * a fence containing internal ``` sequences -> the outer fence is
      still found correctly, because the *last* occurrence is always the
      real closing marker
    * a truncated response with an opening fence but no closing marker
      -> left as-is (no closing token to strip) rather than raising
    """
    if not raw.startswith("```"):
        return raw
    newline_index = raw.find("\n")
    body = raw[newline_index + 1 :] if newline_index != -1 else raw[3:]
    closing_index = body.rfind("```")
    if closing_index != -1:
        body = body[:closing_index]
    return body.strip()


def _parse_structured_response(raw: str, schema: type[T]) -> T:
    cleaned = _strip_markdown_fence(raw.strip())
    try:
        return schema.model_validate_json(cleaned)
    except Exception as exc:
        raise LLMFailed(f"Could not parse structured response: {exc}") from exc


class AnthropicProvider:
    """Talks to the Claude API via the official `anthropic` SDK."""

    def __init__(self, api_key: str, model: str = "claude-sonnet-5") -> None:
        from anthropic import Anthropic

        self._client = Anthropic(api_key=api_key)
        self._model = model

    def complete_text(self, prompt: str) -> str:
        try:
            response = self._client.messages.create(
                model=self._model,
                # claude-sonnet-5 runs adaptive thinking by default (see the
                # comment below), and max_tokens caps thinking *plus*
                # response text combined -- a tight budget lets thinking
                # eat the whole allowance and truncate the answer. Per the
                # claude-api skill's non-streaming default ("~16000 -- keeps
                # responses under SDK HTTP timeouts"), not a number picked
                # ad hoc.
                max_tokens=16000,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise LLMFailed(str(exc)) from exc

        # Claude's safety classifiers can decline a request outright: a
        # normal HTTP 200 comes back with stop_reason "refusal" and an
        # empty (or partial) content list. Surface that as unavailable
        # rather than falling through to the "no text content" branch
        # below with a less specific message.
        if response.stop_reason == "refusal":
            raise LLMFailed("Anthropic declined the request (refusal)")

        # claude-sonnet-5 runs adaptive thinking by default, so the
        # response commonly carries a `thinking` block before the `text`
        # block. Reading content[0] unconditionally (as if it were always
        # text) silently returns "" on those turns, because a thinking
        # block has no `.text` attribute -- the caller would just see an
        # empty completion with no indication anything went wrong.
        # Collect every text block instead of assuming a position.
        text_blocks = [block.text for block in response.content if isinstance(block, TextBlock)]

        # A non-empty text_blocks list is not the same thing as a complete
        # answer: stop_reason "max_tokens" means the response was cut off
        # mid-sentence, whether or not any text escaped before the cap
        # hit. Returning that partial text as a normal success would hand
        # a caller (e.g. a cover-letter draft) plausible-looking prose
        # that just stops -- worse than the template fallback they'd get
        # from a clean LLMUnavailable.
        if response.stop_reason == "max_tokens":
            raise LLMFailed("Anthropic response was truncated at max_tokens")

        if not text_blocks:
            raise LLMFailed("Anthropic response contained no text content")
        return "".join(text_blocks)

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        instruction = _build_structured_instruction(prompt, schema)
        raw = self.complete_text(instruction)
        return _parse_structured_response(raw, schema)


class OpenAIProvider:
    """Talks to the OpenAI API.

    `openai` is deliberately not a project dependency -- it is imported
    lazily here so it is only required at runtime if the user opts into
    `llm_provider: openai`. Importing this module (or `AnthropicProvider`)
    never requires `openai` to be installed.
    """

    def __init__(self, api_key: str, model: str = "gpt-4o") -> None:
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key)
        self._model = model

    def complete_text(self, prompt: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise LLMFailed(str(exc)) from exc

        if not response.choices:
            raise LLMFailed("OpenAI returned no choices")
        choice = response.choices[0]

        # Symmetric with AnthropicProvider's max_tokens check: OpenAI's
        # equivalent of a truncated response is finish_reason "length" --
        # a non-empty but cut-off completion should not be handed to a
        # caller as a successful draft.
        if choice.finish_reason == "length":
            raise LLMFailed("OpenAI response was truncated at the token limit")

        content = choice.message.content
        if not content:
            raise LLMFailed("OpenAI response contained no text")
        return cast(str, content)

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        instruction = _build_structured_instruction(prompt, schema)
        raw = self.complete_text(instruction)
        return _parse_structured_response(raw, schema)


class GeminiProvider:
    """Talks to the Gemini API via Google's official ``google-genai`` SDK.

    Interactions are stateless (``store=False``), and structured requests
    use Gemini's native JSON-schema response format instead of relying only
    on prompt wording.
    """

    def __init__(self, api_key: str, model: str) -> None:
        try:
            from google import genai
        except ImportError as exc:
            raise LLMFailed("Gemini SDK is unavailable; install google-genai") from exc

        self._client: Any = genai.Client(api_key=api_key)
        self._model = model

    def _request(
        self,
        prompt: str,
        response_format: dict[str, Any] | None = None,
    ) -> str:
        request: dict[str, Any] = {
            "model": self._model,
            "input": prompt,
            "store": False,
        }
        if response_format is not None:
            request["response_format"] = response_format

        try:
            response = self._client.interactions.create(**request)
        except Exception as exc:
            # SDK messages can echo request details. Keep the exception type
            # for diagnosis without returning prompts or credentials to logs.
            raise LLMFailed(f"Gemini request failed: {type(exc).__name__}") from exc

        output_text = getattr(response, "output_text", None)
        if not isinstance(output_text, str) or not output_text:
            raise LLMFailed("Gemini response contained no text")
        return output_text

    def complete_text(self, prompt: str) -> str:
        return self._request(prompt)

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        raw = self._request(
            prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": schema.model_json_schema(),
            },
        )
        return _parse_structured_response(raw, schema)


def get_provider(settings: Settings) -> LLMProvider:
    if not settings.has_llm:
        return NullProvider()
    if settings.llm_provider == "anthropic" and settings.anthropic_api_key:
        return AnthropicProvider(settings.anthropic_api_key.get_secret_value())
    if settings.llm_provider == "openai" and settings.openai_api_key:
        return OpenAIProvider(settings.openai_api_key.get_secret_value())
    if settings.llm_provider == "gemini" and settings.gemini_api_key:
        return GeminiProvider(settings.gemini_api_key.get_secret_value(), settings.gemini_model)
    return NullProvider()
