"""Structured-output schema for LLM enhancement.

Re-exports `LLMEnhancement` from the domain layer so callers can import the
schema used with `LLMProvider.complete_structured` from `app.llm` without
reaching into `app.domain` directly.
"""

from app.domain.variants import LLMEnhancement

__all__ = ["LLMEnhancement"]
