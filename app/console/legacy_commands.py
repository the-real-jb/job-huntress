"""Flat-command compatibility callbacks for the Typer console."""

import re
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import NoReturn, cast

import typer
from alembic.util.exc import CommandError
from sqlalchemy import Engine

from app.console.output import emit, emit_error, emit_human
from app.console.runtime import ConsoleContext
from app.console.schemas import OutputFormat
from app.domain.enums import ApplicationStatus
from app.ingest.email_alerts import ImapMailSource, MailFetchError
from app.ingest.job_url_parser import FetchBlocked, ThinExtraction, import_from_url
from app.ingest.manual_import import import_from_file, import_from_stdin
from app.llm.provider import get_provider
from app.security.persisted_value_policy import JsonValue
from app.services.build_packet import generate_packet
from app.services.import_job import import_and_score
from app.services.job_query_service import AmbiguousJobReference, JobNotFound, JobQueryService
from app.services.job_workflow_service import JobWorkflowService
from app.services.scan_inbox import ScanSummary, scan_inbox
from app.services.score_job import rescore
from app.tracker.db import session_scope
from app.tracker.migrations import DatabasePermissionsError
from app.tracker.repository import JobRepository
from app.tracker.status_manager import InvalidTransition

_SINCE_RE = re.compile(r"(\d+)d")


def get_context(ctx: typer.Context) -> ConsoleContext:
    """Return the invocation context installed by the root callback."""
    if not isinstance(ctx.obj, ConsoleContext):
        raise RuntimeError("console context is unavailable")
    return ctx.obj


def _engine_or_exit(context: ConsoleContext) -> Engine:
    try:
        return context.engine
    except DatabasePermissionsError as exc:
        emit_error(
            f"Cannot use SQLite data directory or database at {context.settings.data_dir}: {exc}",
            no_color=context.no_color,
        )
    except CommandError as exc:
        emit_error(f"Database migration failed: {exc}", no_color=context.no_color)
    raise typer.Exit(code=1)


def _emit(context: ConsoleContext, command: str, data: JsonValue, human: str) -> None:
    if context.output_format.value == "human":
        emit_human(human, no_color=context.no_color)
        return
    emit(command, data, context.output_format, no_color=context.no_color)


def _error_and_exit(context: ConsoleContext, message: str) -> NoReturn:
    emit_error(message, no_color=context.no_color)
    raise typer.Exit(code=1)


def _parse_since(value: str) -> date:
    match = _SINCE_RE.fullmatch(value.strip())
    if not match:
        raise ValueError(f"--since must look like '7d' (days back), got {value!r}")
    return date.today() - timedelta(days=int(match.group(1)))


def _scan_summary(summary: ScanSummary, folder: str, since: date) -> str:
    days = max((date.today() - since).days, 0)
    verb = "Would scan" if summary.dry_run else "Scanned"
    new_count = len(summary.scored) + len(summary.stubs)
    lines = [
        f"{verb} {summary.messages_scanned} alert email(s) from {folder} (last {days} days)",
        f"  {summary.postings_found} postings found · {new_count} new · "
        f"{summary.already_tracked} already tracked",
        f"  {len(summary.scored)} scored from the posting page · {len(summary.stubs)} saved as "
        "stubs (source blocked automated fetch)",
    ]
    gradeable = [lead for lead in summary.scored if lead.fit_grade in ("A", "B")]
    if gradeable:
        lines.append("\nNew A/B leads:")
        lines.extend(
            f"  {lead.id}  {lead.fit_grade}   {lead.fit_score:>3}  {lead.role_title} "
            f"— {lead.company or '?'} ({lead.source})"
            for lead in sorted(gradeable, key=lambda lead: lead.fit_score or 0, reverse=True)
        )
    if summary.stubs:
        lines.append("\nStubs needing a paste:")
        lines.extend(
            f"  {lead.id}  —   —  {lead.role_title} — {lead.company or '?'} ({lead.source})"
            for lead in summary.stubs
        )
    if summary.dry_run:
        lines.append("\nDry run: nothing was written.")
    return "\n".join(lines)


def _scan_data(summary: ScanSummary) -> JsonValue:
    return {
        "messages_scanned": summary.messages_scanned,
        "postings_found": summary.postings_found,
        "already_tracked": summary.already_tracked,
        "scored": [lead.model_dump(mode="json") for lead in summary.scored],
        "stubs": [lead.model_dump(mode="json") for lead in summary.stubs],
        "dry_run": summary.dry_run,
    }


