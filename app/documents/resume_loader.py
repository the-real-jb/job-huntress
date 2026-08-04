"""Loads the candidate's résumé JSON for enrichment from a runtime-only,
gitignored location -- never from a path checked into the repository.

`app/documents/resume_template.json` and `app/documents/assets/` were a
real résumé and its supporting binary asset committed to the repo with the
owner's real name, email, city, and LinkedIn URL. They are being purged
from git history in a separate step; nothing in this codebase should
import or reference either path ever again.

`data/resumes/resume.json` is the replacement: a runtime file the user
supplies locally (never committed -- see `.gitignore`), read fresh on
every call rather than cached, since a user editing their résumé between
packet runs should see the change immediately without restarting the
process. Its absence is the expected state in a fresh checkout and must
degrade the same way a missing API key does -- `None`, not an exception --
since enrichment is optional and the core loop must never depend on it.
"""

from pathlib import Path

DEFAULT_RESUME_PATH = Path("data/resumes/resume.json")


def load_candidate_resume_json(path: Path | None = None) -> str | None:
    """Read the candidate's résumé JSON from disk, or `None` when it is
    absent or unreadable.

    Callers must treat `None` as "enrichment unavailable, degrade" -- never
    surface a raw `OSError` or `FileNotFoundError` to the user, since a
    missing résumé file is an expected, normal state (e.g. a fresh
    checkout, or a user who has not opted into `--enrich` yet).
    """
    target = path or DEFAULT_RESUME_PATH
    try:
        if not target.is_file():
            return None
        return target.read_text()
    except OSError:
        return None
