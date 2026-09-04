"""Deterministic review-queue ordering and action behavior."""

from datetime import UTC, date, datetime
from pathlib import Path

from app.domain.enums import ApplicationStatus
from app.services.job_query_service import JobDetail
from app.services.job_workflow_service import StatusChangeResult
from app.services.review_queue import ReviewAction, ReviewQueueService


def _detail(
    external_id: str,
    *,
    grade: str | None,
    score: int | None,
    risk: str | None,
    posted_at: date | None,
    first_seen_at: datetime,
) -> JobDetail:
    return JobDetail(
        id=f"lead-{external_id}",
        source_id="demo",
        source_external_id=external_id,
        title="AI QA Engineer",
        company="Example Co",
        grade=grade,
        score=score,
        risk=risk,
        status="new",
        posted_at=posted_at,
        first_seen_at=first_seen_at,
        snapshot_id=f"snapshot-{external_id}",
        snapshot_hash=f"hash-{external_id}",
        source_url=f"https://demo.invalid/{external_id}",
        redacted_excerpt="Redacted posting excerpt",
        score_breakdown=[{"name": "skills", "awarded": 20, "possible": 25}],
        matched_skills=["pytest"],
        missing_skills=["playwright"],
        red_flags=[],
        resume_variant="ai-quality",
        finding_provenance=[],
    )


class QueryStub:
    def __init__(self, details: list[JobDetail]) -> None:
        self.details = details

    def list_details(self, *, limit: int | None = 100) -> list[JobDetail]:
        return self.details if limit is None else self.details[:limit]


class WorkflowStub:
    def __init__(self) -> None:
        self.transitions: list[tuple[str, ApplicationStatus]] = []

    def change_status(self, job_id: str, target: ApplicationStatus) -> StatusChangeResult:
        self.transitions.append((job_id, target))
        return StatusChangeResult(
            job_id=job_id,
            previous=ApplicationStatus.NEW,
            current=target,
        )


def _service(details: list[JobDetail]) -> tuple[ReviewQueueService, WorkflowStub, list[str]]:
    workflow = WorkflowStub()
    packet_calls: list[str] = []

    def build_packet(job_id: str) -> Path:
        packet_calls.append(job_id)
        return Path("/tmp") / f"{job_id}-draft.md"

    return ReviewQueueService(QueryStub(details), workflow, build_packet), workflow, packet_calls


def test_review_queue_places_demo_a_first() -> None:
    first_seen = datetime(2026, 8, 20, 12, tzinfo=UTC)
    service, _, _ = _service([
        _detail(
            "demo-d", grade="D", score=42, risk="medium",
            posted_at=date(2026, 8, 18), first_seen_at=first_seen,
        ),
        _detail(
            "demo-a", grade="A", score=95, risk="low",
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
        _detail(
            "demo-b", grade="B", score=78, risk="medium",
            posted_at=date(2026, 8, 19), first_seen_at=first_seen,
        ),
    ])

    items = service.queue()

    assert [item.grade for item in items] == ["A", "B", "D"]
    assert items[0].source_external_id == "demo-a"


def test_review_queue_breaks_score_ties_by_newer_posting_then_first_seen() -> None:
    service, _, _ = _service([
        _detail(
            "older-first-seen", grade="A", score=90, risk="low",
            posted_at=date(2026, 8, 19),
            first_seen_at=datetime(2026, 8, 18, 10, tzinfo=UTC),
        ),
        _detail(
            "newer-first-seen", grade="A", score=90, risk="low",
            posted_at=date(2026, 8, 19),
            first_seen_at=datetime(2026, 8, 19, 10, tzinfo=UTC),
        ),
        _detail(
            "newer-posted", grade="A", score=90, risk="low",
            posted_at=date(2026, 8, 20),
            first_seen_at=datetime(2026, 8, 17, 10, tzinfo=UTC),
        ),
    ])

    assert [item.source_external_id for item in service.queue()] == [
        "newer-posted",
        "newer-first-seen",
        "older-first-seen",
    ]


def test_review_queue_uses_packet_recommendation_for_adversarial_grade_risk_pairs() -> None:
    first_seen = datetime(2026, 8, 20, 12, tzinfo=UTC)
    service, _, _ = _service([
        _detail(
            "high-a", grade="A", score=100, risk="high",
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
        _detail(
            "medium-a", grade="A", score=99, risk="medium",
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
        _detail(
            "low-d", grade="D", score=98, risk="low",
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
        _detail(
            "low-b", grade="B", score=60, risk="low",
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
    ])

    assert [item.source_external_id for item in service.queue()] == [
        "low-b",
        "low-d",
        "medium-a",
        "high-a",
    ]


def test_review_queue_orders_complete_set_before_applying_limit() -> None:
    first_seen = datetime(2026, 8, 20, 12, tzinfo=UTC)
    service, _, _ = _service([
        _detail(
            "high-score-skip", grade="A", score=100, risk="high",
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
        _detail(
            "low-score-apply", grade="B", score=1, risk="low",
            posted_at=date(2026, 8, 19), first_seen_at=first_seen,
        ),
    ])

    assert [item.source_external_id for item in service.queue(limit=1)] == ["low-score-apply"]


def test_review_queue_excludes_unscored_details_without_hiding_scored_leads() -> None:
    first_seen = datetime(2026, 8, 20, 12, tzinfo=UTC)
    service, _, _ = _service([
        _detail(
            "unscored", grade=None, score=None, risk=None,
            posted_at=date(2026, 8, 20), first_seen_at=first_seen,
        ),
        _detail(
            "scored", grade="A", score=90, risk="low",
            posted_at=date(2026, 8, 19), first_seen_at=first_seen,
        ),
    ])

    assert [item.source_external_id for item in service.queue()] == ["scored"]


def test_review_actions_mutate_only_reviewed_skip_and_packet() -> None:
    detail = _detail(
        "demo-a", grade="A", score=95, risk="low", posted_at=date(2026, 8, 20),
        first_seen_at=datetime(2026, 8, 20, 12, tzinfo=UTC),
    )
    service, workflow, packet_calls = _service([detail])

    reviewed = service.apply(detail.id, ReviewAction.REVIEWED)
    skipped = service.apply(detail.id, ReviewAction.SKIP)
    packet = service.apply(detail.id, ReviewAction.PACKET)
    next_result = service.apply(detail.id, ReviewAction.NEXT)
    quit_result = service.apply(detail.id, ReviewAction.QUIT)

    assert reviewed.status is not None
    assert reviewed.status.current is ApplicationStatus.REVIEWED
    assert skipped.status is not None
    assert skipped.status.current is ApplicationStatus.SKIP
    assert packet.packet_path == Path("/tmp/lead-demo-a-draft.md")
    assert next_result.status is None and next_result.packet_path is None
    assert quit_result.status is None and quit_result.packet_path is None
    assert workflow.transitions == [
        (detail.id, ApplicationStatus.REVIEWED),
        (detail.id, ApplicationStatus.SKIP),
    ]
    assert packet_calls == [detail.id]