def run_inbox(
    ctx: typer.Context,
    since: str = "7d",
    folder: str | None = None,
    limit: int | None = None,
    dry_run: bool = False,
) -> None:
    """Run IMAP alert ingestion behind both safe command names."""
    context = get_context(ctx)
    if not context.settings.has_imap:
        _error_and_exit(
            context,
            "No IMAP account configured -- `scan-inbox` needs IMAP_HOST, IMAP_USER, and "
            "IMAP_PASSWORD (an app password, not your real one; see .env.example). "
            "Every other command works without this.",
        )
    assert context.settings.imap_host is not None
    assert context.settings.imap_user is not None
    assert context.settings.imap_password is not None
    try:
        parsed_since = _parse_since(since)
    except ValueError as exc:
        _error_and_exit(context, str(exc))

    selected_folder = folder or context.settings.imap_folder
    engine = _engine_or_exit(context)
    mail_source = ImapMailSource(
        context.settings.imap_host,
        context.settings.imap_port,
        context.settings.imap_user,
        context.settings.imap_password,
        use_ssl=context.settings.imap_use_ssl,
    )
    try:
        with session_scope(engine) as session:
            summary = scan_inbox(
                mail_source,
                JobRepository(session),
                get_provider(context.settings),
                context.rules,
                imap_host=context.settings.imap_host,
                imap_user=context.settings.imap_user,
                folder=selected_folder,
                since=parsed_since,
                limit=limit,
                dry_run=dry_run,
            )
            summary_data = _scan_data(summary)
            human = _scan_summary(summary, selected_folder, parsed_since)
    except MailFetchError as exc:
        _error_and_exit(context, str(exc))
    _emit(
        context,
        "scan.inbox",
        summary_data,
        human,
    )


