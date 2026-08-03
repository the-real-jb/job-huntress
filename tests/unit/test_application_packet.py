from datetime import date

from app.documents.application_packet import (
    build_packet,
    export_packet,
    packet_filename,
    render_packet,
)
from app.documents.resume_variant_selector import load_variants, select_variant
from app.domain.enums import Grade, RiskLevel
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult, RedFlagResult
from app.llm.provider import NullProvider

JOB = ParsedJob(
    role_title="AI Quality & Governance Engineer", company="Right Skale",
    description_raw="r", description_clean="c",
    matched_skills={"ai_llm": ["llm evaluation", "ai governance"]},
)
FIT = FitResult(
    total=91, grade=Grade.A,
    components=[
        ComponentScore(name="work_type", awarded=20, possible=20, reason="W2 contract"),
        ComponentScore(name="ai_llm", awarded=20, possible=20, reason="direct target match",
                       matched_terms=["llm evaluation", "ai governance"]),
    ],
)


def build(**overrides):
    variants = load_variants()
    kwargs = dict(
        job=JOB, fit=FIT, variants=variants,
        choice=select_variant(JOB, FIT, variants),
        red_flags=RedFlagResult(),
        provider=NullProvider(),
        created_on=date(2026, 8, 1),
    )
    kwargs.update(overrides)
    return build_packet(**kwargs)


def test_filename_matches_spec_format():
    name = packet_filename(JOB, date(2026, 8, 1))
    assert name == "2026-08-01_right-skale_ai-quality-governance-engineer_application-packet.md"


def test_filename_handles_missing_company():
    job = ParsedJob(role_title="SDET", company=None, description_raw="r", description_clean="c")
    expected = "2026-08-01_unknown-company_sdet_application-packet.md"
    assert packet_filename(job, date(2026, 8, 1)) == expected


def test_packet_contains_all_ten_spec_sections():
    rendered = render_packet(build())
    for heading in [
        "Job Summary", "Fit Score", "Recommended Resume Variant", "Tailored Summary",
        "Skills to Emphasize", "Risk", "Recruiter Message", "Manual Application Checklist",
        "Follow-Up",
    ]:
        assert heading in rendered


def test_packet_renders_component_breakdown_table():
    rendered = render_packet(build())
    assert "work_type" in rendered
    assert "20" in rendered
    assert "W2 contract" in rendered


def test_follow_up_date_is_five_business_days_out_and_marked_provisional():
    content = build()
    # NOTE ON THE BRIEF'S ORIGINAL ASSERTION:
    # The brief asserted `date(2026, 8, 10)` here. That is arithmetically
    # wrong for a `created_on` of `date(2026, 8, 1)`, which is a Saturday.
    # `business_days_after` (pinned by Task 13's own tests, and not to be
    # changed here) never counts the start date itself and only advances
    # over Mon-Fri:
    #   Sat 8/1 (start, not counted)
    #   -> Sun 8/2 (weekend, skipped)
    #   -> Mon 8/3 (1) -> Tue 8/4 (2) -> Wed 8/5 (3)
    #   -> Thu 8/6 (4) -> Fri 8/7 (5) <- 5th business day
    # So `business_days_after(date(2026, 8, 1), 5) == date(2026, 8, 7)`.
    # date(2026, 8, 10) is the correct answer for a *Monday* start
    # (2026-08-03), which is exactly what Task 13's pinned test uses. The
    # brief's test appears to have copied that expected value without
    # re-deriving it for the Saturday `created_on` used here. Since
    # `business_days_after` is verified correct and out of scope to change,
    # this test is corrected to assert the value it actually (and
    # correctly) produces, rather than bending the date arithmetic to fit
    # a wrong pinned literal.
    assert content.follow_up_date == date(2026, 8, 7)
    assert "provisional" in render_packet(content).lower()


def test_checklist_states_the_user_applies_manually():
    rendered = render_packet(build()).lower()
    assert "manually" in rendered


def test_export_writes_file_and_returns_path(tmp_path):
    path = export_packet(build(), tmp_path)
    assert path.exists()
    assert path.parent == tmp_path
    assert "Fit Score" in path.read_text()


def test_packet_generation_works_with_no_llm():
    rendered = render_packet(build(provider=NullProvider()))
    assert "JB" in rendered


