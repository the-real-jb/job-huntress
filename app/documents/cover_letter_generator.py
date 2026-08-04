"""Cover-letter drafting with optional LLM output.

`generate_cover_letter` mirrors `recruiter_message_generator.py`: it catches
`LLMUnavailable` and uses the validated job and resume-variant models to render
`templates/cover_letter.md`.

`generate_recon_cover_letter` receives unvalidated resume JSON instead of a
validated candidate model. It therefore returns `None` when the LLM is
unavailable rather than substituting fixed identity or experience claims that
may not be supported by the supplied resume.

Nothing here sends anything: any returned string is a draft for a human to
review and send manually.
"""

import logging

from app.documents.company_recon import CompanyReconOutput
from app.documents.jd_parser import JDParserOutput
from app.documents.templates import TEMPLATE_ENV
from app.domain.job import ParsedJob
from app.domain.variants import ResumeVariant
from app.llm.prompts import cover_letter_prompt
from app.llm.provider import LLMNotConfigured, LLMProvider, LLMUnavailable

logger = logging.getLogger(__name__)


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
    """Generate a recon-aware draft, or `None` when safe generation is unavailable."""
    try:
        template = TEMPLATE_ENV.get_template("recon_cover_letter_prompt.md")
        prompt = template.render(
            RESUME_JSON=resume_json,
            PARSED_JD_JSON=parsed_jd.model_dump_json(indent=2),
            COMPANY_RECON_JSON=company_recon.model_dump_json(indent=2)
        )
        return provider.complete_text(prompt).strip()
    except LLMNotConfigured:
        return None
    except LLMUnavailable as exc:
        logger.warning("Recon-aware cover-letter generation unavailable: %s", exc)
        return None
