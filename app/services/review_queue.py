"""Deterministic recruiter review ordering and explicitly limited actions."""

from collections.abc import Callable
from datetime import date, datetime
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from app.domain.enums import ApplicationStatus, Grade, Recommendation, RiskLevel
from app.services.job_query_service import JobDetail, JobQueryService
from app.services.job_workflow_service import JobWorkflowService, StatusChangeResult
from app.services.recommendation import recommendation_for


class UnscoredJob(ValueError):
    """Raised when a persisted lead lacks the evidence needed for review."""


class ReviewAction(str, Enum):
    REVIEWED = "reviewed"
    SKIP = "skip"
    PACKET = "packet"
    NEXT = "next"
    QUIT = "quit"


class ReviewItem(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: str
    source_external_id: str
    grade: str
    score: int
    risk: str
    recommendation_rank: int
    risk_rank: int
    posted_at: date | None
    first_seen_at: datetime
    detail: JobDetail

    @classmethod
    def from_detail(cls, detail: JobDetail) -> "ReviewItem":
        if (
            detail.grade is None
            or detail.score is None
            or detail.risk is None
            or detail.source_external_id is None
            or detail.first_seen_at is None
            or detail.provenance_status != "present"
        ):
            raise UnscoredJob(detail.id)
        recommendation = recommendation_for(RiskLevel(detail.risk), Grade(detail.grade))
        return cls(
            job_id=detail.id,
            source_external_id=detail.source_external_id,
            grade=detail.grade,
            score=detail.score,
            risk=detail.risk,
            recommendation_rank={
                Recommendation.APPLY: 0,
                Recommendation.INVESTIGATE: 1,
                Recommendation.SKIP: 2,
            }[recommendation],
            risk_rank={"low": 0, "medium": 1, "high": 2}[detail.risk],
            posted_at=detail.posted_at,
            first_seen_at=detail.first_seen_at,
            detail=detail,
        )


class ReviewActionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: ReviewAction
    status: StatusChangeResult | None = None
    packet_path: Path | None = None


class ReviewQueueService:
    def __init__(
        self,
        query_service: JobQueryService,
        workflow_service: JobWorkflowService,
        packet_builder: Callable[[str], Path],
    ) -> None:
        self._query = query_service
        self._workflow = workflow_service
        self._packet_builder = packet_builder

    def queue(self, limit: int = 100) -> list[ReviewItem]:
        details = self._query.list_details(limit=None)
        items = [
            ReviewItem.from_detail(item)
            for item in details
            if item.grade is not None
            and item.score is not None
            and item.risk is not None
            and item.first_seen_at is not None
            and item.provenance_status == "present"
        ]
        ordered = sorted(items, key=lambda item: (
            item.recommendation_rank,
            item.risk_rank,
            -item.score,
            -(item.posted_at or date.min).toordinal(),
            -item.first_seen_at.timestamp(),
            item.job_id,
        ))
        return ordered[:limit]

    def apply(self, job_id: str, action: ReviewAction) -> ReviewActionResult:
        if action is ReviewAction.REVIEWED:
            return ReviewActionResult(
                action=action,
                status=self._workflow.change_status(job_id, ApplicationStatus.REVIEWED),
            )
        if action is ReviewAction.SKIP:
            return ReviewActionResult(
                action=action,
                status=self._workflow.change_status(job_id, ApplicationStatus.SKIP),
            )
        if action is ReviewAction.PACKET:
            return ReviewActionResult(action=action, packet_path=self._packet_builder(job_id))
        return ReviewActionResult(action=action)
