import argparse
import sys
from datetime import date
from pathlib import Path

from alembic.util.exc import CommandError

from app.config.settings import Settings
from app.domain.enums import ApplicationStatus
from app.ingest.job_url_parser import FetchBlocked, ThinExtraction, import_from_url
from app.ingest.manual_import import import_from_file, import_from_stdin
from app.llm.provider import get_provider
from app.scoring.scoring_rules import load_rules
from app.security.pii_redaction import configure_logging
from app.services.build_packet import generate_packet
from app.services.import_job import import_and_score
from app.services.score_job import rescore
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.migrations import DatabasePermissionsError
from app.tracker.repository import JobRepository
from app.tracker.status_manager import transition


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m app", description="AI consulting opportunity copilot"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="Import a job posting")
    group = ingest.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", type=Path)
    group.add_argument("--url")
    group.add_argument("--stdin", action="store_true")

    score = sub.add_parser("score", help="Re-score a stored job")
    score.add_argument("--job-id", required=True)

    packet = sub.add_parser("packet", help="Generate an application packet")
    packet.add_argument("--job-id", required=True)
    packet.add_argument("--cover-letter", action="store_true")
    packet.add_argument(
        "--enrich",
        action="store_true",
        help=(
            "Draft a company-recon-aware cover letter and a research checklist with the LLM. "
            "Degrades to the ordinary packet plus a note (never an error) when no API key is "
            "configured, no résumé file is found at data/resumes/resume.json, or the company "
            "name is not known for this job."
        ),
    )

    listing = sub.add_parser("list", help="List stored jobs")
    listing.add_argument("--status", choices=[s.value for s in ApplicationStatus])
    listing.add_argument("--grade", choices=["A", "B", "C", "D"])

    status = sub.add_parser("status", help="Update a job's status")
    status.add_argument("--job-id", required=True)
    status.add_argument("--set", required=True, choices=[s.value for s in ApplicationStatus])

    followups = sub.add_parser("followups", help="Show follow-ups")
    followups.add_argument("--due", action="store_true")

    export = sub.add_parser("export", help="Print a stored job as text")
    export.add_argument("--job-id", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings.log_level)

    try:
        engine = create_engine_for(settings)
        init_db(engine)
    except DatabasePermissionsError as exc:
        print(
            f"Cannot use SQLite data directory or database at {settings.data_dir}: {exc}",
            file=sys.stderr,
        )
        return 1
    except CommandError as exc:
        # A raw Alembic traceback is not something a CLI user should ever
        # see -- this is a migration/config problem, not something the
        # user's job data caused, so it is reported the same clean way as
        # the permissions error above rather than propagating.
        print(f"Database migration failed: {exc}", file=sys.stderr)
        return 1
    provider = get_provider(settings)
    rules = load_rules()

    with session_scope(engine) as session:
        repo = JobRepository(session)

        if args.command == "ingest":
            try:
                if args.file:
                    raw = import_from_file(args.file)
                elif args.url:
                    raw = import_from_url(args.url)
                else:
                    raw = import_from_stdin(sys.stdin)
            except (FetchBlocked, ThinExtraction, FileNotFoundError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
            lead = import_and_score(raw, repo, provider, rules)
            print(f"Job {lead.id}: {lead.role_title} — {lead.fit_score}/100 Grade {lead.fit_grade}")
            if lead.red_flags:
                print(f"  Red flags: {'; '.join(lead.red_flags)}")
            return 0

        if args.command == "score":
            try:
                lead = rescore(args.job_id, repo, rules)
            except KeyError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Job {lead.id}: {lead.fit_score}/100 Grade {lead.fit_grade}")
            for component in lead.score_breakdown:
                print(
                    f"  {component['name']}: {component['awarded']}/{component['possible']} "
                    f"— {component['reason']}"
                )
            return 0

        if args.command == "packet":
            try:
                path = generate_packet(
                    args.job_id,
                    repo,
                    provider,
                    settings.data_dir / "application_packets",
                    include_cover_letter=args.cover_letter,
                    enrich=args.enrich,
                    resume_path=settings.data_dir / "resumes" / "resume.json",
                )
            except KeyError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Wrote {path}")
            print("Review it, then apply manually. This tool never submits applications.")
            return 0

        if args.command == "list":
            status = ApplicationStatus(args.status) if args.status else None
            for lead in repo.list(status=status, grade=args.grade):
                print(
                    f"{lead.id}  {lead.fit_grade}  {lead.fit_score:>3}  {lead.role_title} "
                    f"— {lead.company or '?'}"
                )
            return 0

        if args.command == "status":
            target_lead = repo.get(args.job_id)
            if target_lead is None:
                print(f"No job with id {args.job_id}", file=sys.stderr)
                return 1
            try:
                repo.update(transition(target_lead, ApplicationStatus(args.set)))
            except Exception as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Job {target_lead.id} is now {target_lead.status.value}")
            return 0

        if args.command == "followups":
            today = date.today()
            # Follow-up tracking spans two statuses: APPLIED (not yet due)
            # and FOLLOW_UP_DUE (the status literally named for this list).
            # Interviewing/rejected/closed/skip leads must stay excluded --
            # a stale follow-up date on a lead that has already moved past
            # "applied" is not something to chase.
            leads = repo.list(status=ApplicationStatus.APPLIED) + repo.list(
                status=ApplicationStatus.FOLLOW_UP_DUE
            )
            for lead in leads:
                if lead.follow_up_date and (not args.due or lead.follow_up_date <= today):
                    print(
                        f"{lead.id}  due {lead.follow_up_date}  {lead.role_title} "
                        f"— {lead.company or '?'}"
                    )
            return 0

        if args.command == "export":
            export_lead = repo.get(args.job_id)
            if export_lead is None:
                print(f"No job with id {args.job_id}", file=sys.stderr)
                return 1
            print(export_lead.description_clean)
            return 0

    return 0
