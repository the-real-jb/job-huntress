"""Deterministic, regex-based red-flag detection for a parsed job posting.

Pure, dependency-free logic: no I/O, no network, no LLM calls, no scam
database lookups, no employer verification. `detect_red_flags` scans the raw
posting text plus a handful of parsed fields for patterns that correlate
with scams or time-wasters, and derives a `RiskLevel` and `Recommendation`
from what it finds. Every pattern is scoped to avoid firing on ordinary,
benign phrasing -- a warning that fires on every posting trains the user to
ignore the warnings that matter, which is worse than no warning at all.

Two risk tiers:

- High risk (`_HIGH_RISK_PATTERNS`): the posting asks the applicant to send
  money, banking details, or other sensitive financial information. These
  are the patterns that matter most -- an actual scam signal, not a
  style preference -- so they lean toward covering common phrasing
  variations (fee wording, payment verbs, untraceable payment methods)
  rather than a single narrow string.
- Medium risk (`_MEDIUM_RISK_PATTERNS`): legitimate-but-costly requirements
  (mandatory unpaid relocation, deep research work, unrealistic scope, a
  citizenship/clearance requirement) that are worth surfacing but are not
  evidence of fraud.

Several medium-risk patterns are deliberately narrower than a naive keyword
match would be, because the naive version misfires on common, benign
phrasing:

- "relocation assistance available" is a perk, not a burden. Only a
  relocation that is explicitly mandatory ("must relocate", "required to
  relocate") or unpaid ("at your own expense") is flagged.
- "PhD a plus" is an optional credential. Only "PhD required" (or
  independent research-scientist / publish-papers language, which signals
  the role itself is research work regardless of degree phrasing) is
  flagged.

The high-risk payment patterns are written so ordinary compensation
language cannot trigger them: "we pay $200 per day" contains neither a
fee noun nor a payment-request verb ("send", "wire", "transfer", ...), so
it never reads as "send $200". Likewise, banking-detail patterns require
an explicit ask (account/routing numbers, SSN, card details) or an
urgent, same-day demand for direct deposit -- not the ordinary "we offer
direct deposit" payroll-benefits phrasing every legitimate posting can
contain.

Peer-to-peer payment apps (PayPal, Venmo, Zelle, cash apps, e-transfer)
get the same directional treatment as "pay" and "deposit": these rails
are just as commonly used *company-to-candidate* (reimbursements, gig
payroll, stipends -- "We will Venmo you $50 for your travel stipend") as
applicant-to-scammer, so the mere co-occurrence of an app name and a
dollar figure is not, by itself, evidence of anything.

Two earlier attempts at this got it wrong in opposite directions.
Enumerating "directed" request verbs (`<app> us/me`, `pay ... via <app>`)
first missed common bare-imperative scam phrasing ("Venmo $100 to this
account") because that list of verbs is inherently incomplete, and then,
when "pay" was added to close that gap, it caught ordinary gig-payroll
prose ("we pay contractors via PayPal") because "pay" is direction-neutral.
Enumerating request phrasings is the wrong axis entirely: any verb list
either misses a real request or catches a real paycheck.

The fix is to invert the check onto *who receives the money*, per
sentence:

1. `_PAYMENT_APP_AMOUNT_PATTERN` is deliberately broad -- an app name
   within a short window of a dollar amount, in either order ("Venmo
   $100" or "$200 via PayPal"). This alone would over-flag every
   company-to-candidate use of these apps.
2. `_RECIPIENT_MARKER_PATTERN` looks, in the *same sentence*, for
   language that marks the candidate as the recipient rather than the
   payer: the app immediately followed by "you" ("Venmo **you** $50"), a
   first-person company-as-payer construction ("we pay", "we will pay",
   "we reimburse", "we will send you", "we use `<app>` to"), or a
   payment-to-candidate noun ("reimburse[ment]", "stipend", "payroll",
   "paid via/through").
3. `_requests_payment_via_app` flags a sentence only if the broad trigger
   fires *and* no recipient marker is present in that same sentence --
   sentence-scoped, not document-scoped, so a benign "we use PayPal to
   reimburse expenses" sentence elsewhere in a posting cannot neutralize
   an actual scam request in a different sentence.
"""

import re

from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import ParsedJob
from app.domain.scoring import FitResult, RedFlagResult
from app.scoring.scoring_rules import ScoringRules

# A fee tied to one of these nouns (or an outright "security deposit") is a
# payment request regardless of which verb introduces it ("pay a
# processing fee", "there is an application fee", ...).
_FEE_PATTERN = re.compile(
    r"\b(?:application|processing|training|onboarding|registration|administrative|"
    r"background[- ]check|starter[- ]kit|equipment|verification)\s+fee\b"
    r"|\bsecurity\s+deposit\b",
    re.IGNORECASE,
)

