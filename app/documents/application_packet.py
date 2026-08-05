"""Final-mile assembly: everything from Tasks 9-16 rolled into one Markdown
packet a human reads, edits if needed, and applies from manually.

Nothing here submits anything. `templates/application_packet.md`'s
"Manual Application Checklist" section is explicit that the employer-site
submission step is done **manually** by the user -- this module only ever
writes a `.md` file to disk (`export_packet`) or returns rendered text
(`render_packet`); no network call, no form submission, lives here.

The packet must build with `NullProvider` and no API key configured: like
`recruiter_message_generator` and `cover_letter_generator`, `build_packet`
never lets `LLMUnavailable` escape -- it falls back to an empty
`LLMEnhancement()`, and `render_packet` falls back further to the job's own
`description_clean` and the chosen variant's `summary` when the enhancement
has nothing to offer. Every one of those fallback paths only ever restates
data already present on `job`, `fit`, or `variant` -- never invented text.

`created_at` vs `created_on`: `build_packet` accepts a `created_on: date`
that anchors the provisional follow-up-date math (`business_days_after`).
`PacketContent.created_at` is a `datetime` used both for the "Created:"
display line and -- via `export_packet` -- for the exported filename's
date component (through `packet_filename`, which itself takes a bare
`date`). Those two must never disagree: a packet built with a backdated
`created_on` (e.g. to test the follow-up math, or to regenerate a packet
for record-keeping) must produce a filename dated the same day as the
follow-up calculation it contains, not whatever the wall clock says at
export time. So `build_packet` sets `created_at`'s *date* component to
`created_on` (or `date.today()` when omitted) while keeping the real
wall-clock time-of-day for the "Created:" display -- the packet is always
self-consistent about which day it was created for, while `export_packet`
still reads the time down to the minute for a human skimming the file.
"""

import re
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from app.documents.cover_letter_generator import generate_cover_letter
from app.documents.enrichment_pipeline import generate_enriched_cover_letter
from app.documents.recruiter_message_generator import generate_recruiter_message
from app.documents.resume_loader import DEFAULT_RESUME_PATH, load_candidate_resume_json
from app.documents.templates import TEMPLATE_ENV
from app.domain.job import ParsedJob
from app.domain.scoring import FitResult, RedFlagResult
from app.domain.variants import LLMEnhancement, ResumeVariant, VariantChoice
from app.llm.prompts import enhancement_prompt
from app.llm.provider import LLMProvider, LLMUnavailable
from app.tracker.status_manager import business_days_after

_SLUG = re.compile(r"[^a-z0-9]+")

FOLLOW_UP_BUSINESS_DAYS = 5

# How close to `limit` a sentence-ending punctuation mark must fall to be
# preferred over a plain word-boundary cut -- see `_truncate_summary`.
_SENTENCE_BOUNDARY_LOOKBACK = 100
_SUMMARY_LIMIT = 400


def _truncate_summary(text: str, limit: int = _SUMMARY_LIMIT) -> str:
    """Truncate `text` to at most `limit` characters without cutting a
    word (or, where possible, a sentence) in half.

    A plain `text[:limit]` slice regularly lands mid-word ("...own it end
    to end.\\n\\nR") -- fine for a byte buffer, not for prose a human
    reads. This instead prefers the last sentence-ending punctuation mark
    (`.`, `!`, `?` followed by whitespace or end-of-window) within
    `_SENTENCE_BOUNDARY_LOOKBACK` characters of `limit`, since cutting
    there reads as a deliberately short excerpt rather than a truncation
    accident. When no such boundary is close enough, falls back to the
    last whitespace run in the window so at least no word is split. Either
    way, an ellipsis is appended so the excerpt reads as intentionally
    partial rather than as the posting's entire content.

    Returns `text` unchanged (no ellipsis) when it already fits within
    `limit`.
    """
    if len(text) <= limit:
        return text

    window = text[:limit]

    sentence_end = -1
    for match in re.finditer(r"[.!?](?=\s|$)", window):
        sentence_end = match.end()
    if sentence_end != -1 and sentence_end >= limit - _SENTENCE_BOUNDARY_LOOKBACK:
        return window[:sentence_end].rstrip() + " ..."

    last_space = window.rfind(" ")
    cut = last_space if last_space > 0 else limit
    return window[:cut].rstrip() + " ..."


def _slug(value: str | None, fallback: str) -> str:
    text = (value or fallback).lower()
    return _SLUG.sub("-", text).strip("-") or fallback


def packet_filename(job: ParsedJob, created_on: date) -> str:
    company = _slug(job.company, "unknown-company")
    role = _slug(job.role_title, "unknown-role")
    return f"{created_on.isoformat()}_{company}_{role}_application-packet.md"


class PacketContent(BaseModel):
    job: ParsedJob
    fit: FitResult
    variant: ResumeVariant
    choice: VariantChoice
    red_flags: RedFlagResult
    recruiter_message: str
    cover_letter: str | None = None
    enhancement: LLMEnhancement = Field(default_factory=LLMEnhancement)
    # Populated only when `build_packet(..., enrich=True)`: the research
    # checklist from `CompanyReconOutput.information_needed`, threaded
    # through `app.documents.enrichment_pipeline.EnrichmentResult` -- see
    # that module's docstring for why this must not be dropped. Empty when
    # enrichment was not requested, unavailable, or produced nothing to
    # verify.
    information_needed: list[str] = Field(default_factory=list)
    # Set only when `enrich=True` and enrichment did not succeed (no LLM
    # configured, no résumé file found, no company name known, or any
    # pipeline stage failed) -- explains *why* to a user who asked for it,
    # rather than silently producing an ordinary packet with no
    # explanation. `None` when enrichment was not requested or it
    # succeeded.
    enrichment_note: str | None = None
    follow_up_date: date
    created_at: datetime = Field(default_factory=datetime.now)


