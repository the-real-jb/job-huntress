"""Optional prompt-backed enrichment pipeline for cover-letter drafts."""

from app.documents.company_recon import run_company_recon
from app.documents.cover_letter_generator import generate_recon_cover_letter
from app.documents.jd_parser import parse_job_description
from app.llm.provider import LLMProvider


def generate_enriched_cover_letter(
    raw_job_description: str,
    company_name: str,
    resume_json: str,
    provider: LLMProvider,
) -> str | None:
    """Generate a draft after enriching the job and company with an optional LLM."""
    parsed_jd = parse_job_description(raw_job_description, provider)
    if parsed_jd is None:
        return None

    company_recon = run_company_recon(company_name, parsed_jd.role_title, provider)
    if company_recon is None:
        return None

    return generate_recon_cover_letter(parsed_jd, company_recon, resume_json, provider)
