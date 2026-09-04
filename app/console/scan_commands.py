"""Recruiter-source scan commands (separate from IMAP inbox ingestion)."""

from datetime import UTC, datetime
from typing import cast

import typer
from rich.console import Console
from rich.table import Table

from app.console.legacy_commands import get_context
from app.console.output import emit, emit_error
from app.console.runtime import ConsoleContext
from app.console.schemas import OutputFormat
from app.security.persisted_value_policy import JsonValue
from app.services.demo_source import ensure_demo_source
from app.services.scan_sources import ScanInvocationResult, ScanTrigger
from app.tracker.migrations import DatabaseSetupError


def _set_output_format(context: ConsoleContext, output_format: OutputFormat | None) -> None:
    if output_format is not None:
        context.output_format = output_format


def _subscription_ids(
    context: ConsoleContext,
    subscription: str | None,
    source: str | None,
    all_sources: bool,
) -> list[str]:
    if sum(value is not None for value in (subscription, source)) + int(all_sources) > 1:
        raise typer.BadParameter("choose only one of --subscription, --source, or --all")
    if source == "demo" or (subscription is None and source is None and not all_sources):
        ensure_demo_source(context.uow_factory, now=datetime.now(UTC))
        source = "demo"
    with context.uow_factory() as uow:
        if subscription is not None:
            selected_subscription = uow.sources.get_subscription(subscription)
            if selected_subscription is None or not selected_subscription.enabled:
                raise typer.BadParameter(f"unknown or disabled subscription: {subscription}")
            return [selected_subscription.id]
        selected_subscriptions = uow.sources.list_enabled_subscriptions(
            None if all_sources else source
        )
        if not selected_subscriptions:
            label = "all sources" if all_sources else f"source {source}"
            raise typer.BadParameter(f"no enabled subscriptions for {label}")
        return [item.id for item in selected_subscriptions]


def _scan_table(result: ScanInvocationResult, *, no_color: bool) -> None:
    table = Table(title="Recruiter source scan")
    table.add_column("Source")
    table.add_column("Status")
    table.add_column("New", justify="right")
    table.add_column("Changed", justify="right")
    table.add_column("Unchanged", justify="right")
    for run in result.runs:
        table.add_row(
            run.source_id,
            run.status,
            str(run.counts["new"]),
            str(run.counts["changed"]),
            str(run.counts["unchanged"]),
        )
    Console(no_color=no_color).print(table)


def run_source_scan(
    context: ConsoleContext,
    *,
    subscription: str | None,
    source: str | None,
    all_sources: bool,
    trigger: ScanTrigger,
) -> None:
    """Run selected safe source subscriptions and emit one stable result."""
    try:
        result = context.scan_service.run(
            _subscription_ids(context, subscription, source, all_sources), trigger
        )
    except DatabaseSetupError as exc:
        emit_error(exc.safe_diagnostic, no_color=context.no_color)
        raise typer.Exit(code=1) from None
    if context.output_format is OutputFormat.HUMAN:
        _scan_table(result, no_color=context.no_color)
    else:
        emit(
            "scan.run",
            cast(JsonValue, result.model_dump(mode="json")),
            context.output_format,
            no_color=context.no_color,
        )
    if result.status == "partial":
        raise typer.Exit(code=3)
    if result.status == "failed":
        raise typer.Exit(code=1)


def register_scan_commands(scan_app: typer.Typer) -> None:
    """Attach the recruiter scan callback without reclaiming IMAP ``scan inbox``."""

    @scan_app.command("run")
    def scan_run(
        ctx: typer.Context,
        subscription: str | None = typer.Option(None, "--subscription"),
        source: str | None = typer.Option(None, "--source"),
        all_sources: bool = typer.Option(False, "--all"),
        output_format: OutputFormat | None = typer.Option(None, "--format"),  # noqa: B008
    ) -> None:
        """Scan configured recruiter sources; defaults to the offline demo."""
        context = get_context(ctx)
        _set_output_format(context, output_format)
        run_source_scan(
            context,
            subscription=subscription,
            source=source,
            all_sources=all_sources,
            trigger=ScanTrigger.MANUAL,
        )
