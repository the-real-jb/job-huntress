from app.documents.cover_letter_generator import generate_cover_letter
from app.documents.recruiter_message_generator import generate_recruiter_message, top_matches
from app.documents.resume_variant_selector import load_variants
from app.domain.enums import Grade
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult
from app.llm.provider import LLMUnavailable, NullProvider
from app.scoring.scoring_rules import load_rules


class FakeProvider:
    def __init__(self, text: str = "LLM-written message") -> None:
        self.text = text

    def complete_text(self, prompt: str) -> str:
        return self.text

    def complete_structured(self, prompt, schema):
        raise LLMUnavailable("not used")


JOB = ParsedJob(
    role_title="AI Quality Engineer", company="Acme",
    description_raw="r", description_clean="c",
    matched_skills={"ai_llm": ["llm evaluation", "rag"], "qa_sdet": ["playwright"]},
)
FIT = FitResult(
    total=88, grade=Grade.A,
    components=[
        ComponentScore(
            name="ai_llm", awarded=20, possible=20, reason="direct",
            matched_terms=["llm evaluation", "rag"],
        ),
        ComponentScore(
            name="qa_sdet", awarded=15, possible=15, reason="strong",
            matched_terms=["playwright"],
        ),
    ],
)


def test_falls_back_to_template_when_llm_unavailable():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], NullProvider())
    assert "AI Quality Engineer" in message
    assert "Acme" in message
    assert "JB" in message


def test_uses_llm_output_when_available():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], FakeProvider())
    assert message == "LLM-written message"


def test_template_message_stays_under_word_limit():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], NullProvider())
    assert len(message.split()) <= 160


def test_top_matches_returns_highest_scoring_terms_first():
    matches = top_matches(FIT, limit=3)
    assert matches[0] in ("llm evaluation", "rag")
    assert len(matches) <= 3


def test_cover_letter_falls_back_to_template():
    letter = generate_cover_letter(JOB, load_variants()[0], NullProvider())
    assert letter is not None
    assert "AI Quality Engineer" in letter


def test_generated_text_contains_no_fabricated_credentials():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], NullProvider())
    for forbidden in ["PhD", "certified", "10 years", "Master's"]:
        assert forbidden.lower() not in message.lower()


# --- Additional coverage beyond the brief's floor ---


def test_cover_letter_uses_llm_output_when_available():
    """Mirrors the recruiter-message LLM-path test: the cover letter
    generator must also prefer the provider's text over the template
    when the provider succeeds, not just when it fails."""
    letter = generate_cover_letter(JOB, load_variants()[0], FakeProvider("LLM cover letter"))
    assert letter == "LLM cover letter"


def test_cover_letter_contains_no_fabricated_credentials():
    letter = generate_cover_letter(JOB, load_variants()[0], NullProvider())
    assert letter is not None
    for forbidden in ["PhD", "certified", "10 years", "Master's"]:
        assert forbidden.lower() not in letter.lower()


def test_recruiter_message_renders_coherently_with_no_company_or_title_or_matches():
    """A data-poor job (no role_title, no company, no matched terms) must
    still produce a coherent, sendable draft -- not a literal "None" leaking
    into the text and not a grammatically broken sentence like "the this
    role role" from naively substituting a fallback string into a template
    slot that already supplies the word "role"."""
    sparse_job = ParsedJob(description_raw="r", description_clean="c")
    empty_fit = FitResult(total=0, grade=Grade.D, components=[])
    message = generate_recruiter_message(sparse_job, empty_fit, load_variants()[0], NullProvider())
    assert "None" not in message
    assert "this role role" not in message.lower()
    assert "this opportunity" in message.lower()
    assert "JB" in message


def test_cover_letter_renders_coherently_with_no_company_or_title():
    sparse_job = ParsedJob(description_raw="r", description_clean="c")
    letter = generate_cover_letter(sparse_job, load_variants()[0], NullProvider())
    assert letter is not None
    assert "None" not in letter
    assert "this role role" not in letter.lower()
    assert "this opportunity" in letter.lower()


def test_cover_letter_has_no_leading_space_paragraph_when_no_top_matches():
    """generate_cover_letter never passes a non-empty top_matches (it takes
    no FitResult), so the `{% if top_matches %}...{% endif %}` branch in
    cover_letter.md is always false in practice. The literal text that
    follows that tag must not carry a leading space into its own paragraph
    -- otherwise every fallback cover letter, not just an edge case, would
    read "\\n\\n I've owned test frameworks..." with a stray leading space."""
    letter = generate_cover_letter(JOB, load_variants()[0], NullProvider())
    assert letter is not None
    assert "\n I've owned" not in letter
    assert "\nI've owned" in letter


