"""Guarded commands for inspectable offline demo data."""

import sys

import typer
from rich.console import Console
from rich.table import Table

from app.console.legacy_commands import get_context
from app.console.output import emit, emit_error
from app.console.schemas import OutputFormat
from app.services.demo_reset import DemoResetPlan, DemoResetService


def is_real_tty() -> bool:
    """Only a person at an interactive terminal may receive a reset prompt."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _preview_table(plan: DemoResetPlan, *, no_color: bool) -> None:
    table = Table(title="Demo reset preview")
    table.add_column("Table")
    table.add_column("Rows", justify="right")
    for name, ids in plan:
        if name != "retained_packet_paths":
            table.add_row(name.removesuffix("_ids"), str(len(ids)))
    Console(no_color=no_color).print(table)
    if plan.retained_packet_paths:
        Console(no_color=no_color).print("Packet files are retained for manual removal.")


def register_demo_commands(demo_app: typer.Typer) -> None:
    """Attach reset while preserving the existing ``demo run`` callback."""

    @demo_app.command("reset")
    def reset_demo(
        ctx: typer.Context,
        yes: bool = typer.Option(False, "--yes"),
        output_format: OutputFormat | None = typer.Option(None, "--format"),  # noqa: B008
    ) -> None:
        """Delete only database records created from the offline demo source."""
        context = get_context(ctx)
        if output_format is not None:
            context.output_format = output_format
        service = DemoResetService(context.uow_factory)
        plan = service.preview()
        if not yes:
            if context.output_format is not OutputFormat.HUMAN or not is_real_tty():
                emit_error(
                    "demo reset requires --yes when not interactively confirmed",
                    no_color=context.no_color,
                )
                raise typer.Exit(code=2)
            _preview_table(plan, no_color=context.no_color)
            if not typer.confirm("Delete these demo database records?", default=False):
                raise typer.Exit(code=0)
        result = service.reset()
        if context.output_format is OutputFormat.HUMAN:
            _preview_table(plan, no_color=context.no_color)
            Console(no_color=context.no_color).print(
                "Demo database records removed; files were retained."
            )
        else:
            emit(
                "demo.reset",
                result.model_dump(mode="json"),
                context.output_format,
                no_color=context.no_color,
            )
