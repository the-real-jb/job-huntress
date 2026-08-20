"""The Typer/Rich command shell for Huntress."""

import sys
from datetime import UTC, datetime
from typing import cast

import click
import typer
from alembic.util.exc import CommandError

from app.config.settings import Settings
from app.console.legacy_commands import get_context, register_legacy_commands, run_inbox
from app.console.output import emit, emit_error
from app.console.runtime import ConsoleContext
from app.console.schemas import OutputFormat
from app.security.persisted_value_policy import JsonValue
from app.security.pii_redaction import configure_logging
from app.services.demo_source import ensure_demo_source
from app.services.scan_sources import ScanTrigger
from app.tracker.migrations import DatabasePermissionsError

app = typer.Typer(name="huntress", no_args_is_help=True, rich_markup_mode="rich")
scan_app = typer.Typer(no_args_is_help=True, help="Run safe recruiter-source scans.")
jobs_app = typer.Typer(no_args_is_help=True, help="Browse recruiter jobs.")
review_app = typer.Typer(no_args_is_help=True, help="Review generated recruiter artifacts.")
demo_app = typer.Typer(no_args_is_help=True, help="Run the local offline demo.")


@app.callback()
def root(
    ctx: typer.Context,
    output_format: OutputFormat = typer.Option(OutputFormat.HUMAN, "--format"),
    no_color: bool = typer.Option(False, "--no-color"),
) -> None:
    """AI consulting opportunity copilot."""
    context = ConsoleContext(Settings(), output_format=output_format, no_color=no_color)
    ctx.obj = context
    configure_logging(context.settings.log_level)


def _run_source_scan(ctx: typer.Context, subscription: list[str] | None) -> None:
    context = get_context(ctx)
    try:
        subscription_ids = subscription or [
            ensure_demo_source(context.uow_factory, now=datetime.now(UTC))
        ]
        result = context.scan_service.run(subscription_ids, ScanTrigger.MANUAL)
    except (CommandError, DatabasePermissionsError) as exc:
        emit_error(str(exc), no_color=context.no_color)
        raise typer.Exit(code=1) from None
    emit(
        "scan.run",
        cast(JsonValue, result.model_dump(mode="json")),
        context.output_format,
        no_color=context.no_color,
    )
    if result.status != "succeeded":
        raise typer.Exit(code=1)


@scan_app.command("run")
def scan_run(
    ctx: typer.Context,
    subscription: list[str] | None = typer.Option(None, "--subscription"),
) -> None:
    """Scan configured recruiter sources; defaults to the offline demo."""
    _run_source_scan(ctx, subscription)


@scan_app.command("inbox")
def scan_inbox(
    ctx: typer.Context,
    since: str = typer.Option("7d", "--since"),
    folder: str | None = typer.Option(None, "--folder"),
    limit: int | None = typer.Option(None, "--limit"),
    dry_run: bool = typer.Option(False, "--dry-run"),
) -> None:
    """Ingest job-alert email from IMAP."""
    run_inbox(ctx, since, folder, limit, dry_run)


@demo_app.command("run")
def demo_run(ctx: typer.Context) -> None:
    """Persist and render the safe offline demo scan."""
    _run_source_scan(ctx, None)


app.add_typer(scan_app, name="scan")
app.add_typer(jobs_app, name="jobs")
app.add_typer(review_app, name="review")
app.add_typer(demo_app, name="demo")
register_legacy_commands(app)


def main(argv: list[str] | None = None) -> int:
    """Keep the integer-return contract used by the legacy Python API."""
    try:
        result = app(args=argv, prog_name="huntress", standalone_mode=False)
        return int(result or 0)
    except click.exceptions.Exit as exc:
        return exc.exit_code
    except click.ClickException as exc:
        exc.show(file=sys.stderr)
        return exc.exit_code
    except click.Abort:
        return 130
