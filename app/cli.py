"""The Typer/Rich command shell for Huntress."""

import sys

import click
import typer

from app.config.settings import Settings
from app.console.demo_commands import register_demo_commands
from app.console.job_commands import register_job_commands
from app.console.legacy_commands import get_context, register_legacy_commands, run_inbox
from app.console.output import emit_error
from app.console.review_commands import register_review_command
from app.console.runtime import ConsoleContext
from app.console.scan_commands import register_scan_commands, run_source_scan
from app.console.schemas import OutputFormat
from app.security.pii_redaction import configure_logging
from app.services.scan_sources import ScanTrigger
from app.tracker.migrations import DatabaseSetupError

app = typer.Typer(name="huntress", no_args_is_help=True, rich_markup_mode="rich")
scan_app = typer.Typer(no_args_is_help=True, help="Run safe recruiter-source scans.")
jobs_app = typer.Typer(no_args_is_help=True, help="Browse recruiter jobs.")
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
    run_source_scan(
        get_context(ctx),
        subscription=None,
        source="demo",
        all_sources=False,
        trigger=ScanTrigger.DEMO,
    )


app.add_typer(scan_app, name="scan")
app.add_typer(jobs_app, name="jobs")
app.add_typer(demo_app, name="demo")
register_scan_commands(scan_app)
register_job_commands(jobs_app)
register_demo_commands(demo_app)
register_review_command(app)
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
    except DatabaseSetupError as exc:
        emit_error(exc.safe_diagnostic, no_color=True)
        return 1
