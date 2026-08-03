from app.documents.jd_parser import JDParserOutput, parse_job_description
from app.llm.provider import NullProvider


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
