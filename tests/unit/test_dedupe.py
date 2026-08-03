from app.domain.job import ParsedJob
from app.ingest.dedupe import duplicate_key, find_existing
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def test_key_is_stable_and_case_insensitive():
    assert duplicate_key("Acme", "SDET", "https://x/1") == duplicate_key("acme", "sdet", "https://x/1")


def test_key_differs_for_different_roles():
    assert duplicate_key("Acme", "SDET", None) != duplicate_key("Acme", "QA Lead", None)


def test_find_existing_detects_prior_import(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        repo.add(JobLead(
            source="manual", company="Acme", role_title="SDET",
            source_url="https://x/1", description_raw="r", description_clean="c",
        ))
        job = ParsedJob(
            company="Acme", role_title="SDET", description_raw="r", description_clean="c"
        )
        assert find_existing(repo, job, "https://x/1") is not None


def test_find_existing_returns_none_for_new_job(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        job = ParsedJob(
            company="New Co", role_title="SDET", description_raw="r", description_clean="c"
        )
        assert find_existing(repo, job, None) is None


# --- Additional case below: pins the "|"-joined key's field-boundary bug. ---
# The brief's `duplicate_key` joins (company, role_title, source_url) with
# "|" before hashing. Because "|" is not excluded from candidate input, two
# genuinely different (company, role_title) pairs that happen to place a
# literal "|" at the boundary hash to the *same* key --
# ("A|B", "C", "") and ("A", "B|C", "") both join to "a|b|c|". The fixed
# implementation uses an ASCII unit separator (0x1f) that will not appear
# in ordinary job text, so the two pairs must produce different keys.
def test_key_does_not_collide_on_embedded_separator_boundary():
    assert duplicate_key("A|B", "C", None) != duplicate_key("A", "B|C", None)
