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
regardless of the lookaround. The lookarounds exist so that a short term
like "rag" does not fire on the "rag" inside "storage", or "iso" on the
"iso" inside "isotope" — i.e. to block substring false positives, not to
enforce exact singular/plural agreement.

Real postings pluralize freely ("risks", "hallucinations", "prompt
injections"), and several of the affected terms (`hallucination`,
`model risk`, `prompt injection`) are among the strongest possible AI-role
signals. To avoid silently missing them, each pattern optionally accepts a
trailing "s" — but only when the term's final character is an ASCII letter
and the term does not already end in "s". Terms ending in a digit or other
punctuation (e.g. "soc 2") get no such suffix, so the existing boundary
behavior there (matching "SOC 2" but not "SOC 20") is unchanged. A matched
plural is still reported under its canonical config spelling (e.g. "risk",
never "risks"), so scoring and the "matched terms" display always key off
the config term, and a posting containing both "risk" and "risks" still
counts as exactly one distinct match, not two.
"""

import re
from functools import lru_cache

from app.scoring.scoring_rules import ScoringRules


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    last_char = term[-1]
    allow_plural = last_char.isascii() and last_char.isalpha() and not term.endswith("s")
    suffix = "s?" if allow_plural else ""
    return re.compile(rf"(?<!\w){re.escape(term)}{suffix}(?!\w)", re.IGNORECASE)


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
