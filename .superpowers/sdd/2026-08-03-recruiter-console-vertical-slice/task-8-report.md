# Task 8 Report — Typer/Rich Console Shell

## Outcome

Replaced the argparse shell with a single Typer application exposed by both
`python -m app` and the installed `huntress` entry point. The seven original
flat commands retain their options and integer `main([...])` return contract.

The source-scan namespace is now `huntress scan run`; the previous IMAP scan
is deliberately available as `huntress scan inbox` and the `scan-inbox` root
compatibility alias. This reserves `scan` for recruiter-source scans while
keeping email-alert ingestion reachable without restoring the conflicting
flat command.

## Implementation Decisions

- Added lazy `ConsoleContext` composition: database initialization occurs only
  when a command reads `engine`, never on help rendering.
- Added `OutputFormat`, versioned JSON/JSONL envelopes, deterministic key
  ordering, Rich stdout rendering, and a separate stderr error renderer.
- Re-registered legacy callbacks without a second parser. Human output stays
  text-compatible, while `--format json` and `--format jsonl` carry only
  data envelopes on stdout.
- Added `scan`, `jobs`, `review`, and `demo` groups. `scan run` and `demo run`
  use the offline-safe demo source by default; no API key or network is needed.
- Added explicit Click dependency because the available Typer distribution did
  not install Click transitively in this environment.

## TDD Evidence

### RED

```text
.venv/bin/pytest tests/unit/test_console_output.py tests/integration/test_console_shell.py \
  tests/integration/test_cli.py -v
```

Observed expected collection failures: `app.console` and `typer` were absent.

### GREEN and Final Verification

```text
.venv/bin/pytest tests/unit/test_console_output.py tests/integration/test_console_shell.py \
  tests/integration/test_cli.py -v
22 passed in 1.63s

.venv/bin/pytest --cov=app tests/
674 passed in 10.27s

.venv/bin/ruff check .
All checks passed!

.venv/bin/mypy --strict app/
Success: no issues found in 86 source files

git diff --check
clean
```

`python -m app --help` and `huntress --help` both exited zero and listed the
new groups plus all compatibility commands.

## Self-Review

- `--help` does not initialize SQLite; focused coverage replaces the engine
  constructor with a failure to prove this boundary.
- JSON/JSONL output is sorted, contains no ANSI sequences, and never combines
  diagnostics with stdout data.
- IMAP tests cover both `scan inbox` and `scan-inbox`; legacy functional tests
  exercise the root alias's credential, dry-run, stub, and invalid-duration
  behavior.
- No command submits an application, sends a message, prompts outside an
  actual CLI interaction, or performs authenticated scraping.

## Concerns

A manual `scan run` smoke check intentionally used the worktree's default,
ignored SQLite database and added the three offline demo records. It was left
in place rather than deleting an ignored local database that could contain
user data; automated tests use isolated temporary databases.

## Fix Round 1 — Machine-Output Shell Coverage

### Finding Addressed

`The machine-output contract lacks command-level integration coverage. The unit tests exercise emit() directly, while the shell tests cover help, return codes, and IMAP routing but never invoke the Typer application with --format json or --format jsonl (tests/unit/test_console_output.py:7, tests/unit/test_console_output.py:21, tests/integration/test_console_shell.py:48). Consequently, stable envelopes, stdout/stderr isolation on callback failures, and non-prompting behavior are not proven through the actual shell. Add success and failure CliRunner tests for both formats, asserting parseable stdout, diagnostics only on stderr, no ANSI, and no prompt text.`

### Test-First Coverage

Added real `CliRunner` coverage before changing production code. Both
`--format json` and `--format jsonl` run a successful `ingest` callback and
assert a parseable versioned envelope with no human text or ANSI. Both formats
also run the real missing-packet failure path and assert empty stdout plus a
stderr-only diagnostic. A test-only prompt guard proves neither callback asks
for interactive input.

The callbacks already satisfied these contracts; no production defect was
exposed and no production code changed in this round.

### Verification

```text
.venv/bin/pytest tests/integration/test_console_shell.py tests/integration/test_cli.py \
  tests/unit/test_console_output.py -v
26 passed in 1.69s

.venv/bin/ruff check app/cli.py app/console tests/integration/test_console_shell.py \
  tests/integration/test_cli.py tests/unit/test_console_output.py
All checks passed!

.venv/bin/mypy --strict app/
Success: no issues found in 86 source files

git diff --check
clean
```

### Self-Review

- Replacing `emit()` with human printing, leaking an error to stdout, emitting
  ANSI, or introducing a Typer prompt makes the new shell tests fail.
- The tests invoke the registered Typer application rather than a rendering
  helper, and use a real temporary SQLite database for the success path.
