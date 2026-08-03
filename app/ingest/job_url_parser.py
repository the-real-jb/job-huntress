"""Fetches a job posting from a URL and falls back to asking the human to
paste the description when the fetch is blocked or the extracted text is
too thin to use.

This module is the project's only outbound HTTP path, and its defining
property is that it gives up politely rather than trying harder. When a
major job board serves a 403 or a JS-only shell to a plain fetch, or
robots.txt disallows the path -- including the path a redirect ultimately
lands on, which is re-checked separately from the originally requested
URL -- the correct response is not "retry with a different header" or
"render the page" -- it is to `raise` a typed error whose message tells
the user to paste the description instead. This module must never bypass
a CAPTCHA or anti-bot control, scrape behind an authenticated session,
retry with spoofed or rotated headers, render JavaScript, or ignore
`robots.txt`.

`fetcher` and `extractor` are injectable on `import_from_url`, and `opener`
is injectable on `is_fetch_allowed`, precisely so tests never need a real
network call or a real `robots.txt`.
"""

import urllib.error
import urllib.request
from collections.abc import Callable
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from app.domain.job import RawSource
from app.ingest.source_normalizer import normalize_source

MIN_EXTRACTED_CHARS = 300
USER_AGENT = "job-huntress/0.1 (personal job search assistant)"

# A job posting page has no business being multiple megabytes of HTML. A
# response past this size is far more likely to be a misconfigured
# redirect, an infinite-scroll SPA payload, or a trap than a page worth
# extracting from -- so it is refused outright rather than buffered
# entirely into memory on the hope that extraction will make sense of it.
MAX_RESPONSE_BYTES = 2_000_000

# Every failure path in this module routes the user back to this same
# remedy. The literal word "paste" matters: `ThinExtraction` and
# `FetchBlocked` messages are both matched on it by tests and are meant to
# be read by a human deciding what to do next, not just logged.
PASTE_HINT = (
    "Could not read this posting automatically. Copy and paste the job "
    "description instead (e.g. `ingest --stdin`)."
)


class FetchBlocked(Exception):
    """The URL could not be politely fetched at all.

    Raised when robots.txt disallows the path, the request fails outright
    (network error, timeout, non-200 status), or the response is
    suspiciously large. Never raised as a prelude to retrying with
    different headers, rotating the user agent, or otherwise evading
    whatever blocked the request -- the only correct next step is for the
    caller to ask the human to paste the description instead.
    """


class ThinExtraction(Exception):
    """The fetch succeeded, but not enough readable text came out of it.

    Raised when `extractor` raises, returns `None`, or returns fewer than
    `MIN_EXTRACTED_CHARS` non-whitespace characters -- typically a
    JS-rendered shell, a login wall, or a cookie-consent interstitial
    disguised as a full page. The bytes fetched were real; there is just
    not enough usable text in them to parse, so we ask the human to paste
    the description rather than guessing at a thin parse.
    """


def is_fetch_allowed(url: str, opener: Callable[[str], str] | None = None) -> bool:
    """Check robots.txt for `url` before this module ever touches its content.

    `opener` fetches robots.txt's *text* given its URL and is the only seam
    that talks to the network. This is a deliberate change from a
    `RobotFileParser().read()`-based approach: `read()` performs its own
    `urlopen()` internally with no way to substitute a fake, which would
    make this function untestable without a real HTTP request. Routing the
    fetch through an injectable `opener` and feeding the resulting text to
    `RobotFileParser.parse()` keeps the parsing logic identical while
    making the network call swappable.

    Failure handling does not treat every failure as "allowed" -- that was
    the brief's reference behavior (`except Exception: return True`), which
    conflates three very different situations:

    - No `robots.txt` on the server (a 404, or another 4xx below 401/403)
      conventionally means "no policy stated, everything is allowed". This
      mirrors `urllib.robotparser`'s own handling of the same status
      codes, so `True` here.
    - A 401/403 fetching `robots.txt` itself means the site is actively
      gating even that file. Treating "I couldn't read the policy" as "no
      policy" would be exactly backwards here, so this returns `False`.
    - Anything else -- a timeout, a 500, a DNS failure, a connection
      refusal -- means the policy is simply unknown. A transient server
      error is not evidence of permission, so this fails closed (`False`)
      rather than guessing "allowed" and fetching a page we were never
      able to confirm we're permitted to.
    """
    parts = urlparse(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    fetch_robots_txt = opener or _default_robots_opener

    try:
        content = fetch_robots_txt(robots_url)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return False
        return 400 <= exc.code < 500
    except Exception:
        return False

    parser = RobotFileParser()
    parser.parse(content.splitlines())
    return parser.can_fetch(USER_AGENT, url)


def _default_robots_opener(robots_url: str) -> str:
    request = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=10) as response:
        charset = response.headers.get_content_charset(failobj="utf-8")
        return str(response.read().decode(charset, errors="replace"))