def _run_enrichment(
    job: ParsedJob, provider: LLMProvider, resume_path: Path | None
) -> tuple[str | None, list[str], str | None]:
    """Attempt the optional recon-aware enrichment pipeline.

    Returns `(cover_letter, information_needed, note)`. Never raises: every
    way enrichment can fail to run (no company name known, no résumé file
    on disk, no LLM configured, or any pipeline stage failing) is reported
    back as a human-readable `note` with `cover_letter=None` and
    `information_needed=[]`, so `build_packet` can still assemble an
    ordinary packet -- the no-API-key guarantee this project makes
    everywhere else applies to `--enrich` too.
    """
    if not job.company:
        return None, [], (
            "Enrichment unavailable: this job has no company name on file, so a "
            "company-recon-aware cover letter and research checklist could not be drafted."
        )

    resume_json = load_candidate_resume_json(resume_path)
    if resume_json is None:
        target = resume_path or DEFAULT_RESUME_PATH
        return None, [], (
            f"Enrichment unavailable: no résumé file found at {target} -- see the README for "
            "how to add one. The rest of this packet is unaffected."
        )

    result = generate_enriched_cover_letter(job.description_raw, job.company, resume_json, provider)
    if result is None:
        return None, [], (
            "Enrichment unavailable: no LLM is configured, or the enrichment pipeline could "
            "not complete. The rest of this packet is unaffected."
        )

    return result.cover_letter, result.information_needed, None


def build_packet(
    job: ParsedJob,
    fit: FitResult,
    variants: tuple[ResumeVariant, ...] | list[ResumeVariant],
    choice: VariantChoice,
    red_flags: RedFlagResult,
    provider: LLMProvider,
    created_on: date | None = None,
    include_cover_letter: bool = False,
    enrich: bool = False,
    resume_path: Path | None = None,
) -> PacketContent:
    created = created_on or date.today()
    variant = next(v for v in variants if v.id == choice.variant_id)

    try:
        enhancement = provider.complete_structured(
            enhancement_prompt(job, fit, choice.variant_name), LLMEnhancement
        )
    except LLMUnavailable:
        enhancement = LLMEnhancement()

    cover_letter = (
        generate_cover_letter(job, variant, provider) if include_cover_letter else None
    )

    information_needed: list[str] = []
    enrichment_note: str | None = None
    if enrich:
        # A successful recon-aware letter supersedes the plain one above --
        # it is strictly more tailored -- regardless of whether
        # `include_cover_letter` was also set. On any kind of unavailability
        # the plain letter (or lack of one) from above is left untouched and
        # only `enrichment_note` explains what did not happen.
        enriched_letter, information_needed, enrichment_note = _run_enrichment(
            job, provider, resume_path
        )
        if enriched_letter is not None:
            cover_letter = enriched_letter

    # See the module docstring: the *date* of `created_at` must always
    # match `created`, the same anchor `follow_up_date` is computed from,
    # so a caller who backdates `created_on` gets a filename and a
    # follow-up date that agree. The time-of-day is kept as "now" purely
    # for the human-readable "Created:" line -- it plays no role in any
    # date arithmetic or filename derivation.
    created_at = datetime.combine(created, datetime.now().time())

    return PacketContent(
        job=job,
        fit=fit,
        variant=variant,
        choice=choice,
        red_flags=red_flags,
        recruiter_message=generate_recruiter_message(job, fit, variant, provider),
        cover_letter=cover_letter,
        enhancement=enhancement,
        information_needed=information_needed,
        enrichment_note=enrichment_note,
        follow_up_date=business_days_after(created, FOLLOW_UP_BUSINESS_DAYS),
        created_at=created_at,
    )


def render_packet(content: PacketContent) -> str:
    template = TEMPLATE_ENV.get_template("application_packet.md")
    matched = [term for c in content.fit.components for term in c.matched_terms]
    emphasis = {s.lower() for s in content.variant.skill_emphasis}
    skills_to_emphasize = (
        sorted(set(matched) & emphasis) or list(content.variant.skill_emphasis[:6])
    )
    return template.render(
        job=content.job,
        fit=content.fit,
        choice=content.choice,
        red_flags=content.red_flags,
        summary=content.enhancement.summary or _truncate_summary(content.job.description_clean),
        tailored_summary=content.enhancement.suggested_positioning or content.variant.summary,
        skills_to_emphasize=skills_to_emphasize,
        weak_points=content.enhancement.weak_points,
        recruiter_message=content.recruiter_message,
        cover_letter=content.cover_letter,
        information_needed=content.information_needed,
        enrichment_note=content.enrichment_note,
        follow_up_date=content.follow_up_date.isoformat(),
        created_at=content.created_at.strftime("%Y-%m-%d %H:%M"),
    )


def export_packet(content: PacketContent, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / packet_filename(content.job, content.created_at.date())
    path.write_text(render_packet(content))
    return path
