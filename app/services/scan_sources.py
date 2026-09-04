"""Durable, offline-safe orchestration for source scans."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict

from app.domain.content_hash import canonical_json_hash
from app.domain.events import posting_observed_event
from app.domain.job import RawSource
from app.domain.variants import ResumeVariant
from app.scoring.scoring_rules import ScoringRules
from app.security.persisted_value_policy import JsonValue
from app.security.posting_sanitizer import QuarantinedPosting, SanitizedPosting
from app.security.source_policy import AccessMethod, SourcePolicy
from app.services.analyze_posting import analyze_posting
from app.services.event_rows import outbox_row
from app.sources.contracts import ScanRequest, SourceConfig
from app.sources.registry import ConnectorRegistry, QuarantinedPostingValue
from app.tracker.models import AuditEvent, JobLead
from app.tracker.recruiter_models import (
    AnalysisFinding,
    AnalysisFindingInput,
    JobLeadSourceLink,
    PostingSnapshot,
    ScanInvocation,
    ScanObservation,
    ScanRun,
    SourceDefinition,
    SourcePosting,
    SourceSubscription,
)
from app.tracker.uow import PostingUnitOfWork, UnitOfWorkFactory


def utc_now() -> datetime:
    return datetime.now(UTC)


class ScanTrigger(str, Enum):
    MANUAL = "manual"
    SCHEDULED = "scheduled"
    DEMO = "demo"


class RunResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    run_id: str
    source_id: str
    status: str
    counts: dict[str, int]


class ScanInvocationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    invocation_id: str
    status: str
    runs: tuple[RunResult, ...]
    counts: dict[str, int]


_COUNT_KEYS = ("observed", "new", "changed", "unchanged", "quarantined", "failed")
_PersistenceOutcome = Literal["new", "changed", "unchanged"]


def _empty_counts() -> dict[str, int]:
    return dict.fromkeys(_COUNT_KEYS, 0)


@dataclass(frozen=True)
class _SubscriptionContext:
    subscription: SourceSubscription
    source: SourceDefinition


class ScanService:
    def __init__(
        self,
        uow_factory: UnitOfWorkFactory,
        registry: ConnectorRegistry,
        rules: ScoringRules,
        variants: tuple[ResumeVariant, ...],
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._uow_factory = uow_factory
        self._registry = registry
        self._rules = rules
        self._variants = variants
        self._clock = clock

    def run(
        self, subscription_ids: Sequence[str], trigger: ScanTrigger,
    ) -> ScanInvocationResult:
        invocation_id = self._start_invocation(trigger)
        runs = tuple(
            self._run_subscription(invocation_id, subscription_id)
            for subscription_id in subscription_ids
        )
        return self._finish_invocation(invocation_id, runs)

    def _start_invocation(self, trigger: ScanTrigger) -> str:
        with self._uow_factory() as uow:
            invocation = uow.scans.add_invocation(ScanInvocation(trigger=trigger.value))
            uow.commit()
            return invocation.id

    def _load_subscription(self, subscription_id: str) -> _SubscriptionContext | None:
        with self._uow_factory() as uow:
            subscription = uow.sources.get_subscription(subscription_id)
            if subscription is None or not subscription.enabled:
                return None
            source = uow.sources.get_definition(subscription.source_definition_id)
            if source is None or not source.enabled:
                return None
            # The read UoW rolls back on exit, so hand the connector detached values.
            return _SubscriptionContext(
                subscription=SourceSubscription.model_validate(subscription.model_dump()),
                source=SourceDefinition.model_validate(source.model_dump()),
            )

    def _run_subscription(self, invocation_id: str, subscription_id: str) -> RunResult:
        context = self._load_subscription(subscription_id)
        if context is None:
            return RunResult(
                run_id="", source_id="", status="failed",
                counts={**_empty_counts(), "failed": 1},
            )

        run = self._start_run(invocation_id, context)
        counts = _empty_counts()
        try:
            request = ScanRequest(
                subscription_id=context.subscription.id,
                config=SourceConfig.model_validate(context.source.config_json),
            )
            reviewed_at = self._as_utc(context.source.policy_reviewed_at)
            if reviewed_at is None:
                raise ValueError("source policy has not been reviewed")
            policy = SourcePolicy(
                access_method=AccessMethod(context.source.access_method),
                policy_terms_url=context.source.policy_terms_url,
                reviewed_at=reviewed_at,
                review_expires_at=self._as_utc(context.source.policy_review_expires_at),
                retained_fields=frozenset(context.source.retained_fields),
            )
            page = self._registry.get(context.source.id).scan_safely(request, None, policy)
            self._persist_response_metadata(run.id, page.response_metadata)
            for item in page.items:
                counts["observed"] += 1
                if isinstance(item, QuarantinedPostingValue):
                    self._record_quarantine(run.id, item)
                    counts["quarantined"] += 1
                    continue
                outcome = self._persist_item(run.id, context.source, item)
                counts[outcome] += 1
        except QuarantinedPosting as exc:
            self._record_quarantine(run.id, QuarantinedPostingValue.from_exception(exc))
            counts["observed"] += 1
            counts["quarantined"] += 1
        except Exception:
            counts["failed"] += 1
            status = self._failed_run_status(counts)
            self._finish_run(run.id, status, counts, error_summary="safe_scan_failed")
            return RunResult(
                run_id=run.id,
                source_id=context.source.id,
                status=status,
                counts=counts,
            )

        self._finish_run(run.id, "succeeded", counts)
        return RunResult(
            run_id=run.id,
            source_id=context.source.id,
            status="succeeded",
            counts=counts,
        )

    def _start_run(self, invocation_id: str, context: _SubscriptionContext) -> ScanRun:
        with self._uow_factory() as uow:
            run = uow.scans.add_run(ScanRun(
                invocation_id=invocation_id,
                subscription_id=context.subscription.id,
                adapter_version=context.source.adapter_version,
                config_schema_version=context.source.config_schema_version,
                response_metadata={},
            ))
            uow.commit()
            return run

    def _finish_run(
        self, run_id: str, status: str, counts: dict[str, int], *, error_summary: str | None = None,
    ) -> None:
        with self._uow_factory() as uow:
            run = uow.scans.get_run(run_id)
            if run is not None:
                run.status = status
                run.counts = counts
                run.finished_at = self._clock()
                run.error_summary = error_summary
                uow.scans.add_run(run)
                uow.commit()

    def _record_quarantine(self, run_id: str, error: QuarantinedPostingValue) -> None:
        with self._uow_factory() as uow:
            uow.postings.add_observation(ScanObservation(
                scan_run_id=run_id,
                external_id=f"quarantine-{error.external_id_hash}",
                outcome="quarantined",
                observed_at=self._clock(),
                safe_error_code=error.code,
            ))
            uow.commit()

    def _persist_response_metadata(self, run_id: str, metadata: dict[str, JsonValue]) -> None:
        with self._uow_factory() as uow:
            run = uow.scans.get_run(run_id)
            if run is not None:
                run.response_metadata = metadata
                uow.scans.add_run(run)
                uow.commit()

    def _persist_item(
        self, run_id: str, source: SourceDefinition, item: SanitizedPosting,
    ) -> _PersistenceOutcome:
        with self._uow_factory() as uow:
            posting = uow.postings.get_by_external_identity(source.id, item.external_id)
            is_new_posting = posting is None
            if posting is None:
                posting = uow.postings.add_posting(SourcePosting(
                    source_definition_id=source.id,
                    external_id=item.external_id,
                    canonical_url=item.canonical_url,
                    direct_url=item.direct_url,
                    first_seen_at=item.fetched_at,
                    last_seen_at=item.fetched_at,
                ))
            else:
                posting.canonical_url = item.canonical_url
                posting.direct_url = item.direct_url
                posting.last_seen_at = item.fetched_at
                uow.session.add(posting)
                uow.session.flush()

            snapshot = uow.postings.find_snapshot(posting.id, item.original_content_hash)
            if snapshot is None:
                snapshot = uow.postings.add_snapshot(PostingSnapshot(
                    source_posting_id=posting.id,
                    redacted_text=item.redacted_text,
                    normalized_text=item.normalized_text,
                    title=item.title,
                    company=item.company,
                    sanitized_payload=item.sanitized_payload,
                    original_content_hash=item.original_content_hash,
                    stored_content_hash=item.stored_content_hash,
                    fetched_at=item.fetched_at,
                ))
                outcome: _PersistenceOutcome = "new" if is_new_posting else "changed"
                self._persist_analysis(uow, posting, snapshot, item, outcome)
            else:
                outcome = "unchanged"

            uow.postings.add_observation(ScanObservation(
                scan_run_id=run_id,
                source_posting_id=posting.id,
                posting_snapshot_id=snapshot.id,
                external_id=item.external_id,
                outcome=outcome,
                observed_at=self._clock(),
            ))
            uow.commit()
            return outcome

    def _persist_analysis(
        self, uow: PostingUnitOfWork, posting: SourcePosting, snapshot: PostingSnapshot,
        item: SanitizedPosting, outcome: _PersistenceOutcome,
    ) -> None:
        """Write deterministic projections only while the posting UoW is active."""
        analysis = analyze_posting(
            RawSource(
                source=posting.source_definition_id,
                source_url=item.canonical_url,
                raw_text=item.redacted_text,
                fetched_at=item.fetched_at,
            ),
            self._rules,
            self._variants,
            company=item.company,
            role_title=item.title,
        )
        repository = uow.postings
        lead = repository.get_lead_by_source_posting(posting.id)
        if lead is None:
            lead = repository.add_lead(analysis.lead.to_job_lead())
            repository.add_link(JobLeadSourceLink(
                job_lead_id=lead.id,
                source_posting_id=posting.id,
                current_snapshot_id=snapshot.id,
            ))
        else:
            self._copy_analysis_fields(lead, analysis.lead.to_job_lead())
            repository.save_lead(lead)
            link = repository.get_link_by_lead(lead.id)
            if link is not None:
                link.current_snapshot_id = snapshot.id
                link.updated_at = self._clock()
                repository.save_link(link)

        for draft in analysis.findings:
            consumed_metadata = {"title": snapshot.title, "company": snapshot.company}
            metadata_hash = canonical_json_hash(consumed_metadata)
            manifest = {
                "snapshot": {"id": snapshot.id, "hash": snapshot.stored_content_hash},
                "consumed_metadata": {**consumed_metadata, "hash": metadata_hash},
                "producer": {"key": draft.producer_key, "version": draft.producer_version},
                "schema": draft.output_schema_version,
                "config_hash": draft.config_hash,
            }
            finding = AnalysisFinding(
                analysis_key=canonical_json_hash(manifest),
                posting_snapshot_id=snapshot.id,
                job_lead_id=lead.id,
                kind=draft.kind,
                producer_key=draft.producer_key,
                producer_version=draft.producer_version,
                output_schema_version=draft.output_schema_version,
                config_hash=draft.config_hash,
                input_manifest=manifest,
                payload=draft.payload,
            )
            uow.findings.add_finding(finding, [
                AnalysisFindingInput(
                    analysis_finding_id=finding.id,
                    position=0,
                    subject_type="posting_snapshot",
                    subject_id=snapshot.id,
                    content_hash=snapshot.stored_content_hash,
                ),
                AnalysisFindingInput(
                    analysis_finding_id=finding.id,
                    position=1,
                    subject_type="posting_metadata",
                    subject_id=snapshot.id,
                    content_hash=metadata_hash,
                ),
            ])
        uow.events.add_audit(AuditEvent(
            event_type="analysis_completed",
            job_lead_id=lead.id,
            payload={"snapshot_id": snapshot.id, "finding_count": len(analysis.findings)},
        ))
        uow.events.add_outbox(outbox_row(posting_observed_event(
            posting_id=posting.id,
            snapshot_id=snapshot.id,
            snapshot_hash=snapshot.stored_content_hash,
            outcome=outcome,
            now=self._clock(),
        )))

    @staticmethod
    def _copy_analysis_fields(target: JobLead, analyzed: JobLead) -> None:
        for name in (
            "source", "source_url", "role_title", "company", "location", "remote_status",
            "contract_type", "compensation_text", "min_hourly_rate", "max_hourly_rate",
            "annual_salary_min", "annual_salary_max", "description_raw", "description_clean",
            "date_found", "date_posted", "fit_score", "fit_grade", "resume_variant",
            "risk_level", "red_flags", "matched_keywords", "missing_keywords", "score_breakdown",
        ):
            setattr(target, name, getattr(analyzed, name))

    @staticmethod
    def _as_utc(value: datetime | None) -> datetime | None:
        """Restore UTC awareness lost by SQLite's datetime storage."""
        if value is None or value.tzinfo is not None:
            return value
        return value.replace(tzinfo=UTC)

    def _finish_invocation(
        self, invocation_id: str, runs: tuple[RunResult, ...],
    ) -> ScanInvocationResult:
        counts = _empty_counts()
        for run in runs:
            for key, value in run.counts.items():
                counts[key] = counts.get(key, 0) + value
        status = self._invocation_status(runs)
        with self._uow_factory() as uow:
            invocation = uow.session.get(ScanInvocation, invocation_id)
            if invocation is not None:
                invocation.status = status
                invocation.counts = counts
                invocation.finished_at = self._clock()
                uow.scans.add_invocation(invocation)
                uow.commit()
        return ScanInvocationResult(
            invocation_id=invocation_id,
            status=status,
            runs=runs,
            counts=counts,
        )

    @staticmethod
    def _failed_run_status(counts: dict[str, int]) -> str:
        durable_outcomes = ("new", "changed", "unchanged", "quarantined")
        return "partial" if any(counts[key] for key in durable_outcomes) else "failed"

    @staticmethod
    def _invocation_status(runs: tuple[RunResult, ...]) -> str:
        if runs and all(run.status == "succeeded" for run in runs):
            return "succeeded"
        if runs and all(run.status == "failed" for run in runs):
            return "failed"
        return "partial"