# A payment-request verb followed, within a short window, by a dollar
# amount. "deposit" is deliberately excluded here (unlike in _FEE_PATTERN's
# "security deposit") because "we will deposit $500 into your account" is
# ordinary, legitimate payroll phrasing with the money flowing the other
# direction; only bare "pay"/"send"/"transfer"/etc. plus "$" is treated as
# a request *from* the applicant. "pay" itself is deliberately excluded --
# it is direction-neutral ("we pay $200 per day" is ordinary compensation
# language) unlike "send"/"wire"/"mail"/"transfer", which are imperative
# verbs overwhelmingly aimed at the reader in this context. Peer-to-peer
# app names (PayPal, Venmo, Zelle, cash apps) are deliberately NOT in this
# list -- see `_PAYMENT_APP_AMOUNT_PATTERN` / `_RECIPIENT_MARKER_PATTERN`
# below for why they need a recipient-aware check instead of a verb list.
_PAYMENT_VERB_PATTERN = re.compile(
    r"\b(?:send|wire|mail|transfer)\b[^.\n]{0,40}\$\s?\d",
    re.IGNORECASE,
)

# Broad, deliberately over-inclusive: an app name within a short window of
# a dollar amount, in either order. On its own this matches plenty of
# ordinary payroll prose too -- see `_RECIPIENT_MARKER_PATTERN`, which is
# what actually decides whether a given sentence is flagged.
_PAYMENT_APP_AMOUNT_PATTERN = re.compile(
    r"\b(?:venmo|zelle|paypal|cash\s?app|e-?transfer)\b[^.\n]{0,40}\$\s?\d"
    r"|\$\s?\d[^.\n]{0,40}\b(?:venmo|zelle|paypal|cash\s?app|e-?transfer)\b",
    re.IGNORECASE,
)

# Marks the candidate as the *recipient* of the money, not the payer.
# Presence of any of these in the same sentence as a
# `_PAYMENT_APP_AMOUNT_PATTERN` match means that sentence is not a payment
# request from the applicant.
_RECIPIENT_MARKER_PATTERN = re.compile(
    r"\b(?:venmo|zelle|paypal|cash\s?app|e-?transfer)\s+you\b(?:\s+the\b)?"
    r"|\bwe\s+(?:pay|will\s+pay|reimburse|will\s+send\s+you)\b"
    r"|\bwe\s+use\s+(?:venmo|zelle|paypal|cash\s?app|e-?transfer)\s+to\b"
    r"|\breimburse(?:ment)?\b|\bstipend\b|\bpayroll\b|\bpaid\s+(?:via|through)\b",
    re.IGNORECASE,
)

# Sentences are split on terminal punctuation or a newline so that a
# recipient marker in one sentence of a posting cannot suppress an actual
# payment request made in a different sentence of the same posting.
_SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])\s+|\n+")


def _sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT_PATTERN.split(text) if s.strip()]


def _requests_payment_via_app(text: str) -> bool:
    """Return whether any sentence of `text` asks the applicant to pay via
    a peer-to-peer app, as opposed to describing the app as a rail the
    company uses to pay the candidate."""
    return any(
        _PAYMENT_APP_AMOUNT_PATTERN.search(sentence)
        and not _RECIPIENT_MARKER_PATTERN.search(sentence)
        for sentence in _sentences(text)
    )


# Untraceable payment methods are a classic, hard-to-evade scam signal on
# their own -- no dollar amount needs to appear nearby.
_UNTRACEABLE_PAYMENT_PATTERN = re.compile(
    r"\b(?:western\s+union|money\s+order|gift\s+cards?)\b", re.IGNORECASE
)

# Requests for banking/identity details. "direct deposit" alone is not
# flagged -- only when paired with same-day urgency, since ordinary payroll
# benefits language ("we offer direct deposit") must not read as a scam.
_BANKING_PATTERN = re.compile(
    r"bank\s+(?:account|details)|checking\s+account|routing\s+number|wire\s+transfer|"
    r"social\s+security\s+number|\bssn\b|card\s+number|\bcvv\b|"
    r"direct\s+deposit\s+(?:today|now|immediately|right\s+away)",
    re.IGNORECASE,
)

_HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (_FEE_PATTERN, "Requests payment from the applicant"),
    (_PAYMENT_VERB_PATTERN, "Requests payment from the applicant"),
    (_UNTRACEABLE_PAYMENT_PATTERN, "Requests payment via an untraceable method"),
    (_BANKING_PATTERN, "Requests banking or other sensitive personal information"),
]

# Mandatory or unpaid relocation only -- "relocation assistance/package"
# offers are a perk and must not match.
_RELOCATION_PATTERN = re.compile(
    r"\bmust\s+relocat\w*\b|\brequire[sd]?\s+to\s+relocat\w*\b"
    r"|\brelocat\w*\b[^.]{0,40}\bown\s+expense\b",
    re.IGNORECASE,
)

