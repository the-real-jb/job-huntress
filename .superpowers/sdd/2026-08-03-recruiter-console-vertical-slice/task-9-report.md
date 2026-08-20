# Task 9 Report — Demo Scan, Job Query, Status, and Reset Commands

## Outcome

Added source-scan selection, recruiter job list/detail/status commands, and a guarded demo reset.
The nested `jobs status` and retained flat `status` callbacks now share one transaction that writes
the status update, an audit event, and a public outbox event together. The reset deletes only the
database graph that originates with `SourceDefinition.id == "demo"`; source configuration and all
packet files remain intact.

## TDD Evidence

### RED

```text
.venv/bin/pytest tests/unit/test_job_workflow_service.py tests/integration/test_console_demo.py \
  tests/integration/test_console_jobs.py -v

ModuleNotFoundError: No module named 'app.services.demo_reset'
```

The initial failing test collection established the missing reset/service boundary before any Task
9 production implementation was added.

### Final Verification

```text
.venv/bin/pytest tests/unit/test_job_workflow_service.py tests/integration/test_console_demo.py \
  tests/integration/test_console_jobs.py tests/integration/test_console_shell.py \
  tests/integration/test_cli.py tests/unit/test_console_output.py -v
35 passed in 2.05s

.venv/bin/ruff check .
All checks passed!

.venv/bin/mypy --strict app/
Success: no issues found in 92 source files

.venv/bin/pytest --cov=app tests/
687 passed in 10.25s
TOTAL 4225 statements, 412 missed, 90% coverage

git diff --check
clean
```

## Self-Review

- `scan run` accepts only one explicit selector (`--subscription`, `--source`, or `--all`) and
  defaults safely to the offline demo. IMAP remains under `scan inbox` and `scan-inbox`.
- Machine scan, job, and reset output is emitted through the existing versioned envelope and never
  mixes human tables, progress, or confirmation text into stdout.
- Reset recomputes its plan inside the mutation transaction, deletes in the prescribed dependency
  order, keeps the demo definition/subscription, reports retained packet paths, and rolls back on
  deterministic post-delete failure injection.
- Job reference resolution supports lead IDs, `source:external` aliases, and bare external IDs only
  when unique. Detail output carries current-snapshot and finding provenance.
- No command submits an application, sends a message, reads authentication credentials, or performs
  live/authenticated scraping. All automated scans use isolated temporary SQLite databases.

## Concerns

None. The ignored default `data/job_huntress.db` was not opened, reset, or modified.
