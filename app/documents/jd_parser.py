"""Job Description Parser

Uses an LLM to perform NLP-style parsing of a raw job description,
extracting normalized skills and extended metadata into a structured
JSON format.

This is an *enrichment* source, not a core-loop dependency: the job
title, company, location, working mode, description, source, and
date-posted that matter to scoring and tracking are already captured by
`app.parsing` before this ever runs. Mirroring the degradation pattern
in `app.documents.application_packet` (`LLMUnavailable` -> empty
`LLMEnhancement`), `parse_job_description` catches `LLMUnavailable` and
returns `None` instead of propagating -- callers should treat `None` as
"enrichment unavailable, core data unaffected" and continue without it,
never as an error to surface to the user.

`LLMUnavailable` conflates two very different situations: no key
configured (expected, silent -- `LLMNotConfigured`) and a configured key
that failed outright, e.g. a 401/429 or an unparseable response
(`LLMFailed`, worth a WARNING so a user who is paying for a key is not
met with silence). The redacting formatter (`app.security.pii_redaction`)
is already installed on the root logger by the time the CLI runs, so
logging the exception message here is safe.
"""

import logging

from pydantic import BaseModel

from app.documents.templates import TEMPLATE_ENV
from app.llm.provider import LLMNotConfigured, LLMProvider, LLMUnavailable

logger = logging.getLogger(__name__)


class JDParserOutput(BaseModel):
    role_title: str
    seniority_level: str | None
    work_model: str
    salary_range: str | None
    industry_domain: str | None
    core_responsibilities: list[str]
    must_have_skills: list[str]
    nice_to_have_skills: list[str]
    years_experience_required: str | None
    cultural_values_mentioned: list[str]
    benefits_and_perks: list[str]
    clearance_or_visa_requirements: str | None


def parse_job_description(
    raw_job_description: str, provider: LLMProvider
) -> JDParserOutput | None:
    """Parses a raw job description into structured metadata using the LLM.

    Returns `None` when no LLM is configured or the call otherwise fails
    -- the core ingest/score/track loop does not depend on this output,
    so a missing API key must never break it.
    """
    template = TEMPLATE_ENV.get_template("jd_parser_prompt.md")
    prompt = template.render(RAW_JOB_DESCRIPTION=raw_job_description)

    try:
        return provider.complete_structured(prompt, JDParserOutput)
    except LLMNotConfigured:
        return None
    except LLMUnavailable as exc:
        # A genuine failure with a configured key (auth, network, refusal,
        # unparseable response) -- unlike LLMNotConfigured, this is worth
        # telling the user about even though the caller still degrades.
        logger.warning("Job description enrichment unavailable: %s", exc)
        return None
