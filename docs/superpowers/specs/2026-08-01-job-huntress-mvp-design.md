# job-huntress MVP Design

**Date:** 2026-08-01
**Status:** Approved
**Scope:** Phase 1 (MVP foundation) only
**Source of truth:** `handoff-doc.txt` at repo root

---

## 1. Purpose and Scope

`job-huntress` is a local-first, human-in-the-loop tool that helps a Senior SDET moving into AI
quality engineering find, score, and prepare applications for AI consulting and contract work.

This spec covers **Phase 1 only**: the core loop from job text to a reviewed application packet.
The handoff doc defines five phases; each later phase gets its own spec, plan, and build cycle.

Phase 1 delivers:

- SQLite-backed job tracker
- Manual job import (file, stdin) and best-effort URL import
- Deterministic job parsing and fit scoring
- Resume variant recommendation
- Recruiter message and cover letter drafting
- Markdown application packet export
- CLI covering the handoff doc §16 commands
- Unit, integration, and regression test suites

Deferred: Streamlit dashboard (Phase 2), DOCX generation (Phase 3), Gmail ingestion (Phase 4),
follow-up automation (Phase 5).

## 2. Non-Negotiable Constraints

These override any convenience argument. The tool must never:

- Auto-submit applications to any job board
- Bypass CAPTCHA or anti-bot controls
- Scrape behind authenticated sessions without an official API or export
- Send recruiter messages without explicit per-message approval
- Fabricate experience, certifications, degrees, or compensation history
- Create fake identities or alternate profiles
- Alter resume content in a way that breaks factual accuracy

Every generated artifact is a draft for human review. No code path in this project may perform an
outward-facing action without an explicit approval step.

## 3. Key Decisions

### 3.1 Hybrid scoring — deterministic score, LLM commentary

The handoff doc contains a contradiction: §23 requires a "deterministic" and "explainable" fit
score, while §12's fit-analysis prompt asks an LLM to return `total_score` and `grade` directly.
An LLM scorer is neither reproducible nor able to show its arithmetic.

**Resolution:** the deterministic rules engine produces the score of record. The LLM produces a
separate qualitative read (`suggested_positioning`, `recruiter_pitch_angle`, `weak_points`,
`summary`) that is stored alongside the score but never contributes to it.

### 3.2 Rules-baseline extraction, LLM as enhancement

Compensation, location, remote status, and contract type are highly regular text; regex handles
them and is trivially unit-testable. Skill extraction is keyword matching against the §9 lists,
which is already how scoring is defined.

**Resolution:** the full parse-score-recommend path runs with zero API calls. The LLM adds only
what rules cannot: prose summary, nuanced red-flag judgment, positioning angle, and message
drafting. This makes §18's unit tests hermetic — no mocks, no network.

### 3.3 Pluggable provider, Anthropic default

A two-method protocol with three implementations: `AnthropicProvider` (default, Claude Sonnet 5),
`OpenAIProvider` (named in §6), and `NullProvider` (raises `LLMUnavailable`). Not a plugin
framework — one narrow interface, adapters are ~50 lines each.

### 3.4 URL ingest with graceful fallback

§16 lists `ingest --url` and §6 names trafilatura. Major job boards return JS shells or 403 to a
plain fetch, and §4 forbids the workarounds. The URL path therefore attempts robots-respecting
extraction, succeeds on ATS pages (Greenhouse, Lever, Workday), and on block or thin extraction
tells the user to paste the description instead.

### 3.5 Scope calls made against the handoff doc

- **Resume files are not an MVP dependency.** Phase 1 acceptance requires only *recommending* a
  variant and drafting a summary. The five variants live in `templates/resume_summary_variants.yml`,
  seeded from §10 and §26. `ResumeVariant.file_path` stays nullable until real resumes are added.
- **Dedupe ships in MVP**, not Phase 4. Hash on `(company, role_title, source_url)`.
- **Repo name stays `job-huntress`**; the Python package is `app/` per §7.

## 4. Architecture

Four layers with dependencies flowing one direction only:

```
CLI  (app/__main__.py)
 ↓
services  (import_job, score_job, build_packet — orchestration only)
 ↓
ingest · parsing · scoring · documents · tracker
 ↓
llm (protocol) · db (SQLModel) · security
```

**Load-bearing rule:** `parsing/` and `scoring/` are pure functions. No I/O, no network, no LLM,
no database. Text in, Pydantic model out. This makes determinism and explainability structural
rather than a matter of discipline, and it is why the unit tests need no mocks.

`services/` is the only layer that may combine I/O with domain logic. The CLI contains argument
parsing and output formatting only — no business rules.

## 5. Module Layout

