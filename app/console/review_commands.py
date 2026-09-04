"""Guided, human-controlled review of persisted recruiter findings."""

from __future__ import annotations

from pathlib import Path
from typing import cast

import click
import typer
from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from app.console.legacy_commands import _engine_or_exit, get_context
from app.console.output import emit
from app.console.runtime import ConsoleContext
from app.console.schemas import OutputFormat
from app.llm.provider import get_provider
from app.security.persisted_value_policy import JsonValue
from app.services.build_packet import generate_packet
from app.services.job_query_service import JobQueryService
from app.services.job_workflow_service import JobWorkflowService
from app.services.review_queue import (
    ReviewAction,
    ReviewActionResult,
    ReviewItem,
    ReviewQueueService,
)
from app.tracker.db import session_scope
from app.tracker.repository import JobRepository


def is_real_tty() -> bool:
    """Require both Click text streams to be attached to a real terminal."""
    return click.get_text_stream("stdin").isatty() and click.get_text_stream("stdout").isatty()


def build_review_service(context: ConsoleContext) -> ReviewQueueService:
    engine = _engine_or_exit(context)

    def packet_builder(job_id: str) -> Path:
        with session_scope(engine) as session:
            return generate_packet(
                job_id,
                JobRepository(session),
                get_provider(context.settings),
                context.settings.data_dir / "application_packets",
                resume_path=context.settings.data_dir / "resumes" / "resume.json",
            )

    return ReviewQueueService(
        JobQueryService(engine),
        JobWorkflowService(context.uow_factory),
        packet_builder,
    )


def _console(*, no_color: bool) -> Console:
    return Console(
        file=click.get_text_stream("stdout"),
        no_color=no_color,
        soft_wrap=True,
    )


def _list_text(label: str, values: list[str], *, empty: str = "None") -> Text:
    rendered = ", ".join(values) if values else empty
    return Text.assemble((f"{label}: ", "bold"), rendered)


def _breakdown_table(item: ReviewItem) -> Table:
    table = Table(title="Breakdown", show_header=True)
    table.add_column("Component")
    table.add_column("Score", justify="right")
    table.add_column("Reason")
    for component in item.detail.score_breakdown:
        awarded = component.get("awarded", "?")
        possible = component.get("possible", "?")
        table.add_row(
            str(component.get("name", "?")),
            f"{awarded}/{possible}",
            str(component.get("reason", "")),
        )
    return table


def render_review_item(item: ReviewItem, *, no_color: bool) -> None:
    detail = item.detail
    source = Text.assemble(
        ("Source: ", "bold"),
        f"{detail.source_id} · {detail.source_external_id}\n",
        ("Snapshot: ", "bold"),
        f"{detail.snapshot_id} · {detail.snapshot_hash}\n",
        ("Role: ", "bold"),
        f"{detail.title or '?'}\n",
        ("Company: ", "bold"),
        f"{detail.company or '?'}\n",
        ("Score: ", "bold"),
        f"{item.score}/100  ",
        ("Grade: ", "bold"),
        f"{item.grade}  ",
        ("Risk: ", "bold"),
        item.risk,
    )
    content = Group(
        source,
        _breakdown_table(item),
        _list_text("Matched skills", detail.matched_skills),
        _list_text("Missing skills", detail.missing_skills),
        _list_text("Red flags", detail.red_flags),
        Text.assemble(("Resume variant: ", "bold"), detail.resume_variant or "Not selected"),
        Text.assemble(("Posting excerpt: ", "bold"), detail.redacted_excerpt),
    )
    _console(no_color=no_color).print(Panel(content, title=f"Review {item.job_id}"))


def render_review_queue_read_only(items: list[ReviewItem], *, no_color: bool) -> None:
    console = _console(no_color=no_color)
    console.print("Recruiter review queue (read-only)")
    for item in items:
        render_review_item(item, no_color=no_color)


def _render_action_result(result: ReviewActionResult, *, no_color: bool) -> None:
    console = _console(no_color=no_color)
    if result.status is not None:
        console.print(f"Status changed to {result.status.current.value}.")
    elif result.packet_path is not None:
        console.print(
            f"Draft packet written to {result.packet_path}. Review it and apply manually; "
            "nothing was submitted or sent."
        )
    elif result.action is ReviewAction.NEXT:
        console.print("Left unchanged.")
    elif result.action is ReviewAction.QUIT:
        console.print("Review ended.")


def register_review_command(app: typer.Typer) -> None:
    """Attach the root review command without adding submission or messaging actions."""

    @app.command("review")
    def review_command(
        ctx: typer.Context,
        output_format: OutputFormat | None = typer.Option(None, "--format"),  # noqa: B008
        no_color: bool = typer.Option(False, "--no-color"),
    ) -> None:
        context = get_context(ctx)
        if output_format is not None:
            context.output_format = output_format
        context.no_color = context.no_color or no_color
        service = build_review_service(context)
        items = service.queue()
        if context.output_format is not OutputFormat.HUMAN:
            emit(
                "review.queue",
                cast(JsonValue, [item.model_dump(mode="json") for item in items]),
                context.output_format,
                no_color=context.no_color,
            )
            return
        if not is_real_tty():
            render_review_queue_read_only(items, no_color=context.no_color)
            return
        choices = click.Choice([action.value for action in ReviewAction])
        for item in items:
            render_review_item(item, no_color=context.no_color)
            selected = typer.prompt("Action", type=choices)
            result = service.apply(item.job_id, ReviewAction(selected))
            _render_action_result(result, no_color=context.no_color)
            if result.action is ReviewAction.QUIT:
                break
