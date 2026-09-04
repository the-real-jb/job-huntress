"""Nested recruiter job query and status commands."""

import typer

from app.console.legacy_commands import _engine_or_exit, get_context
from app.console.output import emit, emit_error, emit_human
from app.console.schemas import OutputFormat
from app.domain.enums import ApplicationStatus, Grade
from app.security.persisted_value_policy import JsonValue
from app.services.job_query_service import (
    AmbiguousJobReference,
    JobListQuery,
    JobNotFound,
    JobQueryService,
)
from app.services.job_workflow_service import JobWorkflowService
from app.tracker.status_manager import InvalidTransition


def _set_output_format(ctx: typer.Context, output_format: OutputFormat | None) -> None:
    context = get_context(ctx)
    if output_format is not None:
        context.output_format = output_format


def _emit_job(ctx: typer.Context, command: str, data: JsonValue, human: str) -> None:
    context = get_context(ctx)
    if context.output_format is OutputFormat.HUMAN:
        emit_human(human, no_color=context.no_color)
    else:
        emit(command, data, context.output_format, no_color=context.no_color)


def _job_error(ctx: typer.Context, error: Exception) -> None:
    context = get_context(ctx)
    emit_error(str(error), no_color=context.no_color)
    raise typer.Exit(code=1) from None


def register_job_commands(jobs_app: typer.Typer) -> None:
    """Attach stable nested job projections and the shared transition workflow."""

    @jobs_app.command("list")
    def list_jobs(
        ctx: typer.Context,
        status: ApplicationStatus | None = typer.Option(None, "--status"),  # noqa: B008
        grade: Grade | None = typer.Option(None, "--grade"),  # noqa: B008
        limit: int = typer.Option(100, "--limit", min=1, max=1000),
        output_format: OutputFormat | None = typer.Option(None, "--format"),  # noqa: B008
    ) -> None:
        """List recruiter jobs in deterministic fit-score order."""
        _set_output_format(ctx, output_format)
        context = get_context(ctx)
        service = JobQueryService(_engine_or_exit(context))
        rows = service.list(JobListQuery(status=status, grade=grade, limit=limit))
        _emit_job(
            ctx,
            "jobs.list",
            [row.model_dump(mode="json") for row in rows],
            "\n".join(
                f"{row.id}  {row.grade or 'unscored'}  "
                f"{('—' if row.score is None else str(row.score)):>3}  {row.title or '?'} "
                f"— {row.company or '?'}" for row in rows
            ),
        )

    @jobs_app.command("show")
    def show_job(
        ctx: typer.Context,
        job_ref: str,
        output_format: OutputFormat | None = typer.Option(None, "--format"),  # noqa: B008
    ) -> None:
        """Show a job by ID, source:external alias, or unique external ID."""
        _set_output_format(ctx, output_format)
        context = get_context(ctx)
        try:
            detail = JobQueryService(_engine_or_exit(context)).show(job_ref)
        except (JobNotFound, AmbiguousJobReference) as exc:
            _job_error(ctx, exc)
        _emit_job(
            ctx,
            "jobs.show",
            detail.model_dump(mode="json"),
            f"{detail.id}  "
            f"{('unscored' if detail.score is None else f'{detail.grade}  {detail.score}/100')}  "
            f"{detail.title or '?'}\n"
            f"{detail.company or '?'} · {detail.status}\n"
            f"{detail.source_url or 'Source URL unavailable'}",
        )

    @jobs_app.command("status")
    def change_status(
        ctx: typer.Context,
        job_ref: str,
        target: ApplicationStatus,
        output_format: OutputFormat | None = typer.Option(None, "--format"),  # noqa: B008
    ) -> None:
        """Change one job status and write its audit/outbox event together."""
        _set_output_format(ctx, output_format)
        context = get_context(ctx)
        engine = _engine_or_exit(context)
        try:
            job_id = JobQueryService(engine).resolve_ref(job_ref)
            result = JobWorkflowService(context.uow_factory).change_status(job_id, target)
        except (JobNotFound, AmbiguousJobReference, InvalidTransition) as exc:
            _job_error(ctx, exc)
        _emit_job(
            ctx,
            "jobs.status",
            result.model_dump(mode="json"),
            f"Job {result.job_id} is now {result.current.value}",
        )