```
job-huntress/
  README.md
  pyproject.toml
  .env.example
  .gitignore

  app/
    __init__.py
    __main__.py                     # CLI entry point

    config/
      settings.py                   # pydantic-settings, startup validation

    services/
      import_job.py
      score_job.py
      build_packet.py

    ingest/
      manual_import.py              # file and stdin
      job_url_parser.py             # robots check, fetch, trafilatura
      source_normalizer.py
      dedupe.py

    parsing/
      job_parser.py                 # orchestrates the extractors
      compensation_parser.py
      location_parser.py
      remote_status_parser.py
      contract_type_parser.py
      skill_extractor.py

    scoring/
      fit_score.py                  # pure scoring function
      scoring_rules.py              # weights and keyword lists as data
      red_flags.py

    documents/
      resume_variant_selector.py
      recruiter_message_generator.py
      cover_letter_generator.py
      application_packet.py

    tracker/
      db.py
      models.py                     # SQLModel entities
      repository.py
      status_manager.py             # guards status transitions

    llm/
      provider.py                   # Protocol + Anthropic + OpenAI + Null
      prompts.py
      structured_outputs.py

    security/
      pii_redaction.py
      audit_log.py

  data/
    resumes/variants/
    job_posts/
    exports/
    application_packets/

  templates/
    recruiter_dm.md
    cover_letter.md
    resume_summary_variants.yml
    application_packet.md

  tests/
    fixtures/jobs/                  # 9 sample postings + expected-score snapshots
    unit/
    integration/
```

## 6. Data Model

### In-memory (Pydantic, no persistence)

`RawSource` — `source`, `source_url`, `raw_text`, `fetched_at`

`ParsedJob` — the §12 extraction fields plus `extraction_notes: list[ExtractionNote]`. Every field
that can be absent is `| None`. Nothing raises on a missing field.

`ComponentScore` — `name`, `awarded`, `possible`, `reason`, `matched_terms: list[str]`

`FitResult` — `total: int`, `grade: str`, `components: list[ComponentScore]`. The `components`
list *is* the explanation; the packet renders it as a table.

`ResumeVariant` — `id`, `name`, `target_roles`, `summary`, `skill_emphasis`,
`bullet_priority_rules`, `file_path | None`. Loaded from `templates/resume_summary_variants.yml`
at startup. **Not a database entity in Phase 1** — the variant set is configuration, not user data.

`VariantChoice` — `variant_id`, `variant_name`, `rationale`, `runner_up`

`LLMEnhancement` — `summary`, `suggested_positioning`, `recruiter_pitch_angle`, `weak_points`,
`strongest_matches`. All optional; absent when the provider is unavailable.

### Persisted (SQLModel)

`JobLead` — the §8 field list, with `red_flags`, `matched_keywords`, `missing_keywords` stored as
JSON columns and `score_breakdown` added as JSON so explanations survive a restart.

`ApplicationPacket` — `id`, `job_lead_id`, `resume_variant`, `tailored_summary`,
`recruiter_message`, `cover_letter | None`, `application_notes`, `created_at`, `export_path`

`AuditEvent` — `id`, `event_type`, `job_lead_id | None`, `payload: JSON`, `created_at`.
Append-only.

`SchemaVersion` — single row, integer. Alembic arrives with Phase 2.

### Status values

`new`, `reviewed`, `apply_now`, `drafted`, `applied`, `follow_up_due`, `interviewing`, `rejected`,
`closed`, `skip`. `status_manager.py` rejects transitions not in the allowed map.

## 7. Fit Scoring

Total 100 points across six components, weights and keyword lists defined in `scoring_rules.py`
as data so tuning is a config edit rather than a refactor.

| Component | Points | Rule source |
|---|---|---|
| Work type fit | 20 | handoff §9 |
| Location / remote fit | 20 | handoff §9 |
| Compensation fit | 15 | handoff §9 |
| QA/SDET automation fit | 15 | handoff §9 |
| AI/LLM/RAG/governance fit | 20 | handoff §9 |
| Fintech/security/API/observability fit | 10 | handoff §9 |

Unknowns are priced, not errored: absent compensation scores 5, unclear work type scores 5.

Grade bands: **A** 85–100 (apply now), **B** 70–84 (worth outreach), **C** 55–69 (monitor),
**D** below 55 (skip).

`red_flags.py` runs the §19 checks and emits `red_flags: list[str]`,
`risk_level: low | medium | high`, and `recommendation: apply | investigate | skip`.

## 8. Resume Variant Selection

Deterministic. Each of the five §10 variants declares `target_roles` and `skill_emphasis` in
`resume_summary_variants.yml`. Selection scores the overlap between the job's matched signal
categories and each variant's declared emphasis, tie-broken by the job's highest-scoring fit
component. Returns the winner plus the runner-up and a human-readable rationale.

