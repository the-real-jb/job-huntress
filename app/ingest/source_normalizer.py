"""Maps a job posting's source URL to a short, stable source label.

Board matching is anchored to the domain boundary: a host matches a known
board only if it *is* that domain or is a subdomain of it (`host == domain`
or `host.endswith("." + domain)`). A bare `host.endswith(domain)` substring
check -- the naive version of this function -- would also match any host
that merely *ends in* the right characters with no dot boundary at all:
`notgreenhouse.io` satisfies `endswith("greenhouse.io")`, and
`evil-lever.co` satisfies `endswith("lever.co")`, despite neither being
the real board or a subdomain of it. Nothing here fetches or trusts the
URL's contents, but the label is more than cosmetic once anything
downstream keys behavior off of it (e.g. a per-board parser or fetch
policy in a later task), so an attacker-chosen lookalike domain should
not be able to borrow a trusted board's label.
"""

from urllib.parse import urlparse

_KNOWN_BOARDS = {
    "greenhouse.io": "greenhouse",
    "lever.co": "lever",
    "linkedin.com": "linkedin",
    "indeed.com": "indeed",
    "dice.com": "dice",
    "myworkdayjobs.com": "workday",
    "ashbyhq.com": "ashby",
}


def normalize_source(url: str | None) -> str:
    """Return a short source label for `url`.

    Returns "manual" for `None`, a scheme-less URL (no parseable host), or
    a URL with no host component (e.g. `file://`). Returns the known
    board's short name for a URL on or under one of `_KNOWN_BOARDS`'
    domains. Otherwise returns the lowercased, `www.`-stripped host
    itself, e.g. "acme.com".
    """
    if not url:
        return "manual"
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    for domain, name in _KNOWN_BOARDS.items():
        if host == domain or host.endswith(f".{domain}"):
            return name
    return host or "manual"
