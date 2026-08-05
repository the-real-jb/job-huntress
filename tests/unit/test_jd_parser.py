from app.documents.jd_parser import JDParserOutput, parse_job_description
from app.llm.provider import LLMFailed, NullProvider


class FakeStructuredProvider:
    """Minimal fake LLMProvider that hands back a preset structured
    result, mirroring the FakeProvider pattern in
    tests/unit/test_message_generators.py."""

    def __init__(self, result: JDParserOutput) -> None:
        self.result = result

    def complete_text(self, prompt: str) -> str:
        raise AssertionError("complete_text should not be called by parse_job_description")

    def complete_structured(self, prompt: str, schema: type[JDParserOutput]) -> JDParserOutput:
        assert schema is JDParserOutput
        return self.result


RAW_JD = "Senior AI QA Engineer, remote, Python/Playwright required."

PARSED = JDParserOutput(
    role_title="Senior AI QA Engineer",
    seniority_level="Senior",
    work_model="Remote",
    salary_range=None,
    industry_domain="Software",
    core_responsibilities=["Own test automation strategy"],
    must_have_skills=["Python", "Playwright"],
    nice_to_have_skills=["LLM evaluation"],
    years_experience_required="5+",
    cultural_values_mentioned=["ownership"],
    benefits_and_perks=["Remote-first"],
    clearance_or_visa_requirements=None,
)


def test_parse_job_description_returns_model_on_success():
    result = parse_job_description(RAW_JD, FakeStructuredProvider(PARSED))
    assert result == PARSED
    assert result is not None
    assert result.role_title == "Senior AI QA Engineer"
    assert "Python" in result.must_have_skills


def test_parse_job_description_returns_none_when_llm_unavailable():
    result = parse_job_description(RAW_JD, NullProvider())
    assert result is None


def test_seniority_level_and_industry_domain_accept_null():
    """Both fields used to be required non-null strings, forcing the model
    to guess when a posting never states a seniority level or industry --
    a fabrication, not an extraction. They must accept `None` the same way
    `salary_range` and `years_experience_required` already do."""
    result = JDParserOutput(
        role_title="SDET",
        seniority_level=None,
        work_model="Unknown",
        salary_range=None,
        industry_domain=None,
        core_responsibilities=[],
        must_have_skills=[],
        nice_to_have_skills=[],
        years_experience_required=None,
        cultural_values_mentioned=[],
        benefits_and_perks=[],
        clearance_or_visa_requirements=None,
    )
    assert result.seniority_level is None
    assert result.industry_domain is None


def test_jd_parser_prompt_instructs_leaving_unstated_fields_null():
    from app.documents.templates import TEMPLATE_ENV

    template = TEMPLATE_ENV.get_template("jd_parser_prompt.md")
    rendered = template.render(RAW_JOB_DESCRIPTION="irrelevant")
    assert "leave null" in rendered.lower()


class FailingProvider:
    """Simulates a *configured* LLM whose call failed outright (auth,
    network, refusal, unparseable response) -- distinct from `NullProvider`,
    which simulates no key being configured at all."""

    def complete_text(self, prompt: str) -> str:
        raise AssertionError("complete_text should not be called by parse_job_description")

    def complete_structured(self, prompt: str, schema: type[JDParserOutput]) -> JDParserOutput:
        raise LLMFailed("simulated 401")


def test_parse_job_description_logs_warning_when_a_configured_llm_call_fails(
    warning_records,
) -> None:
    records = warning_records("app.documents.jd_parser")

    result = parse_job_description(RAW_JD, FailingProvider())

    assert result is None
    assert any("Job description enrichment unavailable" in r.getMessage() for r in records)


def test_parse_job_description_stays_silent_when_no_llm_is_configured(warning_records) -> None:
    records = warning_records("app.documents.jd_parser")

    result = parse_job_description(RAW_JD, NullProvider())

    assert result is None
    assert records == []
