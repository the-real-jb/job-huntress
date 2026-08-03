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


# --- Additional cases below: pin the task-20 code-review fix. `find_existing` ---
# used to trust any `find_duplicate` hit unconditionally. Since `parse_job`
# never populates `company` and manual-paste imports (the primary ingest
# path) usually have no `source_url`, two entirely different postings that
# merely share a role_title collapsed into "the same job" -- the second
# import silently returned the first job's already-scored lead. These pin
# the fix: a hit is only real when backed by a matching source_url or
# identical description_raw text.


def test_duplicate_key_accepts_optional_description_raw_for_backward_compatibility():
    # Task 18's original 3-argument call sites (above) must keep working
    # unchanged; the 4th argument is additive, not a breaking change.
    assert duplicate_key("Acme", "SDET", None) == duplicate_key("Acme", "SDET", None, None)
    assert duplicate_key("Acme", "SDET", None, "text one") != duplicate_key(
        "Acme", "SDET", None, "text two"
    )


def test_find_existing_does_not_merge_two_different_postings_sharing_a_role_title(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        repo.add(
            JobLead(
                source="manual",
                role_title="QA Automation Engineer",
                description_raw="Acme, remote, $80/hr, Playwright and LLM eval.",
                description_clean="c",
            )
        )
        # A different posting that merely shares a role_title and has no
        # company or source_url on either side -- no real identity signal
        # in common at all.
        job = ParsedJob(
            role_title="QA Automation Engineer",
            description_raw="TotallyDifferent, onsite, $40/hr, must relocate.",
            description_clean="c",
        )
        assert find_existing(repo, job, None) is None


def test_find_existing_detects_a_true_duplicate_with_no_url_via_identical_text(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        repo.add(
            JobLead(
                source="manual",
                role_title="QA Automation Engineer",
                description_raw="Acme, remote, $80/hr, Playwright and LLM eval.",
                description_clean="c",
            )
        )
        # Same role_title AND identical posting text, still no company or
        # source_url -- this is a genuine re-paste of the same posting and
        # must be treated as a duplicate.
        job = ParsedJob(
            role_title="QA Automation Engineer",
            description_raw="Acme, remote, $80/hr, Playwright and LLM eval.",
            description_clean="c",
        )
        assert find_existing(repo, job, None) is not None
