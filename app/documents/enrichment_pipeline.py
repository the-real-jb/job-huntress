"""Optional prompt-backed enrichment pipeline for cover-letter drafts.

`CompanyReconOutput.information_needed` is, by that module's own account,
"the feature: it turns a fabrication surface into a research checklist."
An earlier version of `generate_enriched_cover_letter` returned only the
letter string and let the `CompanyReconOutput` -- checklist included -- go
out of scope, so the human never saw the list they were meant to act on.
`EnrichmentResult` carries both onward so a caller (see
`app.documents.application_packet.build_packet`) can render the checklist
alongside the letter instead of discarding it.
"""

from pydantic import BaseModel

from app.documents.company_recon import run_company_recon
from app.documents.cover_letter_generator import generate_recon_cover_letter
from app.documents.jd_parser import parse_job_description
from app.llm.provider import LLMProvider


class EnrichmentResult(BaseModel):
    """A recon-aware cover-letter draft plus the human's research checklist."""

    cover_letter: str
    information_needed: list[str]


def generate_enriched_cover_letter(
    raw_job_description: str,
    company_name: str,
    resume_json: str,
    provider: LLMProvider,
) -> EnrichmentResult | None:
    """Generate a draft after enriching the job and company with an optional LLM.

    Returns `None` -- never raises -- when any stage is unavailable (no LLM
    configured, or a configured LLM call failed): callers must treat that
    as "enrichment unavailable" and degrade, the same as every other
    optional LLM-backed step in this project.
    """
    parsed_jd = parse_job_description(raw_job_description, provider)
    if parsed_jd is None:
        return None

    company_recon = run_company_recon(company_name, parsed_jd.role_title, provider)
    if company_recon is None:
        return None

    cover_letter = generate_recon_cover_letter(parsed_jd, company_recon, resume_json, provider)
    if cover_letter is None:
        return None

    return EnrichmentResult(
        cover_letter=cover_letter, information_needed=company_recon.information_needed
    )