# "PhD required" or research-scientist/publish-papers language -- not a
# bare "PhD" mention, which also matches "PhD a plus" / "PhD preferred".
_PHD_REQUIRED_PATTERN = re.compile(
    r"\bph\.?d\.?\b[^.]{0,20}\brequired\b|\brequired\b[^.]{0,20}\bph\.?d\.?\b",
    re.IGNORECASE,
)
_RESEARCH_WORK_PATTERN = re.compile(
    r"\bnovel\s+research\b|\bpublish(?:ing)?\s+(?:novel\s+)?papers?\b|\bresearch\s+scientist\b",
    re.IGNORECASE,
)

_MEDIUM_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (_RELOCATION_PATTERN, "Requires mandatory or unpaid relocation"),
    (_PHD_REQUIRED_PATTERN, "Requires deep ML research background"),
    (_RESEARCH_WORK_PATTERN, "Requires deep ML research background"),
    (
        re.compile(r"unlimited\s+overtime|rockstar|ninja|wear\s+many\s+hats", re.IGNORECASE),
        "Unrealistic or inflated requirements",
    ),
    (
        re.compile(
            r"\b(?:us\s+citizen(?:ship)?\s+required|security\s+clearance|ts/sci)\b",
            re.IGNORECASE,
        ),
        "May require unsupported clearance or visa status",
    ),
]


def _company_extraction_was_attempted(job: ParsedJob) -> bool:
    """Return whether company extraction was ever attempted for `job`.

    `parse_job` genuinely attempts company extraction (a labelled
    `Company:` line, or a `<Company> — <City>, <ST>` line verified via
    `parse_location`) and only records an `ExtractionNote(field="company")`
    when that attempt fails to find either form -- the note then carries
    the default `attempted=True`, exactly like a missing `location` or
    `compensation`. `ExtractionNote.attempted=False` remains available as
    an explicit "never even looked" escape hatch for a `ParsedJob`
    constructed some other way, so this flag does not fire unconditionally
    on every posting; it fires only when extraction was attempted and
    genuinely came up empty. The structural `note.attempted` field -- not
    the free-text `reason` prose, which may be reworded -- is what a
    caller should rely on here, never string-matching `reason`.
    """
    return not any(
        note.field == "company" and not note.attempted for note in job.extraction_notes
    )


def detect_red_flags(job: ParsedJob, fit: FitResult, rules: ScoringRules) -> RedFlagResult:
    """Scan `job` for scam/time-waster signals and derive a recommendation.

    Never raises on empty or minimal input: every check tolerates absent
    text, compensation, or extraction notes. A given flag label is added at
    most once even if multiple patterns for it match, so a posting that
    trips two payment-request patterns reports one flag, not two.
    """
    text = job.description_raw
    flags: list[str] = []
    risk = RiskLevel.LOW

    def _add(label: str) -> None:
        if label not in flags:
            flags.append(label)

    for pattern, label in _HIGH_RISK_PATTERNS:
        if pattern.search(text):
            _add(label)
            risk = RiskLevel.HIGH

    # Sentence-scoped, not a simple pattern/label pair, because deciding
    # whether a peer-to-peer-app + dollar-amount match is a scam request
    # requires checking who the *recipient* marker in that same sentence
    # names -- see `_requests_payment_via_app`.
    if _requests_payment_via_app(text):
        _add("Requests payment from the applicant")
        risk = RiskLevel.HIGH

    for pattern, label in _MEDIUM_RISK_PATTERNS:
        if pattern.search(text):
            _add(label)
            if risk is RiskLevel.LOW:
                risk = RiskLevel.MEDIUM

    comp = job.compensation
    # `comp.max_hourly or comp.min_hourly` would treat an explicit 0.0 rate
    # as missing and silently fall back to the other field -- the same
    # falsy-zero bug already fixed in compensation_parser.py and
    # fit_score.py. An explicit `is not None` check honors a real (if bad)
    # 0.0 value instead of masking it.
    rate = comp.max_hourly if comp.max_hourly is not None else comp.min_hourly
    if rate is not None and rate < rules.rate_floor:
        _add(f"Compensation ${rate:.0f}/hr is below the ${rules.rate_floor:.0f}/hr floor")
        if risk is RiskLevel.LOW:
            risk = RiskLevel.MEDIUM

    # Deviation from the brief: raise the missing-company flag only when
    # company extraction was actually attempted and came up empty.
    # `parse_job` genuinely attempts company extraction (see
    # `app.parsing.job_parser`) but only for two narrow, structured forms,
    # so plenty of real postings still leave `job.company` as `None` --
    # this flag is meant to fire for exactly those, not for a job whose
    # company was never looked for at all. See
    # `_company_extraction_was_attempted`.
    if not job.company and _company_extraction_was_attempted(job):
        _add("No company name identified")

    if risk is RiskLevel.HIGH:
        recommendation = Recommendation.SKIP
    elif risk is RiskLevel.MEDIUM or fit.grade in (Grade.C, Grade.D):
        recommendation = Recommendation.INVESTIGATE
    else:
        recommendation = Recommendation.APPLY

    return RedFlagResult(red_flags=flags, risk_level=risk, recommendation=recommendation)
