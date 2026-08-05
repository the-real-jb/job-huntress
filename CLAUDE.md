# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Status

Phase 1 is implemented: the CLI, all seven commands, the deterministic parsing/scoring engine, and
the optional LLM-backed enrichment layer are in place and covered by the test suite (see `tests/`).

- **Spec:** `docs/superpowers/specs/2026-08-01-job-huntress-mvp-design.md`
- **Implementation plan:** `docs/superpowers/plans/2026-08-01-job-huntress-mvp.md` (task-by-task with TDD steps)
- **Source of truth for product requirements:** `handoff-doc.txt`

## Commands

```bash
# Install (once)
pip install -e ".[dev]"

# Run all tests
pytest

# Run a single test file
pytest tests/unit/test_fit_score.py -v

# Lint
ruff check .

# Type check
mypy --strict app/

# Run the CLI
python -m app ingest --file job_post.txt
python -m app score --job-id JOB_ID
python -m app packet --job-id JOB_ID [--cover-letter] [--enrich]
python -m app list --status apply_now
python -m app followups --due
python -m app export --job-id JOB_ID
```

## Architecture

Four layers with **one-directional** dependencies:

```
CLI  (app/__main__.py)           — arg parsing and output formatting only
 ↓
services/                        — the only layer combining I/O with domain logic
 ↓
ingest · parsing · scoring · documents · tracker
 ↓
llm · db · security
```

**Critical invariant:** `app/parsing/` and `app/scoring/` are **pure functions**. They have no I/O, no network access, no LLM calls, and no database. Text in, Pydantic model out. This is enforced by `tests/unit/test_layer_boundaries.py` using AST inspection.

**Domain models** live in `app/domain/` (added beyond the spec layout to prevent circular imports — `ParsedJob` is consumed by `parsing/`, `scoring/`, and `documents/`).

## Key Design Decisions

**Hybrid scoring:** The deterministic rules engine (`scoring/fit_score.py`) produces the fit score of record. The LLM produces only qualitative commentary (`LLMEnhancement`). LLM output never contributes to the numeric score.

**LLM is optional:** Parsing, scoring, variant selection, and packet export all run with no API key. The `NullProvider` raises `LLMUnavailable`; the CLI degrades to template-only output.

**Scoring config is data, not code:** Weights, keyword lists, and grade bands live in `config/scoring_rules.yml`. Tuning is a config edit, not a refactor.

**Resume variants are config:** `templates/resume_summary_variants.yml` holds the five variants. `ResumeVariant.file_path` is nullable in Phase 1.

**Deduplication:** Hash on `(company, role_title, source_url)`.

## Coding Standards

- Python 3.11+: use `str | None` syntax, never `Optional`
- Line length 100, double quotes (enforced by ruff)
- `ruff check` and `mypy --strict app/` must pass before every commit
- Missing data is priced, never raised: absent compensation → 5 pts, unclear work type → 5 pts

## Non-Negotiable Constraints

The tool must **never**:
- Auto-submit applications to any job board
- Send recruiter messages without explicit per-message approval
- Scrape behind authenticated sessions
- Fabricate experience, certifications, or compensation history

Every generated artifact is a draft for human review.

## Fit Scoring (100 points)

| Component | Points | Module |
|---|---|---|
| Work type fit | 20 | `scoring/fit_score.py` |
| Location / remote fit | 20 | `scoring/fit_score.py` |
| Compensation fit | 15 | `scoring/fit_score.py` |
| QA/SDET automation fit | 15 | `scoring/fit_score.py` |
| AI/LLM/RAG/governance fit | 20 | `scoring/fit_score.py` |
| Fintech/security/API/observability fit | 10 | `scoring/fit_score.py` |

Grades: **A** 85–100 (apply now) · **B** 70–84 (worth outreach) · **C** 55–69 (monitor) · **D** <55 (skip)

## Testing Strategy

- **Unit tests** (`tests/unit/`) are hermetic — no network, no filesystem writes outside `tmp_path`, no mocks of application code
- **Regression fixtures** (`tests/fixtures/jobs/`) — nine sample postings with committed expected-score snapshots prove scoring determinism
- **Integration tests** (`tests/integration/`) — full import→parse→score→packet→persist loop against a temp SQLite DB with `NullProvider`
- `conftest.py` provides a `settings` fixture with a temp-path database

## Phase Scope

Phase 1 only: SQLite-backed CLI tool. Deferred: Streamlit dashboard (Phase 2), DOCX generation (Phase 3), Gmail ingestion (Phase 4), follow-up automation (Phase 5).
