import pytest

from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import Compensation, ExtractionNote, ParsedJob, RawSource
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


def test_real_parse_job_output_flags_missing_company_when_genuinely_not_found():
    """`parse_job` now genuinely attempts company extraction (a labelled

    `Company:` line, or a `<Company> — <City>, <ST>` line -- see
    `app.parsing.job_parser`). This posting has neither, so extraction
    fails and the resulting `ExtractionNote` carries the default
    `attempted=True` -- a real, failed attempt -- so the missing-company
    flag must correctly fire, not be suppressed.
    """
    job = parse_job(
        RawSource(source="manual", raw_text="Senior SDET. Remote. $70/hr."), load_rules()
    )
    assert job.company is None
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("company" in f.lower() for f in result.red_flags)


def test_missing_company_flag_is_suppressed_when_extraction_was_never_attempted():
    """The structural counterpart to `test_flags_missing_company_name`:
    when a `ParsedJob` carries an explicit `ExtractionNote(field="company",
    attempted=False)` -- the "never even looked" escape hatch
    `_company_extraction_was_attempted` exists to model -- the flag must
    stay silent even though `company` is `None`, distinguishing a
    genuinely-failed lookup (flag fires) from one that was never made
    (flag stays quiet).
    """
    job = make(
        "Great opportunity available now.",
        company=None,
        extraction_notes=[
            ExtractionNote(field="company", reason="never attempted", attempted=False)
        ],
    )
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert not any("company" in f.lower() for f in result.red_flags)


def test_real_parse_job_output_does_not_flag_company_when_found_via_remote_us_form():
    """Regression: `Northwind Analytics - Remote (US)` is the most common
    remote-posting shape and, before the company-extraction fix, was not
    recognized at all -- leaving `company=None` on an entirely ordinary
    posting and, because extraction was genuinely (if narrowly) attempted,
    incorrectly firing "No company name identified" on healthy postings.
    A warning that fires on ordinary jobs is worse than no warning at all
    (see the module docstring), so this must stay silent now that the
    company is actually found.
    """
    job = parse_job(
        RawSource(
            source="manual",
            raw_text="Senior SDET\nNorthwind Analytics - Remote (US)\nW2 contract. $70/hr.",
        ),
        load_rules(),
    )
    assert job.company == "Northwind Analytics"
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert not any("company" in f.lower() for f in result.red_flags)


def test_real_parse_job_output_does_not_flag_company_when_actually_found():
    """The flag must not fire unconditionally on every `parse_job` output

    -- only on the subset where extraction genuinely failed. A posting
    with a real labelled `Company:` line must not trip it."""
    job = parse_job(
        RawSource(
            source="manual",
            raw_text="Senior SDET\nCompany: Acme Corp\nRemote. $70/hr.",
        ),
        load_rules(),
    )
    assert job.company == "Acme Corp"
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


# --- Peer-to-peer payment apps must be direction-aware, per sentence ---
#
# This pattern has regressed twice: enumerating "directed" request verbs
# first missed bare-imperative scam phrasing ("Venmo $100 to this
# account"), then adding "pay" to that list caught ordinary gig-payroll
# prose ("we pay contractors via PayPal"). The fix inverts the check onto
# who *receives* the money (see `_requests_payment_via_app`), and every
# sentence below -- both directions -- is pinned so neither failure mode
# can silently come back.

PAYMENT_APP_CASES = [
    pytest.param(
        "We use PayPal to reimburse travel expenses up to $50.",
        RiskLevel.LOW,
        id="paypal-reimburse",
    ),
    pytest.param(
        "We will Venmo you $50 for your first week travel stipend.",
        RiskLevel.LOW,
        id="venmo-you-stipend",
    ),
    pytest.param(
        "We pay contractors via PayPal every two weeks.",
        RiskLevel.LOW,
        id="we-pay-via-paypal",
    ),
    pytest.param(
        "We pay via PayPal weekly, $800/week.",
        RiskLevel.LOW,
        id="we-pay-via-paypal-with-amount",
    ),
    pytest.param(
        "Contractors are paid via Zelle, $75/hr.",
        RiskLevel.LOW,
        id="paid-via-zelle",
    ),
    pytest.param(
        "Send $200 via PayPal to reserve your training slot.",
        RiskLevel.HIGH,
        id="send-dollar-via-paypal",
    ),
    pytest.param(
        "PayPal us the $150 onboarding fee.",
        RiskLevel.HIGH,
        id="paypal-us-fee",
    ),
    pytest.param(
        "You must Venmo $100 before we schedule.",
        RiskLevel.HIGH,
        id="must-venmo-bare-imperative",
    ),
    pytest.param(
        "Venmo $100 to the address below to secure your slot.",
        RiskLevel.HIGH,
        id="venmo-dollar-bare",
    ),
    pytest.param(
        "Zelle $50 to this account to confirm your seat in training.",
        RiskLevel.HIGH,
        id="zelle-dollar-bare",
    ),
    pytest.param(
        "You will need to Venmo the recruiter $80 for the background check.",
        RiskLevel.HIGH,
        id="venmo-recruiter-bare",
    ),
]


@pytest.mark.parametrize("text, expected_risk", PAYMENT_APP_CASES)
def test_payment_app_direction_awareness(text, expected_risk):
    result = detect_red_flags(make(text), NEUTRAL_FIT, load_rules())
    assert result.risk_level is expected_risk


def test_recipient_marker_does_not_leak_across_sentences():
    """A benign 'we use PayPal to reimburse' sentence elsewhere in the same
    posting must not suppress an actual payment request made in a
    different sentence -- the recipient-marker check is sentence-scoped,
    not document-scoped."""
    job = make(
        "We use PayPal to reimburse travel expenses. "
        "Send $200 via PayPal to reserve your training slot."
    )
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
