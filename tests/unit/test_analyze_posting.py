from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.documents.resume_variant_selector import load_variants
from app.domain.content_hash import canonical_json_hash
from app.domain.job import RawSource
from app.scoring.scoring_rules import load_rules
from app.services.analyze_posting import analyze_posting

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid, 2 days onsite. W2 contract.
Rate: $75/hr
You will own LLM evaluation, RAG validation, and hallucination testing. Playwright and API
testing experience required. CI/CD via GitHub Actions. Fintech client, SOC 2 environment.
"""


@pytest.fixture
def rules():
    return load_rules()


@pytest.fixture
def variants():
    return load_variants()


def raw_posting() -> RawSource:
    return RawSource(
        source="demo",
        source_url="https://jobs.example/ai-quality-engineer",
        raw_text=POSTING,
        fetched_at=datetime(2026, 8, 16, tzinfo=UTC),
    )


def test_analyze_posting_returns_four_versioned_finding_drafts(rules, variants) -> None:
    result = analyze_posting(raw_posting(), rules, variants)

    assert [finding.kind for finding in result.findings] == [
        "job.parsed",
        "job.fit",
        "job.risk",
        "resume.variant",
    ]
    assert result.lead.fit_score == result.fit.total
    assert all(finding.producer_version == "1.0.0" for finding in result.findings)


def test_canonical_json_hash_is_key_order_independent() -> None:
    assert canonical_json_hash({"b": 2, "a": 1}) == canonical_json_hash({"a": 1, "b": 2})


def test_analysis_is_deterministic(rules, variants) -> None:
    first = analyze_posting(raw_posting(), rules, variants)
    second = analyze_posting(raw_posting(), rules, variants)

    assert first.model_dump(exclude={"lead": {"id"}}) == second.model_dump(
        exclude={"lead": {"id"}}
    )


def test_analysis_applies_explicit_company_and_role_overrides(rules, variants) -> None:
    result = analyze_posting(
        raw_posting(),
        rules,
        variants,
        company="Verified Employer",
        role_title="Verified QA Role",
    )

    assert result.parsed_job.company == result.lead.company == "Verified Employer"
    assert result.parsed_job.role_title == result.lead.role_title == "Verified QA Role"


def test_finding_drafts_are_immutable(rules, variants) -> None:
    finding = analyze_posting(raw_posting(), rules, variants).findings[0]

    with pytest.raises(ValidationError):
        finding.kind = "changed"


def test_analysis_repeated_input_is_fully_deterministic(rules, variants) -> None:
    raw = RawSource(
        source="demo",
        source_url="https://jobs.example/ai-quality-engineer",
        raw_text=POSTING,
        fetched_at=datetime(2026, 8, 3, 12, 30, tzinfo=UTC),
    )

    first = analyze_posting(raw, rules, variants)
    second = analyze_posting(raw, rules, variants)

    assert first.model_dump() == second.model_dump()
    assert first.lead.date_found.isoformat() == "2026-08-03"


def test_analysis_output_rejects_nested_mutation(rules, variants) -> None:
    result = analyze_posting(raw_posting(), rules, variants)

    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.findings[0].payload["description_raw"] = "changed"
    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.findings[0].payload["matched_skills"]["ai_llm"].append("changed")
    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.parsed_job.matched_skills["ai_llm"].append("changed")
    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.fit.components[0].matched_terms.append("changed")
    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.risk.red_flags.append("changed")
    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.lead.red_flags.append("changed")
    with pytest.raises((TypeError, AttributeError, ValidationError)):
        result.lead.source = "changed"