def test_cover_letter_separates_opening_sentence_from_summary_with_a_blank_line():
    """The opening sentence and the resume-variant summary are meant to read
    as two distinct paragraphs. A naive template with a block tag ending a
    line right before a blank-line separator silently collapses that blank
    line under `trim_blocks`, gluing the two paragraphs together."""
    letter = generate_cover_letter(JOB, load_variants()[0], NullProvider())
    assert letter is not None
    assert "\n\n" + load_variants()[0].summary in letter


def test_top_matches_respects_limit_exactly():
    fit = FitResult(
        total=100, grade=Grade.A,
        components=[
            ComponentScore(
                name="ai_llm", awarded=20, possible=20, reason="direct",
                matched_terms=["a", "b", "c", "d", "e"],
            ),
        ],
    )
    assert top_matches(fit, limit=2) == ["a", "b"]
    assert top_matches(fit, limit=5) == ["a", "b", "c", "d", "e"]
    assert top_matches(fit, limit=10) == ["a", "b", "c", "d", "e"]


# --- Capability preference (item: no more "deepeval" beating "hallucination"
# purely because it sorts first alphabetically) ---


def test_top_matches_prefers_capability_terms_over_bare_product_names():
    """Within a single component, a term already judged a *direct* target

    match by the scoring config (`ai_direct_match`) must be preferred over
    a bare product/library name that merely happens to sort earlier
    alphabetically. "deepeval" is a library, not a reason a role stood
    out; "hallucination" is a strong, direct-match signal and must win a
    size-limited top-matches list."""
    rules = load_rules()
    fit = FitResult(
        total=20, grade=Grade.A,
        components=[
            ComponentScore(
                name="ai_llm", awarded=20, possible=20, reason="direct",
                matched_terms=["deepeval", "drift detection", "hallucination"],
            ),
        ],
    )
    assert top_matches(fit, rules=rules, limit=1) == ["hallucination"]


def test_top_matches_without_rules_keeps_original_alphabetical_order():
    """`rules` is optional and defaults to no preference: a caller

    exercising pure ranking/limit behavior in isolation (as the other
    tests in this module do) keeps getting each component's terms in
    their original order."""
    fit = FitResult(
        total=20, grade=Grade.A,
        components=[
            ComponentScore(
                name="ai_llm", awarded=20, possible=20, reason="direct",
                matched_terms=["deepeval", "hallucination"],
            ),
        ],
    )
    assert top_matches(fit, limit=1) == ["deepeval"]


def test_recruiter_message_template_fallback_leads_with_a_capability_not_a_tool_name():
    """End-to-end through the template fallback path (no LLM configured,

    `rules` not explicitly passed -- `generate_recruiter_message` must
    default to the real on-disk config): the "stood out because it
    combines ..." sentence must lead with a real signal, not a bare
    library name that only wins alphabetically."""
    job = ParsedJob(
        role_title="AI Quality Engineer", company="Acme",
        description_raw="r", description_clean="c",
        matched_skills={"ai_llm": ["deepeval", "hallucination", "drift detection"]},
    )
    fit = FitResult(
        total=20, grade=Grade.A,
        components=[
            ComponentScore(
                name="ai_llm", awarded=20, possible=20, reason="direct",
                matched_terms=["deepeval", "hallucination", "drift detection"],
            ),
        ],
    )
    message = generate_recruiter_message(job, fit, load_variants()[0], NullProvider())
    assert message.index("hallucination") < message.index("deepeval")


def test_top_matches_tie_break_is_stable_component_order_not_arbitrary():
    """Two components with equal `awarded` must not produce run-to-run
    variation in which one's terms come first. `score_job` always builds
    `FitResult.components` in a fixed category order, and `sorted` is
    stable, so a tie must resolve to the original list order -- the first
    declared component's terms come first, every time."""
    fit = FitResult(
        total=30, grade=Grade.B,
        components=[
            ComponentScore(
                name="qa_sdet", awarded=15, possible=15, reason="tie",
                matched_terms=["playwright"],
            ),
            ComponentScore(
                name="ai_llm", awarded=15, possible=15, reason="tie", matched_terms=["rag"]
            ),
        ],
    )
    first = top_matches(fit, limit=3)
    second = top_matches(fit, limit=3)
    assert first == second == ["playwright", "rag"]
