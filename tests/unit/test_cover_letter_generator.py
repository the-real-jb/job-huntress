from app.documents.cover_letter_generator import generate_recon_cover_letter
from app.documents.templates import TEMPLATE_ENV
from app.llm.provider import LLMFailed, NullProvider
from tests.unit.test_enrichment_pipeline import COMPANY_RECON, PARSED_JD

RESUME_JSON = '{"name": "JB", "skills": ["Python"]}'


def test_recon_cover_letter_prompt_scopes_unverified_recall_to_the_whole_letter():
    """Regression for the CRITICAL finding: instruction 1 (the Hook) used to
    be the only place the prompt forbade asserting `pressing_business_context`
    (or any unverified-recall `_basis` field) as confirmed fact. A model
    could fully comply with instruction 1 and still write it into paragraph
    two (the Pitch) or three (the Culture) as if it were verified. The
    constraint must now be stated as a rule governing the whole letter, and
    each of instructions 2 and 3 must restate it -- not just instruction 1.
    """
    template = TEMPLATE_ENV.get_template("recon_cover_letter_prompt.md")
    rendered = template.render(
        RESUME_JSON="{}", PARSED_JD_JSON="{}", COMPANY_RECON_JSON="{}"
    )

    assert "global rule" in rendered.lower()

    pitch_section = rendered.split("2. **The Pitch:**")[1].split("3. **The Culture:**")[0]
    culture_section = rendered.split("3. **The Culture:**")[1].split("4. **Tone")[0]
    assert "pressing_business_context" in pitch_section
    assert "pressing_business_context" in culture_section


class FailingProvider:
    """A *configured* LLM whose call failed outright -- distinct from
    `NullProvider`'s "no key configured" case."""

    def complete_text(self, prompt: str) -> str:
        raise LLMFailed("simulated refusal")

    def complete_structured(self, prompt, schema):  # noqa: ANN001, ANN201
        raise AssertionError("complete_structured should not be called")


def test_generate_recon_cover_letter_logs_warning_when_a_configured_llm_call_fails(
    warning_records,
) -> None:
    records = warning_records("app.documents.cover_letter_generator")

    result = generate_recon_cover_letter(PARSED_JD, COMPANY_RECON, RESUME_JSON, FailingProvider())

    assert result is None
    assert any(
        "Recon-aware cover-letter generation unavailable" in r.getMessage() for r in records
    )


def test_generate_recon_cover_letter_stays_silent_when_no_llm_is_configured(
    warning_records,
) -> None:
    records = warning_records("app.documents.cover_letter_generator")

    result = generate_recon_cover_letter(PARSED_JD, COMPANY_RECON, RESUME_JSON, NullProvider())

    assert result is None
    assert records == []
