from app.parsing.skill_extractor import extract_skills
from app.scoring.scoring_rules import load_rules


def test_extracts_terms_by_category():
    rules = load_rules()
    text = "You will build Playwright suites and evaluate RAG pipelines for a fintech client."
    found = extract_skills(text, rules)
    assert "playwright" in found["qa_sdet"]
    assert "rag" in found["ai_llm"]
    assert "fintech" in found["fintech_security"]


def test_is_case_insensitive():
    rules = load_rules()
    found = extract_skills("PLAYWRIGHT and Cypress", rules)
    assert set(found["qa_sdet"]) == {"cypress", "playwright"}


def test_matches_whole_words_only():
    rules = load_rules()
    found = extract_skills("We use a storage system with no relevant tooling.", rules)
    assert "rag" not in found.get("ai_llm", [])


def test_returns_empty_lists_for_categories_with_no_hits():
    rules = load_rules()
    found = extract_skills("Nothing relevant here at all.", rules)
    assert found["qa_sdet"] == []


def test_results_are_sorted_for_determinism():
    rules = load_rules()
    found = extract_skills("Cypress, Playwright, Selenium", rules)
    assert found["qa_sdet"] == sorted(found["qa_sdet"])


def test_all_category_keys_present_even_with_zero_hits():
    rules = load_rules()
    found = extract_skills("", rules)
    assert set(found.keys()) == set(rules.keywords.keys())
    for category in rules.keywords:
        assert found[category] == []


def test_matches_term_containing_slash():
    rules = load_rules()
    found = extract_skills("Our pipeline uses CI/CD extensively.", rules)
    assert "ci/cd" in found["qa_sdet"]


def test_does_not_match_slash_term_when_glued_to_other_characters():
    rules = load_rules()
    found = extract_skills("Something xci/cdy is not the real term.", rules)
    assert "ci/cd" not in found["qa_sdet"]


def test_matches_term_containing_hyphen():
    rules = load_rules()
    found = extract_skills("We are experimenting with multi-agent orchestration.", rules)
    assert "multi-agent" in found["ai_llm"]


def test_matches_term_containing_space():
    rules = load_rules()
    found = extract_skills("We need strong API testing coverage.", rules)
    assert "api testing" in found["qa_sdet"]


def test_matches_term_with_trailing_digit_and_rejects_longer_number():
    rules = load_rules()
    found = extract_skills("We are SOC 2 compliant.", rules)
    assert "soc 2" in found["fintech_security"]

    found_no_match = extract_skills("We are SOC 20 compliant.", rules)
    assert "soc 2" not in found_no_match["fintech_security"]


def test_does_not_match_short_term_as_substring_of_longer_word():
    rules = load_rules()
    found = extract_skills("Data isolation and isotope research only.", rules)
    assert "iso" not in found["fintech_security"]


def test_matches_plural_form_of_high_value_ai_terms():
    rules = load_rules()

    found = extract_skills("We must manage financial risks carefully.", rules)
    assert "risk" in found["fintech_security"]

    found = extract_skills("The model reduces hallucinations significantly.", rules)
    assert "hallucination" in found["ai_llm"]

    found = extract_skills("Our team focuses on model risks and governance.", rules)
    assert "model risk" in found["ai_llm"]

    found = extract_skills("Defending against prompt injections is critical.", rules)
    assert "prompt injection" in found["ai_llm"]


def test_plural_match_is_reported_as_canonical_singular_term():
    rules = load_rules()
    found = extract_skills("We must manage financial risks carefully.", rules)
    # The surface form in the text is "risks"; the reported term is always
    # the config spelling, "risk" — never the inflected form found.
    assert "risks" not in found["fintech_security"]
    assert "risk" in found["fintech_security"]


def test_does_not_match_adjectival_form_ending_in_y():
    rules = load_rules()
    found = extract_skills("This role involves risky scenarios.", rules)
    assert "risk" not in found["fintech_security"]


def test_term_already_ending_in_s_is_unaffected_by_plural_suffix():
    rules = load_rules()
    found = extract_skills("We enforce quality gates on every release.", rules)
    assert "quality gates" in found["qa_sdet"]
    # No accidental double-"s" matching for a term that already ends in "s".
    found_no_match = extract_skills("We enforce quality gatess on every release.", rules)
    assert "quality gates" not in found_no_match["qa_sdet"]


def test_soc_2_still_matches_and_still_rejects_soc_20_after_plural_fix():
    rules = load_rules()
    found = extract_skills("Our SOC 2 environment is audited annually.", rules)
    assert "soc 2" in found["fintech_security"]

    found_no_match = extract_skills("Our SOC 20 environment is audited annually.", rules)
    assert "soc 2" not in found_no_match["fintech_security"]


def test_rag_and_iso_substring_guarantee_holds_after_plural_fix():
    rules = load_rules()
    found = extract_skills("We use a storage system with no relevant tooling.", rules)
    assert "rag" not in found["ai_llm"]

    found = extract_skills("Data isolation and isotope research only.", rules)
    assert "iso" not in found["fintech_security"]
