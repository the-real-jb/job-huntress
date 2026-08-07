"""Repository-root path shared by any layer that needs to anchor a relative path.

`REPO_ROOT` is the single source of truth for "where is the repo root" --
both `app/config/settings.py` (to anchor a relative `DATA_DIR`/`DATABASE_URL`
so the CLI behaves identically regardless of the caller's working directory)
and `app/tracker/migrations.py` (to locate `alembic.ini` and the migration
scripts) need it. Living here, under `app/config`, keeps both consumers
layering-clean: `app/config` sits below every other layer in the
CLI -> services -> (ingest, parsing, scoring, documents, tracker) ->
(llm, db, security) stack (it is already imported by `app/tracker/db.py`),
so `app/tracker/migrations.py` importing from it is a normal downward
dependency, not a reversal -- whereas `app/config/settings.py` importing
from `app/tracker/migrations.py` would be.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