def _open_and_validate(url: str) -> tuple[bytes, str, str]:
    """Fetch `url`'s raw bytes, honoring robots.txt on both ends of a
    redirect, and return `(body, charset, final_url)`.

    `urlopen` follows 301/302/303/307/308 redirects on its own via the
    default `HTTPRedirectHandler`, with no re-check of its own. Checking
    robots.txt only against the originally requested `url` would let a
    site 302 an allowed path to a disallowed one -- or to a different host
    entirely -- and have that content fetched anyway, which is exactly the
    "never ignore robots.txt" guarantee this module exists to keep. So
    robots.txt is checked twice: once before opening the connection at all
    (`url`), and once against `response.geturl()` (`final_url`) once the
    redirect, if any, has already happened. A disallowed final URL raises
    `FetchBlocked` -- this is never a cue to strip the redirect, follow it
    with a different client, or fall back to the original URL's content;
    the only correct response is the same as any other block.
    """
    if not is_fetch_allowed(url):
        raise FetchBlocked(f"robots.txt disallows fetching {url}. {PASTE_HINT}")

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        final_url = str(response.geturl())
        if final_url != url and not is_fetch_allowed(final_url):
            raise FetchBlocked(
                f"{url} redirected to {final_url}, which robots.txt disallows "
                f"fetching. {PASTE_HINT}"
            )

        body = response.read(MAX_RESPONSE_BYTES + 1)
        if len(body) > MAX_RESPONSE_BYTES:
            raise FetchBlocked(
                f"Response from {final_url} exceeded {MAX_RESPONSE_BYTES} bytes; "
                f"refusing to process it. {PASTE_HINT}"
            )
        # The brief's reference fetcher decoded every response as UTF-8
        # with errors="replace", which silently mangles any page served
        # with a declared non-UTF-8 charset (e.g. a legacy board serving
        # `windows-1252` or `iso-8859-1`) into replacement characters
        # instead of the real text. Respecting the response's declared
        # charset, and only falling back to UTF-8 when none is declared,
        # keeps that text intact.
        charset = response.headers.get_content_charset(failobj="utf-8")
        return body, charset, final_url


def _default_fetcher(url: str) -> str:
    body, charset, _final_url = _open_and_validate(url)
    return str(body.decode(charset, errors="replace"))


def _default_fetcher_with_final_url(url: str) -> tuple[str, str]:
    """Like `_default_fetcher`, but also returns the URL actually fetched.

    Used only by `import_from_url`'s default (no injected `fetcher`) path,
    so that `RawSource.source_url` and `normalize_source` reflect what was
    actually fetched after any redirect rather than what was requested.
    Kept separate from `_default_fetcher` so that function's public
    `Callable[[str], str]` shape -- the same shape any injected `fetcher`
    must have -- does not need to change.
    """
    body, charset, final_url = _open_and_validate(url)
    return str(body.decode(charset, errors="replace")), final_url


def _default_extractor(html: str) -> str | None:
    import trafilatura

    return trafilatura.extract(html)


def import_from_url(
    url: str,
    fetcher: Callable[[str], str] | None = None,
    extractor: Callable[[str], str | None] | None = None,
) -> RawSource:
    """Fetch `url`, extract its readable text, and wrap it as a `RawSource`.

    Raises `FetchBlocked` if the fetch itself fails for any reason
    (robots.txt disallows it -- including robots.txt disallowing the URL a
    redirect ultimately lands on -- a non-200 status, a network error, or
    an oversized response). Raises `ThinExtraction` if the fetch succeeds
    but `extractor` raises, returns `None`, or returns fewer than
    `MIN_EXTRACTED_CHARS` non-whitespace characters -- typically a
    JS-only shell or a login wall. Both exceptions carry a message
    pointing the user at pasting the description instead; neither is ever
    a cue to retry, rotate headers, or render JavaScript.

    When no `fetcher` is injected, the *final* URL (after following any
    redirect) is used for `RawSource.source_url` and `normalize_source`,
    since that is what was actually fetched. A caller-supplied `fetcher`
    has no way to report a final URL through its `Callable[[str], str]`
    shape, so in that case the requested `url` is used as-is.
    """
    extract = extractor or _default_extractor

    final_url = url
    try:
        if fetcher is None:
            html, final_url = _default_fetcher_with_final_url(url)
        else:
            html = fetcher(url)
    except FetchBlocked:
        raise
    except Exception as exc:
        raise FetchBlocked(f"Could not fetch {url}: {exc}. {PASTE_HINT}") from exc

    try:
        text = extract(html)
    except (FetchBlocked, ThinExtraction):
        raise
    except Exception as exc:
        raise ThinExtraction(
            f"Could not extract text from {final_url}: {exc}. {PASTE_HINT}"
        ) from exc

    if text is None:
        raise ThinExtraction(f"Extracted no text from {final_url}. {PASTE_HINT}")

    # The threshold is checked against stripped, non-whitespace length --
    # not raw `len(text)` -- so an extractor that returns hundreds of
    # characters of blank lines and whitespace (a real possibility for a
    # nearly-empty page with generous line breaks) is correctly treated as
    # thin instead of sneaking past the floor on whitespace alone.
    usable_length = len(text.strip())
    if usable_length < MIN_EXTRACTED_CHARS:
        raise ThinExtraction(
            f"Extracted only {usable_length} usable characters from {final_url} "
            f"(need at least {MIN_EXTRACTED_CHARS}). {PASTE_HINT}"
        )

    return RawSource(source=normalize_source(final_url), source_url=final_url, raw_text=text)
