"""Cover-letter drafting: LLM-first with a deterministic template fallback.

Mirrors `recruiter_message_generator.py`: every `LLMUnavailable` is caught
here so a caller always gets a complete draft back, never a propagated
provider exception. `templates/cover_letter.md` is written to render a
coherent letter even for a job with no `company` and no `role_title`.

The `str | None` return type is part of the task's stated interface, but
`None` is not actually reachable from this implementation -- the template
path always returns a `.strip()`ed string (worst case, an empty one if
`variant.summary` were itself empty, which it never is: `ResumeVariant.summary`
is a required field). The `| None` is kept for interface parity (Task 17's
application-packet assembly is written against this exact signature), not
because any code path here returns it.

Nothing here sends anything: this returns a string for a human to review
and send manually.
"""

from app.documents.company_recon import CompanyReconOutput
from app.documents.jd_parser import JDParserOutput
from app.documents.templates import TEMPLATE_ENV
from app.domain.job import ParsedJob
from app.domain.variants import ResumeVariant
from app.llm.prompts import cover_letter_prompt
from app.llm.provider import LLMProvider, LLMUnavailable


def generate_cover_letter(
    job: ParsedJob, variant: ResumeVariant, provider: LLMProvider
) -> str | None:
    try:
        return provider.complete_text(cover_letter_prompt(job, variant.summary)).strip()
    except LLMUnavailable:
        template = TEMPLATE_ENV.get_template("cover_letter.md")
        return template.render(
            role_title=job.role_title,
            company=job.company,
            variant_summary=variant.summary,
            top_matches=[],
        ).strip()


def generate_recon_cover_letter(
    parsed_jd: JDParserOutput,
    company_recon: CompanyReconOutput,
    resume_json: str,
    provider: LLMProvider
) -> str | None:
    """Generates a highly tailored cover letter using deep reconnaissance data."""
    try:
        template = TEMPLATE_ENV.get_template("recon_cover_letter_prompt.md")
        prompt = template.render(
            RESUME_JSON=resume_json,
            PARSED_JD_JSON=parsed_jd.model_dump_json(indent=2),
            COMPANY_RECON_JSON=company_recon.model_dump_json(indent=2)
        )
        return provider.complete_text(prompt).strip()
    except LLMUnavailable:
        # Fallback to a basic template if the provider is unavailable
        template = TEMPLATE_ENV.get_template("cover_letter.md")
        return template.render(
            role_title=parsed_jd.role_title,
            company="the company",
            variant_summary="Senior SDET / QA automation engineer",
            top_matches=[],
        ).strip()