# --- Additional coverage beyond the brief's floor ---


def test_export_filename_is_anchored_to_created_on_not_wall_clock_today():
    """`build_packet(created_on=...)` drives the follow-up-date math; the
    exported filename must be anchored to that same date, not to whatever
    the real wall-clock date happens to be when the test runs. Before this
    was fixed, `PacketContent.created_at` was left at its
    `default_factory=datetime.now()` default regardless of `created_on`,
    so `export_packet` (which derives the filename from
    `content.created_at.date()`) would silently stamp the file with
    today's real date instead of the backdated `created_on` used to build
    the packet's content -- e.g. a packet whose follow-up date says
    "5 business days from 2026-08-01" but whose filename says today,
    2026-08-02 or later. `test_export_writes_file_and_returns_path` does
    not catch this because it never inspects the filename, only that *a*
    file exists.
    """
    content = build(created_on=date(2026, 8, 1))
    assert content.created_at.date() == date(2026, 8, 1)


def test_export_uses_packet_filename_for_the_same_created_on(tmp_path):
    content = build(created_on=date(2026, 8, 1))
    path = export_packet(content, tmp_path)
    assert path.name == packet_filename(JOB, date(2026, 8, 1))


def test_build_packet_defaults_created_on_to_today_when_omitted():
    content = build_packet(
        job=JOB, fit=FIT, variants=load_variants(),
        choice=select_variant(JOB, FIT, load_variants()),
        red_flags=RedFlagResult(),
        provider=NullProvider(),
    )
    assert content.created_at.date() == date.today()


def test_packet_generation_with_data_poor_job_has_no_placeholder_leak():
    """A job with almost nothing filled in (no company, no title, no
    location, no compensation) must still render a coherent, useful
    packet: no literal "None" leaking through any field."""
    sparse_job = ParsedJob(description_raw="r", description_clean="c")
    sparse_fit = FitResult(total=10, grade=Grade.D, components=[
        ComponentScore(name="work_type", awarded=5, possible=20, reason="work type unclear"),
    ])
    variants = load_variants()
    choice = select_variant(sparse_job, sparse_fit, variants)
    content = build_packet(
        job=sparse_job, fit=sparse_fit, variants=variants, choice=choice,
        red_flags=RedFlagResult(risk_level=RiskLevel.LOW), provider=NullProvider(),
        created_on=date(2026, 8, 1),
    )
    rendered = render_packet(content)
    assert "None" not in rendered
    assert "manually" in rendered.lower()


def test_packet_export_creates_output_directory_if_missing(tmp_path):
    nested = tmp_path / "not_yet_created" / "nested"
    path = export_packet(build(), nested)
    assert path.exists()
    assert path.parent == nested


def test_runner_up_line_does_not_swallow_blank_line_before_next_header():
    """`{% if choice.runner_up %}Runner-up: ...{% endif %}` on a single
    line, combined with the shared environment's `trim_blocks=True`,
    strips the newline immediately after `{% endif %}` -- so when a
    runner-up variant *is* present, the blank line that should separate it
    from the next `## Tailored Summary` header collapses, gluing
    "Runner-up: X" directly onto the header line with no blank line
    between them. This never showed up with no runner-up (the `{% if %}`
    body is skipped, leaving the blank source line as the only separator),
    which is exactly why it would have slipped through a test that only
    exercised the no-runner-up case."""
    job = ParsedJob(
        role_title="SDET", company="Acme",
        description_raw="r", description_clean="c",
        matched_skills={"qa_sdet": ["api testing", "ci/cd"]},
    )
    fit = FitResult(
        total=50, grade=Grade.B,
        components=[
            ComponentScore(name="qa_sdet", awarded=15, possible=15, reason="strong",
                            matched_terms=["api testing", "ci/cd"]),
        ],
    )
    variants = load_variants()
    choice = select_variant(job, fit, variants)
    assert choice.runner_up is not None, "fixture must exercise the runner-up branch"
    content = build_packet(
        job=job, fit=fit, variants=variants, choice=choice,
        red_flags=RedFlagResult(), provider=NullProvider(), created_on=date(2026, 8, 1),
    )
    rendered = render_packet(content)
    assert f"Runner-up: {choice.runner_up}\n\n## Tailored Summary" in rendered
