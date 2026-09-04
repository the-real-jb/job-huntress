"""End-to-end integration tests for the services layer.

These exercise the full import -> score -> packet loop the way a CLI
command eventually will: raw text in, a persisted `JobLead` out, an
exported `.md` packet on disk. Every test runs with `NullProvider` --
no API key, no network -- because the brief requires the whole loop to
work with no LLM configured at all.

Beyond the brief's own cases (Step 1 of the task-20 brief), this file adds
coverage for consistency issues the brief's reference code left open, plus
two cross-module defects a code review surfaced afterward (see the task-20
report for the full writeup):

- a re-import attempt is now audited, not silently swallowed
- `rescore` refreshes red_flags/risk_level/resume_variant/matched_keywords,
  not just fit_score/fit_grade
- `generate_packet` prefers the persisted `resume_variant` over a fresh
  recomputation when the two disagree
- `generate_packet` derives `recommendation` from the persisted
  `risk_level`/`fit_grade` instead of hardcoding `Recommendation.APPLY`
- two different postings that merely share a role_title (company is never
  parsed, and manual paste has no URL) no longer collapse into one lead
- two leads exported on the same day no longer collide onto the same
  packet filename and silently overwrite each other on disk
"""

import pytest
from sqlmodel import select

from app.documents.resume_variant_selector import load_variants
from app.domain.enums import ApplicationStatus, Grade
from app.domain.job import RawSource
from app.llm.provider import NullProvider
from app.scoring.scoring_rules import load_rules
from app.services.analyze_posting import analyze_posting
from app.services.build_packet import generate_packet
from app.services.import_job import import_and_score
from app.services.score_job import rescore
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import AuditEvent
from app.tracker.repository import JobRepository

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid, 2 days onsite. W2 contract.
Rate: $75/hr
You will own LLM evaluation, RAG validation, and hallucination testing. Playwright and API
testing experience required. CI/CD via GitHub Actions. Fintech client, SOC 2 environment.
"""

# Triggers the "untraceable payment method" high-risk pattern
# (`_UNTRACEABLE_PAYMENT_PATTERN` in app.scoring.red_flags matches "money
# order" on its own, no dollar amount required) so risk_level ends up HIGH
# and detect_red_flags's own recommendation is SKIP, not APPLY.
HIGH_RISK_POSTING = """QA Automation Engineer
ScamCo - Remote
You will receive your starter kit after sending a money order to cover the equipment fee.
Playwright and API testing experience required. LLM evaluation experience a plus.
"""

# Shares its role_title ("QA Automation Engineer") with HIGH_RISK_POSTING
# above but is otherwise a completely different, unrelated posting -- used
# to pin the cross-module false-positive dedupe bug (Task 20 code review
# finding 1) and the packet filename collision bug (finding 2).
DIFFERENT_JOB_SAME_TITLE_POSTING = """QA Automation Engineer
Must relocate at your own expense. Rate: $40/hr.
Selenium experience required.
"""


@pytest.fixture
def repo(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        yield JobRepository(session)


def test_import_and_score_persists_a_graded_lead(repo):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert lead.id
    assert lead.fit_score is not None and lead.fit_score > 0
    assert lead.fit_grade in {g.value for g in Grade}
    assert lead.resume_variant is not None
    assert lead.status is ApplicationStatus.NEW
    assert lead.score_breakdown


def test_import_and_score_preserves_deterministic_analysis_values(repo):
    raw = RawSource(source="manual", raw_text=POSTING)
    analysis = analyze_posting(raw, load_rules(), load_variants())

    saved = import_and_score(raw, repo, NullProvider(), load_rules())

    assert saved.fit_score == analysis.fit.total
    assert saved.fit_grade == analysis.fit.grade.value
    assert saved.risk_level == analysis.risk.risk_level.value
    assert saved.red_flags == analysis.risk.red_flags
    assert saved.resume_variant == analysis.variant.variant_id
    assert saved.matched_keywords == sorted(
        {term for component in analysis.fit.components for term in component.matched_terms}
    )


def test_high_scoring_job_earns_grade_a(repo):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert lead.fit_grade == "A"


def test_reimporting_the_same_job_returns_the_existing_lead(repo):
    raw = RawSource(source="manual", source_url="https://x/1", raw_text=POSTING)
    first = import_and_score(raw, repo, NullProvider(), load_rules())
    second = import_and_score(raw, repo, NullProvider(), load_rules())
    assert first.id == second.id
    assert len(repo.list()) == 1


def test_generate_packet_writes_a_file_and_records_the_path(repo, tmp_path):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    path = generate_packet(lead.id, repo, NullProvider(), tmp_path)
    assert path.exists()
    assert "Fit Score" in path.read_text()


def test_generate_packet_enrich_degrades_to_a_note_through_the_full_service_layer(repo, tmp_path):
    """`generate_packet(..., enrich=True)` is the service-layer half of the
    CLI's `packet --enrich` wiring (item 4 of the fix wave). End to end,
    with `NullProvider` (no API key) and no résumé file configured, it must
    still write an ordinary packet -- no exception -- with a note
    explaining why enrichment did not run."""
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )

    path = generate_packet(lead.id, repo, NullProvider(), tmp_path, enrich=True)

    text = path.read_text()
    assert "## Enrichment" in text
    assert "Enrichment unavailable" in text


def test_full_loop_runs_without_an_llm(repo, tmp_path):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert generate_packet(lead.id, repo, NullProvider(), tmp_path).exists()


def test_audit_events_are_recorded(repo):
    import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    events = repo.session.exec(select(AuditEvent)).all()
    recorded = {e.event_type for e in events}
    assert "job_imported" in recorded
    assert "job_scored" in recorded


# --- Additional cases pinning the design issues flagged in the task-20 brief ---


def test_reimporting_records_a_duplicate_audit_event(repo):
    """A re-import attempt does not create a second lead, but it is still
    worth knowing about -- unlike the brief's reference `import_and_score`,
    which returned the existing lead with no audit trail of the attempt at
    all."""
    raw = RawSource(source="manual", source_url="https://x/1", raw_text=POSTING)
    first = import_and_score(raw, repo, NullProvider(), load_rules())
    import_and_score(raw, repo, NullProvider(), load_rules())

    events = repo.session.exec(
        select(AuditEvent).where(AuditEvent.event_type == "job_imported")
    ).all()
    assert len(events) == 2
    duplicate_events = [e for e in events if e.payload.get("duplicate") is True]
    assert len(duplicate_events) == 1
    assert duplicate_events[0].job_lead_id == first.id


def test_rescore_refreshes_red_flags_risk_and_variant_not_just_score(repo):
    """`rescore` must keep every field derived from `(job, fit)` in sync,
    not just fit_score/fit_grade/score_breakdown -- otherwise a lead can end
    up with a fit score from one point in time and red_flags/risk_level/
    resume_variant/matched_keywords from another, and `generate_packet`
    (which trusts the persisted fields) would build a packet that
    contradicts itself."""
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )

    # Simulate the lead having gone stale (e.g. hand-edited, or scored by an
    # older code path) relative to what re-parsing description_raw would
    # produce today.
    lead.risk_level = "high"
    lead.red_flags = ["stale flag that rescore must replace"]
    lead.resume_variant = "stale-variant-id"
    lead.matched_keywords = ["stale-keyword"]
    repo.update(lead)

    rescored = rescore(lead.id, repo, load_rules())

    assert rescored.risk_level == "low"
    assert rescored.red_flags == []
    assert rescored.resume_variant == "ai_quality"
    assert "stale-keyword" not in rescored.matched_keywords
    assert rescored.matched_keywords


def test_generate_packet_prefers_persisted_resume_variant_over_a_fresh_recomputation(
    repo, tmp_path
):
    """A fresh `select_variant` call against POSTING picks `ai_quality`.
    If the persisted `resume_variant` on the lead has since diverged (e.g.
    a scoring-rules change between import and packet generation), the
    packet must still reflect the *persisted* choice -- the one that was
    already audited via RESUME_VARIANT_SELECTED and is what the tracker
    list shows the user -- rather than silently recommending a different
    resume than what is tracked."""
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert lead.resume_variant == "ai_quality"

    lead.resume_variant = "senior_sdet"
    repo.update(lead)

    path = generate_packet(lead.id, repo, NullProvider(), tmp_path)
    content = path.read_text()
    # The rendered "## Recommended Resume Variant" section bolds the chosen
    # variant's name as its own line (see templates/application_packet.md);
    # the recomputed, non-persisted variant may still appear in the
    # rationale/runner-up text explaining *why* the persisted one was kept,
    # so the assertion checks the bolded chosen-variant line specifically
    # rather than the document as a whole.
    assert "**Senior SDET / QA Automation** —" in content
    assert "**AI Quality Engineer / LLM Evaluation** —" not in content


def test_generate_packet_recommendation_reflects_risk_level_not_hardcoded_apply(repo, tmp_path):
    """The brief's reference `generate_packet` reconstructed `RedFlagResult`
    with `recommendation=Recommendation.APPLY` unconditionally, because only
    `risk_level` is persisted. That means a packet for a high-risk job could
    render "Recommendation: apply" even though the job's own red-flag scan
    said SKIP. The recommendation must be re-derived from the persisted
    risk_level/fit_grade instead."""
    lead = import_and_score(
        RawSource(source="manual", raw_text=HIGH_RISK_POSTING), repo, NullProvider(), load_rules()
    )
    assert lead.risk_level == "high"

    path = generate_packet(lead.id, repo, NullProvider(), tmp_path)
    content = path.read_text()
    assert "Recommendation:** skip" in content
    assert "Recommendation:** apply" not in content


# --- Additional cases pinning the two cross-module defects a code review ---
# --- surfaced after the initial implementation (findings 1 and 2). ---


def test_reimporting_a_different_job_with_the_same_role_title_creates_a_second_lead(repo):
    """Cross-module regression: `parse_job` never populates `company`, and a
    manual paste (no `source_url`) is this tool's primary ingest path. Two
    entirely different postings that merely share a role_title (e.g. "QA
    Automation Engineer", which repeats constantly) must not collapse into
    a single lead -- `app.ingest.dedupe.find_existing` used to trust any
    `JobRepository.find_duplicate` hit unconditionally, so the second
    import silently returned the first job's already-scored lead instead
    of creating its own."""
    lead_a = import_and_score(
        RawSource(source="manual", raw_text=HIGH_RISK_POSTING), repo, NullProvider(), load_rules()
    )
    lead_b = import_and_score(
        RawSource(source="manual", raw_text=DIFFERENT_JOB_SAME_TITLE_POSTING),
        repo,
        NullProvider(),
        load_rules(),
    )

    assert lead_a.role_title == lead_b.role_title == "QA Automation Engineer"
    assert lead_a.id != lead_b.id
    assert len(repo.list()) == 2
    # lead_b must carry its own content, not lead_a's.
    assert lead_b.description_raw == DIFFERENT_JOB_SAME_TITLE_POSTING
    assert lead_b.min_hourly_rate == 40
    # "must relocate ... own expense" trips the mandatory/unpaid relocation
    # pattern in app.scoring.red_flags -> at least medium risk, unlike
    # lead_a's unrelated "money order" high-risk flag.
    assert lead_b.risk_level != "low"
    assert "Requires mandatory or unpaid relocation" in lead_b.red_flags


def test_generate_packet_paths_do_not_collide_for_leads_with_the_same_role_title(repo, tmp_path):
    """Cross-module regression: `packet_filename` slugs `job.company`
    (always `None`, since `parse_job` never populates it) and
    `job.role_title` (frequently repeated). Two distinct leads sharing a
    role_title used to export to the exact same filename on the same day,
    so the second `export_packet` call silently overwrote the first job's
    file on disk while its `ApplicationPacketRow.export_path` kept
    pointing at (what was now) the wrong job's content."""
    lead_a = import_and_score(
        RawSource(source="manual", raw_text=HIGH_RISK_POSTING), repo, NullProvider(), load_rules()
    )
    lead_b = import_and_score(
        RawSource(source="manual", raw_text=DIFFERENT_JOB_SAME_TITLE_POSTING),
        repo,
        NullProvider(),
        load_rules(),
    )
    assert lead_a.role_title == lead_b.role_title

    path_a = generate_packet(lead_a.id, repo, NullProvider(), tmp_path)
    path_b = generate_packet(lead_b.id, repo, NullProvider(), tmp_path)

    assert path_a != path_b
    assert path_a.exists()
    assert path_b.exists()

    content_a = path_a.read_text()
    content_b = path_b.read_text()
    assert content_a != content_b
    assert "money order" in content_a
    assert "Selenium" in content_b
    assert "Selenium" not in content_a
    assert "money order" not in content_b
