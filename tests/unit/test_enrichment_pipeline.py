from pydantic import BaseModel

from app.documents.company_recon import CompanyReconOutput
from app.documents.enrichment_pipeline import EnrichmentResult, generate_enriched_cover_letter
from app.documents.jd_parser import JDParserOutput
from app.llm.provider import LLMProvider, LLMUnavailable, NullProvider

RAW_JOB_DESCRIPTION = "Principal Quality Engineer focused on safe AI deployments."
COMPANY_NAME = "Signal Forge"
RESUME_JSON = '{"name":"JB","skills":["Python","Playwright"]}'

PARSED_JD = JDParserOutput(
    role_title="Principal Quality Engineer",
    seniority_level="Principal",
    work_model="Remote",
    salary_range=None,
    industry_domain="Developer tooling",
    core_responsibilities=["Own deployment quality"],
    must_have_skills=["Python", "Playwright"],
    nice_to_have_skills=["LLM evaluation"],
    years_experience_required=None,
    cultural_values_mentioned=["safety"],
    benefits_and_perks=[],
    clearance_or_visa_requirements=None,
)

COMPANY_RECON = CompanyReconOutput(
    mission_and_value_prop="Builds safe deployment tooling.",
    mission_and_value_prop_basis="general knowledge from training data, may be outdated",
    culture_and_environment="No reliable information available",
    culture_and_environment_basis="no information available",
    information_needed=["Verify the current product roadmap"],
)


def _generate_enriched_cover_letter(provider: LLMProvider) -> EnrichmentResult | None:
    return generate_enriched_cover_letter(
        RAW_JOB_DESCRIPTION,
        COMPANY_NAME,
        RESUME_JSON,
        provider,
    )


class PipelineProvider:
    """Fake only the external LLM boundary while exercising all real pipeline stages."""

    def __init__(self, unavailable_at: str | None = None) -> None:
        self.unavailable_at = unavailable_at
        self.stages: list[str] = []

    def complete_structured(self, prompt: str, schema: type[BaseModel]) -> BaseModel:
        if schema is JDParserOutput:
            self.stages.append("jd_parser")
            assert RAW_JOB_DESCRIPTION in prompt
            if self.unavailable_at == "jd_parser":
                raise LLMUnavailable("JD enrichment unavailable")
            return PARSED_JD

        if schema is CompanyReconOutput:
            self.stages.append("company_recon")
            assert COMPANY_NAME in prompt
            assert PARSED_JD.role_title in prompt
            if self.unavailable_at == "company_recon":
                raise LLMUnavailable("Company recon unavailable")
            return COMPANY_RECON

        raise AssertionError(f"Unexpected structured schema: {schema}")

    def complete_text(self, prompt: str) -> str:
        self.stages.append("cover_letter")
        assert RESUME_JSON in prompt
        assert f'"role_title": "{PARSED_JD.role_title}"' in prompt
        assert f'"mission_and_value_prop": "{COMPANY_RECON.mission_and_value_prop}"' in prompt
        if self.unavailable_at == "cover_letter":
            raise LLMUnavailable("Cover-letter generation unavailable")
        return "Tailored cover-letter draft"


def test_pipeline_passes_each_stage_output_to_the_next_stage():
    provider = PipelineProvider()

    result = _generate_enriched_cover_letter(provider)

    assert result == EnrichmentResult(
        cover_letter="Tailored cover-letter draft",
        information_needed=COMPANY_RECON.information_needed,
    )
    assert provider.stages == ["jd_parser", "company_recon", "cover_letter"]


def test_pipeline_result_carries_the_research_checklist_forward():
    """`information_needed` is `CompanyReconOutput`'s whole point (see its
    module docstring): a checklist of what the candidate should verify
    themselves rather than the model inventing it. The pipeline must not
    let it fall out of scope along with the intermediate `CompanyReconOutput`."""
    provider = PipelineProvider()

    result = _generate_enriched_cover_letter(provider)

    assert result is not None
    assert result.information_needed == ["Verify the current product roadmap"]


def test_pipeline_returns_none_with_no_api_key():
    assert _generate_enriched_cover_letter(NullProvider()) is None


def test_pipeline_stops_when_jd_enrichment_is_unavailable():
    provider = PipelineProvider(unavailable_at="jd_parser")

    result = _generate_enriched_cover_letter(provider)

    assert result is None
    assert provider.stages == ["jd_parser"]


def test_pipeline_stops_before_cover_letter_when_company_recon_is_unavailable():
    provider = PipelineProvider(unavailable_at="company_recon")

    result = _generate_enriched_cover_letter(provider)

    assert result is None
    assert provider.stages == ["jd_parser", "company_recon"]


def test_pipeline_returns_none_when_cover_letter_generation_is_unavailable():
    provider = PipelineProvider(unavailable_at="cover_letter")

    result = _generate_enriched_cover_letter(provider)

    assert result is None
    assert provider.stages == ["jd_parser", "company_recon", "cover_letter"]
