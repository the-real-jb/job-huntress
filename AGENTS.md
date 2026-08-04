# Repository Guidelines

## Project Structure & Module Organization

Application code lives in `app/`. Keep CLI parsing in `app/cli.py` and `app/__main__.py`,
orchestration in `app/services/`, pure extraction and scoring in `app/parsing/` and `app/scoring/`,
persistence in `app/tracker/`, and generated-material logic in `app/documents/`. Configuration
belongs in `config/`, Jinja/YAML assets in `templates/`, and architecture records in
`docs/superpowers/`. Tests mirror the runtime layers under `tests/unit/`, `tests/integration/`, and
`tests/regression/`; reusable inputs live in `tests/fixtures/`.

## Build, Test, and Development Commands

- `python -m venv .venv && source .venv/bin/activate` creates the local environment.
- `pip install -e ".[dev]"` installs the package and development tools in editable mode.
- `python -m app --help` displays the current CLI; for example,
  `python -m app ingest --file tests/fixtures/jobs/ai_qa_engineer.txt` exercises ingestion.
- `pytest --cov=app tests/` runs unit, integration, and golden-score regression tests.
- `ruff check .` enforces lint and import rules; use `ruff check . --fix` only for safe mechanical
  fixes.
- `mypy --strict app/` verifies the strict typing contract.

## Coding Style & Naming Conventions

Target Python 3.11+, four-space indentation, explicit type annotations, and a 100-character line
limit. Ruff owns formatting-related lint rules and import ordering. Use `snake_case` for modules,
functions, and variables; `PascalCase` for classes and Pydantic/SQLModel types; and
`UPPER_SNAKE_CASE` for constants. Keep parsing and scoring deterministic and free of database,
network, CLI, Rich, or LLM imports. Put cross-layer coordination in services rather than
repositories or presentation code.

## Testing Guidelines

Name test files `test_<behavior>.py` and tests `test_<expected_outcome>`. Add focused unit coverage
for pure logic, integration coverage for CLI/database workflows, and regression fixtures whenever
scoring behavior changes. No numeric coverage threshold is configured, but new branches and failure
paths should be exercised. Tests must run without API keys or network access.

## Commit & Pull Request Guidelines

Recent history uses concise Conventional Commit subjects such as `feat:`, `fix:`, `test:`, and
`docs:`; add a scope when useful, for example `feat(documents): add claim validation`. Keep commits
single-purpose. Pull requests should explain the user-visible outcome, note schema/config changes,
list verification commands, and link relevant issues or specs. Include terminal output or
screenshots when CLI rendering changes.

## Security & Human Review

Never commit `.env`, credentials, resumes, or generated private artifacts. Do not bypass CAPTCHA,
scrape authenticated pages, fabricate candidate claims, submit applications, or send messages.
Preserve source provenance, deterministic score explanations, and explicit human review.