def register_legacy_commands(app: typer.Typer) -> None:
    """Register the seven original flat commands plus IMAP compatibility."""

    @app.command("ingest")
    def ingest(
        ctx: typer.Context,
        file: Path | None = typer.Option(None, "--file"),
        url: str | None = typer.Option(None, "--url"),
        stdin: bool = typer.Option(False, "--stdin"),
    ) -> None:
        """Import a job posting."""
        context = get_context(ctx)
        if sum(value is not None and value is not False for value in (file, url, stdin)) != 1:
            raise typer.BadParameter("provide exactly one of --file, --url, or --stdin")
        try:
            if file is not None:
                raw = import_from_file(file)
            elif url is not None:
                raw = import_from_url(url)
            else:
                raw = import_from_stdin(sys.stdin)
        except (FetchBlocked, ThinExtraction, FileNotFoundError, ValueError) as exc:
            _error_and_exit(context, str(exc))
        engine = _engine_or_exit(context)
        with session_scope(engine) as session:
            lead = import_and_score(
                raw, JobRepository(session), get_provider(context.settings), context.rules
            )
            human = (
                f"Job {lead.id}: {lead.role_title} — {lead.fit_score}/100 Grade {lead.fit_grade}"
            )
            if lead.red_flags:
                human += f"\n  Red flags: {'; '.join(lead.red_flags)}"
            data = lead.model_dump(mode="json")
        _emit(context, "ingest", data, human)

    @app.command("score")
    def score(ctx: typer.Context, job_id: str = typer.Option(..., "--job-id")) -> None:
        """Re-score a stored job."""
        context = get_context(ctx)
        engine = _engine_or_exit(context)
        with session_scope(engine) as session:
            try:
                lead = rescore(job_id, JobRepository(session), context.rules)
            except KeyError as exc:
                _error_and_exit(context, str(exc))
            lines = [f"Job {lead.id}: {lead.fit_score}/100 Grade {lead.fit_grade}"]
            lines.extend(
                f"  {component['name']}: {component['awarded']}/{component['possible']} "
                f"— {component['reason']}"
                for component in lead.score_breakdown
            )
            data = lead.model_dump(mode="json")
        _emit(context, "score", data, "\n".join(lines))

    @app.command("packet")
    def packet(
        ctx: typer.Context,
        job_id: str = typer.Option(..., "--job-id"),
        cover_letter: bool = typer.Option(False, "--cover-letter"),
        enrich: bool = typer.Option(False, "--enrich"),
    ) -> None:
        """Generate an application packet."""
        context = get_context(ctx)
        engine = _engine_or_exit(context)
        with session_scope(engine) as session:
            try:
                path = generate_packet(
                    job_id,
                    JobRepository(session),
                    get_provider(context.settings),
                    context.settings.data_dir / "application_packets",
                    include_cover_letter=cover_letter,
                    enrich=enrich,
                    resume_path=context.settings.data_dir / "resumes" / "resume.json",
                )
            except KeyError as exc:
                _error_and_exit(context, str(exc))
        _emit(
            context,
            "packet",
            {"job_id": job_id, "path": str(path)},
            f"Wrote {path}\nReview it, then apply manually. This tool never submits applications.",
        )

    @app.command("list")
    def list_jobs(
        ctx: typer.Context,
        status: ApplicationStatus | None = typer.Option(None, "--status"),
        grade: str | None = typer.Option(None, "--grade", case_sensitive=True),
    ) -> None:
        """List stored jobs."""
        context = get_context(ctx)
        if grade is not None and grade not in {"A", "B", "C", "D"}:
            raise typer.BadParameter("--grade must be A, B, C, or D")
        engine = _engine_or_exit(context)
        with session_scope(engine) as session:
            leads = JobRepository(session).list(status=status, grade=grade)
            human = "\n".join(
                f"{lead.id}  {lead.fit_grade}  {lead.fit_score:>3}  {lead.role_title} "
                f"— {lead.company or '?'}"
                for lead in leads
            )
            data = [lead.model_dump(mode="json") for lead in leads]
        _emit(context, "list", cast(JsonValue, data), human)

    @app.command("status")
    def status(
        ctx: typer.Context,
        job_id: str = typer.Option(..., "--job-id"),
        target: ApplicationStatus = typer.Option(..., "--set"),
        output_format: OutputFormat | None = typer.Option(None, "--format"),
    ) -> None:
        """Update a job's status."""
        context = get_context(ctx)
        if output_format is not None:
            context.output_format = output_format
        engine = _engine_or_exit(context)
        try:
            lead_id = JobQueryService(engine).resolve_ref(job_id)
            result = JobWorkflowService(context.uow_factory).change_status(lead_id, target)
        except (AmbiguousJobReference, JobNotFound, InvalidTransition) as exc:
            _error_and_exit(context, str(exc))
        data = {"job_id": result.job_id, "status": result.current.value}
        human = f"Job {result.job_id} is now {result.current.value}"
        _emit(
            context,
            "status",
            cast(JsonValue, data),
            human,
        )

    @app.command("followups")
    def followups(ctx: typer.Context, due: bool = typer.Option(False, "--due")) -> None:
        """Show follow-ups."""
        context = get_context(ctx)
        engine = _engine_or_exit(context)
        today = date.today()
        with session_scope(engine) as session:
            repo = JobRepository(session)
            leads = repo.list(status=ApplicationStatus.APPLIED) + repo.list(
                status=ApplicationStatus.FOLLOW_UP_DUE
            )
            selected = [
                lead
                for lead in leads
                if lead.follow_up_date and (not due or lead.follow_up_date <= today)
            ]
            human = "\n".join(
                f"{lead.id}  due {lead.follow_up_date}  {lead.role_title} — {lead.company or '?'}"
                for lead in selected
            )
            data = [lead.model_dump(mode="json") for lead in selected]
        _emit(context, "followups", cast(JsonValue, data), human)

    @app.command("export")
    def export(ctx: typer.Context, job_id: str = typer.Option(..., "--job-id")) -> None:
        """Print a stored job as text."""
        context = get_context(ctx)
        engine = _engine_or_exit(context)
        with session_scope(engine) as session:
            lead = JobRepository(session).get(job_id)
            if lead is None:
                _error_and_exit(context, f"No job with id {job_id}")
            data = lead.model_dump(mode="json")
            human = lead.description_clean
        _emit(context, "export", data, human)

    @app.command("scan-inbox")
    def scan_inbox_compat(
        ctx: typer.Context,
        since: str = typer.Option("7d", "--since"),
        folder: str | None = typer.Option(None, "--folder"),
        limit: int | None = typer.Option(None, "--limit"),
        dry_run: bool = typer.Option(False, "--dry-run"),
    ) -> None:
        """Compatibility alias for IMAP job-alert ingestion."""
        run_inbox(ctx, since, folder, limit, dry_run)
