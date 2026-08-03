from app.documents.company_recon import (
    CashflowRiskHeatmap,
    CompanyHealthAssessment,
    CompanyReconOutput,
    FinancialOutlook,
    SocialMediaPresence,
    run_company_recon,
)
from app.llm.provider import NullProvider


class FakeStructuredProvider:
    """Minimal fake LLMProvider that hands back a preset structured
    result, mirroring the FakeProvider pattern in
    tests/unit/test_message_generators.py."""

    def __init__(self, result: CompanyReconOutput) -> None:
        self.result = result

    def complete_text(self, prompt: str) -> str:
        raise AssertionError("complete_text should not be called by run_company_recon")

    def complete_structured(
        self, prompt: str, schema: type[CompanyReconOutput]
    ) -> CompanyReconOutput:
        assert schema is CompanyReconOutput
        return self.result


FULLY_GROUNDED = CompanyReconOutput(
    mission_and_value_prop="Builds developer tooling.",
    mission_and_value_prop_basis="general knowledge (training data, may be outdated)",
    culture_and_environment="Engineering-led culture, historically.",
    culture_and_environment_basis="general knowledge (training data, may be outdated)",
    financial_outlook=FinancialOutlook(
        status="Public", summary="Historically profitable.", basis="general knowledge"
    ),
    cashflow_risk_heatmap=CashflowRiskHeatmap(
        risk_level="Low", analysis="Large cash reserves historically.", basis="general knowledge"
    ),
    social_media_presence=SocialMediaPresence(
        platforms_active=["LinkedIn"], sentiment_and_engagement="Active.", basis="general knowledge"
    ),
    pressing_business_context=["Long-established market leader in its category."],
    company_health_assessment=CompanyHealthAssessment(
        rating="Strong", justification="Long track record.", basis="general knowledge"
    ),
    information_needed=["Check current Glassdoor rating", "Confirm most recent earnings call"],
)

# The whole point of the reframe: a response with nothing groundable still
# validates, because every assertive field is optional and the model is
# allowed to decline rather than invent.
NOTHING_GROUNDED = CompanyReconOutput(
    mission_and_value_prop="No reliable information available",
    mission_and_value_prop_basis="no information available",
    culture_and_environment="No reliable information available",
    culture_and_environment_basis="no information available",
    information_needed=[
        "Confirm most recent funding round on Crunchbase",
        "Check current Glassdoor rating and recent reviews",
        "Look for the most recent earnings call or 10-Q if public",
    ],
)


def test_run_company_recon_returns_model_on_success():
    result = run_company_recon("Acme Corp", "SDET", FakeStructuredProvider(FULLY_GROUNDED))
    assert result == FULLY_GROUNDED
    assert result is not None
    assert result.information_needed


def test_run_company_recon_returns_none_when_llm_unavailable():
    result = run_company_recon("Acme Corp", "SDET", NullProvider())
    assert result is None


def test_assertive_fields_are_optional_and_default_to_none():
    assert NOTHING_GROUNDED.financial_outlook is None
    assert NOTHING_GROUNDED.cashflow_risk_heatmap is None
    assert NOTHING_GROUNDED.social_media_presence is None
    assert NOTHING_GROUNDED.company_health_assessment is None
    assert NOTHING_GROUNDED.pressing_business_context == []
    # information_needed is the one field that must always be populated.
    assert len(NOTHING_GROUNDED.information_needed) > 0


def test_company_recon_output_round_trips_through_json_when_fully_grounded():
    round_tripped = CompanyReconOutput.model_validate_json(FULLY_GROUNDED.model_dump_json())
    assert round_tripped == FULLY_GROUNDED


def test_company_recon_output_round_trips_through_json_when_nothing_grounded():
    round_tripped = CompanyReconOutput.model_validate_json(NOTHING_GROUNDED.model_dump_json())
    assert round_tripped == NOTHING_GROUNDED