Pure function. Unit-testable against the nine fixtures.

## 9. LLM Boundary

```python
class LLMProvider(Protocol):
    def complete_structured(self, prompt: str, schema: type[T]) -> T: ...
    def complete_text(self, prompt: str) -> str: ...
```

The enhancement step sits between scoring and packet assembly and touches nothing upstream.
Remove it and the packet still contains a scored, graded, variant-matched job with a templated
recruiter message from §13 — only the positioning narrative is missing.

Prompts live in `prompts.py`, seeded from §12. The fit-analysis prompt is trimmed to its
qualitative fields; `total_score` and `grade` are removed, since those come from the rules engine.

## 10. Application Packet

Contents per §11: job summary, fit score with component breakdown, recommended variant, tailored
summary, skills to emphasize, risk and gap notes, recruiter message, optional cover letter,
manual application checklist, follow-up date.

The follow-up date on a packet is **provisional**: 5 business days from the packet's creation date,
since the packet is generated before the user applies. It is recalculated from the real
`date_applied` when status moves to `applied`.

Filename: `YYYY-MM-DD_company_role_application-packet.md`, written to `data/application_packets/`.

Generated for A and B grades on request; the CLI will generate for any grade if asked explicitly.

## 11. CLI Surface

Per §16:

```
python -m app ingest --file job_post.txt
python -m app ingest --url "https://example.com/job"
python -m app ingest --stdin
python -m app score --job-id JOB_ID
python -m app packet --job-id JOB_ID [--cover-letter]
python -m app list --status apply_now
python -m app followups --due
python -m app export --job-id JOB_ID
```

`followups --due` is read-only in Phase 1: it computes due dates from the §14 schedule
(5 / 10 / 15 business days) and lists them. Draft generation and calendar export are Phase 5.

## 12. Error Handling

Degradation rather than exceptions at every boundary:

- **Blocked or thin URL extraction** → typed `ThinExtraction` / `FetchBlocked` → CLI instructs the
  user to paste the description
- **Missing parse field** → `None` plus an `ExtractionNote` → scored as unknown per §9
- **LLM timeout, refusal, or missing key** → template-only packet, `llm_unavailable` recorded in
  the audit log, exit code 0
- **Database** → `create_all` plus a `schema_version` row for MVP

An unparseable job is still a stored job. The user can fill gaps manually.

## 13. Security

Per §17:

- `pydantic-settings` validates required environment variables at startup; `.env` is gitignored and
  `.env.example` is committed
- `pii_redaction.redact()` is wired into the log formatter — emails, phones, addresses
- No resume text or job description body is logged at INFO or above
- `audit_log.py` records the eight §17 events: `job_imported`, `job_scored`, `packet_generated`,
  `resume_variant_selected`, `message_generated`, `status_changed`, `follow_up_due`,
  `application_marked_submitted`
- Local-first storage by default; no telemetry

## 14. Testing Strategy

**Unit** — the eight §18 targets as pure functions with zero network: compensation parsing,
location parsing, remote-status classification, contract-type classification, skill extraction,
fit scoring, resume variant selection, red-flag detection.

**Regression fixtures** — the nine §18 sample postings in `tests/fixtures/jobs/`, each with a
committed expected-score snapshot. This is simultaneously the regression suite and the proof that
scoring is deterministic. Golden grade assertions:

| Fixture | Expected grade |
|---|---|
| AI QA Engineer | A |
| LLM Evaluation Consultant | A |
| AI Governance Consultant | A or B |
| Agentic AI Security Consultant | A or B |
| Senior SDET | B |
| Generic ML Engineer | C or D |
| Low-quality spam job | D + high risk |
| Underpaid role | D |
| Out-of-location role | D |

**Integration** — import → parse → score → packet → persist against a temp SQLite database with a
fake provider injected.

**Tooling** — `pytest`, `pytest-cov`, `ruff`, `mypy --strict` on `app/`.

## 15. Definition of Done

Phase 1 is complete when:

- Ten real job descriptions import successfully
- Each receives a deterministic fit score, identical across re-runs
- Every score renders a component breakdown traceable to matched terms
- Resume variant recommendation works and explains itself
- Application packet generation works and writes to disk
- Data persists between runs
- Status updates work and reject invalid transitions
- The full test suite passes; `ruff` and `mypy --strict` are clean
- The core loop runs end to end with no API key configured
- No automatic application submission exists anywhere in the codebase
- README documents safe usage boundaries

## 16. Out of Scope

Phase 2 dashboard, Phase 3 DOCX generation and resume tailoring, Phase 4 Gmail ingestion, Phase 5
follow-up drafting and calendar export, Google Sheets sync, Postgres, Notion/Airtable connectors.
