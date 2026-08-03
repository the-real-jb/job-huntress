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
"""

from pydantic import BaseModel

from app.documents.templates import TEMPLATE_ENV
from app.llm.provider import LLMProvider, LLMUnavailable


class JDParserOutput(BaseModel):
    role_title: str
    seniority_level: str
    work_model: str
    salary_range: str | None
    industry_domain: str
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
    except LLMUnavailable:
        return None
