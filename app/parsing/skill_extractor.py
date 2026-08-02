"""Whole-word extraction of scoring keywords from job posting text.

Pure, dependency-free string parsing: no I/O, no network, no LLM calls.

Each configured term (from `app.scoring.scoring_rules.ScoringRules.keywords`)
is matched with a compiled pattern anchored by `(?<!\\w)` / `(?!\\w)`
lookarounds rather than `\\b` word boundaries. This matters for terms that
are not plain words: "ci/cd" ends in a word character with a non-word
character ("/") inside it, "soc 2" ends in a digit, and "multi-agent" /
"end-to-end testing" contain hyphens. `\\w`-based lookarounds treat every
one of these correctly because they only constrain what sits *outside* the
literal match — the punctuation inside the term is matched literally,
regardless of the lookaround. The lookarounds exist specifically so that a
short term like "rag" does not fire on the "rag" inside "storage", and so
that "risk" does not fire on "risks" or "risky" (the trailing `(?!\\w)`
rejects a trailing word character, including a trailing "s").
"""

import re
from functools import lru_cache

from app.scoring.scoring_rules import ScoringRules


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def extract_skills(text: str, rules: ScoringRules) -> dict[str, list[str]]:
    """Return, per keyword category, the sorted list of terms found in `text`.

    Every category key from `rules.keywords` is present in the result, even
    when no terms in that category were found (an empty list).
    """
    found: dict[str, list[str]] = {}
    for category, terms in rules.keywords.items():
        matches = [term for term in terms if _term_pattern(term).search(text)]
        found[category] = sorted(matches)
    return found
