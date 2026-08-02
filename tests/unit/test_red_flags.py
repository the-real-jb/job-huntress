from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import Compensation, ParsedJob, RawSource
from app.domain.scoring import FitResult
from app.parsing.job_parser import parse_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import load_rules


def make(text: str, **overrides) -> ParsedJob:
    defaults = dict(description_raw=text, description_clean=text, company="Acme")
    defaults.update(overrides)
    return ParsedJob(**defaults)


NEUTRAL_FIT = FitResult(total=75, grade=Grade.B, components=[])


def test_flags_payment_request_as_high_risk():
    job = make("Please send a $200 processing fee to begin onboarding.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("payment" in f.lower() for f in result.red_flags)
    assert result.risk_level is RiskLevel.HIGH
    assert result.recommendation is Recommendation.SKIP


def test_flags_banking_information_request():
    job = make("Provide your bank account and routing number to set up direct deposit today.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.risk_level is RiskLevel.HIGH


def test_flags_rate_below_floor():
    job = make("Rate is $25/hr", compensation=Compensation(min_hourly=25.0))
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("below" in f.lower() for f in result.red_flags)


def test_flags_missing_company_name():
    """Constructed directly with company=None and no extraction_notes at all --
    this is the "attempted and failed" case (no note marking company as
    never-attempted exists), so the flag must fire."""
    job = make("Great opportunity available now.", company=None)
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("company" in f.lower() for f in result.red_flags)


def test_flags_relocation_requirement():
    job = make("Candidate must relocate to Seattle at own expense.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("relocat" in f.lower() for f in result.red_flags)


def test_flags_deep_ml_research_with_no_qa_relevance():
    job = make("PhD required. Publish novel research on transformer architectures.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("research" in f.lower() for f in result.red_flags)


def test_clean_posting_has_no_flags():
    job = make("W2 contract for a Senior SDET. Remote US. $70/hr. Playwright and API testing.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW
    assert result.recommendation is Recommendation.APPLY


# --- Company-flag suppression (required deviation from the brief) ---


def test_real_parse_job_output_does_not_carry_spurious_company_flag():
    """`parse_job` never attempts company extraction -- every rules-parsed
    job has `company is None` plus an ExtractionNote(field="company",
    attempted=False). The missing-company flag must not fire for this
    case, or it would fire on 100% of postings."""
    job = parse_job(
        RawSource(source="manual", raw_text="Senior SDET. Remote. $70/hr."), load_rules()
    )
    assert job.company is None
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert not any("company" in f.lower() for f in result.red_flags)


# --- False-positive judgment calls ---


def test_relocation_assistance_offered_is_not_flagged():
    """A perk, not a burden: relocation assistance/package language must not
    read the same as a mandatory, unpaid relocation requirement."""
    job = make("Relocation assistance available for the right candidate.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert not any("relocat" in f.lower() for f in result.red_flags)


def test_phd_as_a_plus_is_not_flagged():
    """An optional credential, not a requirement -- must not read the same
    as 'PhD required' or a research-heavy role."""
    job = make("Experience with distributed systems required. PhD a plus.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert not any("research" in f.lower() for f in result.red_flags)


def test_legitimate_daily_rate_does_not_read_as_payment_request():
    """'we pay $200 per day' must never be mistaken for 'send $200' -- the
    money is flowing to the applicant, not from them."""
    job = make("This W2 contract role, we pay $200 per day plus benefits.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW


def test_offering_direct_deposit_for_payroll_is_not_flagged():
    """Direct deposit is a completely ordinary payroll mechanism; only an
    urgent, same-day demand for it alongside banking details is a signal."""
    job = make("We offer direct deposit and a 401k match.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []


def test_zero_dollar_rate_is_flagged_as_below_floor():
    """An explicit 0.0 rate is real (if bad) data, not missing data --
    `rate` must be read with `is not None`, not `or`, or a real 0.0 would
    be silently treated as absent and never flagged."""
    job = make("Volunteer stipend role.", compensation=Compensation(min_hourly=0.0))
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("below" in f.lower() for f in result.red_flags)


def test_gift_card_payment_request_is_high_risk():
    """A classic, hard-to-evade scam signal that ordinary fee-word phrasing
    does not cover."""
    job = make("To secure your position, please purchase $100 in gift cards and send the codes.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.risk_level is RiskLevel.HIGH


def test_empty_posting_does_not_raise():
    job = make("")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW
    assert result.recommendation is Recommendation.APPLY


# --- Peer-to-peer payment apps must be direction-aware (code review finding) ---


def test_paypal_reimbursement_to_candidate_is_not_flagged():
    """PayPal is just as commonly a company-to-candidate rail (expense
    reimbursement) as an applicant-to-scammer one. A bare app name next to
    a dollar figure must not be mistaken for a payment request, the same
    way 'we pay $200 per day' must not be."""
    job = make("We use PayPal to reimburse travel expenses up to $50.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW


def test_venmo_stipend_to_candidate_is_not_flagged():
    """Same reasoning as the PayPal reimbursement case, for a gig-payroll
    stipend paid via Venmo."""
    job = make("We will Venmo you $50 for your first week travel stipend.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW


def test_applicant_directed_paypal_request_is_still_high_risk():
    """An explicit ask directed at the applicant -- 'send $X via PayPal' --
    must still be caught; only the undirected, bare co-occurrence of app
    name and dollar figure was the false-positive risk."""
    job = make("Send $200 via PayPal to reserve your training slot.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.risk_level is RiskLevel.HIGH
    assert result.recommendation is Recommendation.SKIP


def test_venmo_us_directed_request_is_high_risk():
    """The other directed form: the app name used as an imperative verb
    aimed at the reader ('Venmo us $X')."""
    job = make("Venmo us $50 today to hold your spot in the training cohort.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.risk_level is RiskLevel.HIGH


def test_bare_transfer_verb_with_dollar_amount_is_high_risk():
    """'transfer' is a plausible evasion of the 'send'/'wire' verb list and
    is distinct from the 'wire transfer' phrase _BANKING_PATTERN already
    catches -- it must be caught as a bare payment-request verb too."""
    job = make("Please transfer $200 to this account to begin.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.risk_level is RiskLevel.HIGH


# --- Recommendation derivation for a weak grade at LOW risk ---


def test_low_risk_but_poor_grade_is_investigate_not_apply():
    """The recommendation derivation is `HIGH -> SKIP; MEDIUM or a C/D grade
    -> INVESTIGATE; else APPLY` -- this exercises the branch where risk is
    LOW (no flags at all) but the fit grade alone still forces INVESTIGATE.
    Every other test in this module uses NEUTRAL_FIT (Grade.B), so this
    branch was previously untested."""
    job = make("W2 contract for a Senior SDET. Remote US. $70/hr. Playwright and API testing.")
    poor_fit = FitResult(total=30, grade=Grade.D, components=[])
    result = detect_red_flags(job, poor_fit, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW
    assert result.recommendation is Recommendation.INVESTIGATE
