"""Two separable responsibilities for `scan`: fetching raw alert messages
over IMAP (I/O), and parsing an alert message into `AlertPosting`s (pure).

`parse_alert_email` never touches the network, a file, or a database -- it
is a pure function over message bytes, exactly like `app.parsing.job_parser
.parse_job` is a pure function over posting text. That is what lets it be
tested with fixture `.eml` files under `tests/fixtures/emails/` instead of a
real mailbox. `ImapMailSource` is the only thing in this module that opens a
socket, and it is hidden behind the narrow `MailSource` protocol so
`app.services.scan_inbox` (and every test of it) can inject a fake instead.

Provider dispatch (LinkedIn / Indeed / Dice / Google Alerts / generic) is by
sender address first, then by a recognisable link pattern in the body when
the sender does not match -- e.g. a forwarded alert, or a noreply address
that has changed. Every provider extractor -- including the generic
fallback -- shares one heuristic: a posting is an anchor whose href looks
like that provider's job-link shape, its title is the anchor's own text, and
its company/location are the next one or two distinct pieces of text inside
the anchor's immediate containing element. This is a best-effort structural
guess, not a guarantee -- real provider markup varies and can drift over
time. A single, shared, well-tested heuristic that catches most real digests
is more maintainable and more honest than four bespoke parsers each tuned to
one fixture; see the module's own tests for exactly what shapes it does and
does not handle, and the feature's report for what was not verified against
a real inbox.

Tracking links are handled two different ways, deliberately:

- LinkedIn/Indeed/Dice links are left exactly as extracted. Their tracking
  wrapper lives on the board's own domain and issues a real HTTP redirect,
  which `app.ingest.job_url_parser.import_from_url` already follows (and
  re-checks robots.txt against, on the far side of the redirect) -- so
  resolving it here would just be reimplementing that.
- A Google Alerts link wraps the destination in its own query string
  (`google.com/url?q=<destination>`) rather than redirecting to it, so the
  destination is recovered by parsing that query string, not by fetching
  google.com at all.
"""

import contextlib
import email
import imaplib
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Protocol
from urllib.parse import parse_qs, urlparse

from lxml import html as lxml_html

from app.domain.job import AlertPosting
from app.ingest.source_normalizer import normalize_source
from app.parsing.alert_card_splitter import (
    IsNoise,
    is_location_or_work_mode,
    split_title_and_company,
    strip_trailing_noise,
)


class MailFetchError(Exception):
    """An IMAP connection, login, select, search, or fetch failure.

    Never carries the IMAP password -- messages here are either static
    strings or built from server responses, never from the credential
    itself, so this is safe to print directly to the CLI the same way
    every other typed exception in this project is.
    """


@dataclass(frozen=True)
class RawMailMessage:
    """One fetched message: its IMAP UID and its full raw RFC 822 bytes."""

    uid: int
    raw: bytes


class MailSource(Protocol):
    def fetch_since(
        self, folder: str, since_uid: int, since_date: date, limit: int | None
    ) -> list[RawMailMessage]:
        """Return messages in `folder` with UID strictly greater than
        `since_uid` and an internal date on or after `since_date`, ordered
        oldest-UID-first, capped at `limit` messages when given.

        Must never mark a message `\\Seen`, move it, or delete it -- the
        mailbox is read-only as far as this protocol is concerned.
        """
        ...


class ImapMailSource:
    """A read-only `MailSource` backed by `imaplib`.

    Two things keep this from ever mutating the mailbox: `select` is called
    with `readonly=True`, and messages are fetched with the `BODY.PEEK[]`
    data item rather than `RFC822` -- `BODY.PEEK[]` is IMAP's documented way
    to read a message's full content without the implicit `\\Seen` flag
    that a plain `RFC822`/`BODY[]` fetch sets as a side effect.
    """

    def __init__(
        self, host: str, port: int, user: str, password: str, *, use_ssl: bool = True
    ) -> None:
        self._host = host
        self._port = port
        self._user = user
        self._password = password
        self._use_ssl = use_ssl

    def fetch_since(
        self, folder: str, since_uid: int, since_date: date, limit: int | None
    ) -> list[RawMailMessage]:
        connection_cls = imaplib.IMAP4_SSL if self._use_ssl else imaplib.IMAP4
        try:
            connection = connection_cls(self._host, self._port)
        except OSError as exc:
            raise MailFetchError(
                f"Could not connect to {self._host}:{self._port}: {exc}"
            ) from exc

        try:
            try:
                connection.login(self._user, self._password)
            except imaplib.IMAP4.error as exc:
                # Deliberately not interpolating `exc` here: some IMAP
                # servers echo the failing command back in their error
                # response, and the login command is the one place that
                # text could contain the password.
                raise MailFetchError(
                    "IMAP login failed -- check IMAP_USER and IMAP_PASSWORD"
                ) from exc

            status, _ = connection.select(folder, readonly=True)
            if status != "OK":
                raise MailFetchError(f"Could not open IMAP folder {folder!r}")

            criteria = f"(UID {since_uid + 1}:* SINCE {since_date.strftime('%d-%b-%Y')})"
            # `None` as the charset argument is the documented calling
            # convention for `IMAP4.uid("search", None, criteria)` --
            # typeshed's stub only types `*args: str`, which does not
            # capture that.
            status, data = connection.uid("search", None, criteria)  # type: ignore[arg-type]
            if status != "OK":
                raise MailFetchError("IMAP search failed")

            found = [int(token) for token in data[0].split()] if data and data[0] else []
            # IMAP's "N:*" range treats "*" as "the highest UID currently in
            # the mailbox," not "infinity" -- when since_uid is itself that
            # highest UID, the range still matches it. Filtering to
            # strictly-greater keeps an already-processed top message from
            # being re-fetched.
            uids = sorted(uid for uid in found if uid > since_uid)
            if limit is not None:
                uids = uids[:limit]

            messages: list[RawMailMessage] = []
            for uid in uids:
                status, msg_data = connection.uid("fetch", str(uid), "(BODY.PEEK[])")
                if status != "OK" or not msg_data or msg_data[0] is None:
                    continue
                part = msg_data[0]
                if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                    messages.append(RawMailMessage(uid=uid, raw=part[1]))
            return messages
        except MailFetchError:
            raise
        except (imaplib.IMAP4.error, OSError) as exc:
            raise MailFetchError(f"IMAP request failed: {exc}") from exc
        finally:
            with contextlib.suppress(Exception):
                connection.logout()


# --- Alert parsing (pure) -----------------------------------------------

_HREF_PATTERNS: dict[str, tuple[str, ...]] = {
    "linkedin": ("linkedin.com/comm/jobs/view", "linkedin.com/jobs/view"),
    "indeed": ("indeed.com/rc/clk", "indeed.com/viewjob", "indeed.com/pagead/clk"),
    "dice": ("dice.com/job-detail", "dice.com/jobs/detail"),
}
_GENERIC_HREF_HINTS = ("/job/", "/jobs/", "/careers/", "/career/", "/position/", "/opening/")

# A small, bounded vocabulary of boilerplate link text that is never a job
# title -- mirrors `app.parsing.job_parser._CTA_LINES`'s same reasoning:
# matched as a whole, case-insensitive string, not a substring, so a real
# title that merely contains one of these words is never discarded.
_NON_JOB_TEXT = frozenset(
    {
        "unsubscribe",
        "view in browser",
        "manage alerts",
        "manage your job alerts",
        "update preferences",
        "update your preferences",
        "privacy policy",
        "terms of service",
        "help center",
        "see all jobs",
        "view all jobs",
        "view more jobs",
        "apply now",
        "view job",
        "read more",
        "unfollow this search",
    }
)

_URL_RE = re.compile(r"https?://\S+")


def _noise_check(url: str) -> IsNoise:
    """Build an `is_noise` callback for `split_title_and_company`/`strip_
    trailing_noise`, scoped to one posting's own `url`.

    A segment is noise when it is a location or work-mode token (`app.
    parsing.alert_card_splitter.is_location_or_work_mode`), or when it is,
    case-insensitively, the same board label `normalize_source` would
    derive from this exact posting's `url` -- e.g. "Greenhouse" trailing a
    Google Alert's title is noise because `normalize_source(url)` for that
    same posting already resolves to "greenhouse", not because
    "Greenhouse" happens to be a company name. This is the one piece of
    the split that genuinely needs `app.ingest.source_normalizer.
    normalize_source` and therefore cannot live in the pure `app.parsing`
    package alongside the rest of the splitting logic.
    """
    board = normalize_source(url)

    def _is_noise(segment: str) -> bool:
        if is_location_or_work_mode(segment):
            return True
        return segment.strip().lower() == board

    return _is_noise


def _clean_title(raw: str) -> str | None:
    title = " ".join(raw.split())
    if len(title) < 3:
        return None
    if title.lower() in _NON_JOB_TEXT:
        return None
    return title


def _matches_any(patterns: tuple[str, ...]) -> Callable[[str], bool]:
    def _match(href: str) -> bool:
        lowered = href.lower()
        return any(pattern in lowered for pattern in patterns)

    return _match


def _unwrap_google_redirect(href: str) -> str:
    """Recover the real destination from a `google.com/url?q=...` wrapper.

    Pure query-string parsing, not a fetch -- see the module docstring for
    why Google Alerts links are handled this way instead of relying on
    `import_from_url`'s redirect-following like the other providers do.
    """
    query = parse_qs(urlparse(href).query)
    target = query.get("q") or query.get("url")
    return target[0] if target else href


# How far `_context_lines` climbs looking for company/location text beyond
# the anchor's own title before giving up. Bounded for two reasons: a
# table-per-job layout can nest the title's own anchor a couple of levels
# below the row that also holds the company/location cells (so climbing
# only as far as the anchor's immediate parent is too shallow), but
# climbing without any limit at all would eventually walk past one job
# card's boundary into a shared ancestor of *several* cards and attach a
# neighboring job's text to this one.
_MAX_CARD_CLIMB = 3


def _lines_excluding_title(container: Any, title: str) -> list[str]:
    lines: list[str] = []
    seen_title = False
    for chunk in container.itertext():
        text = " ".join(chunk.split())
        if not text:
            continue
        if not seen_title and text == title:
            seen_title = True
            continue
        if text not in lines and text.lower() not in _NON_JOB_TEXT:
            lines.append(text)
    return lines


def _context_lines(anchor: Any, title: str) -> list[str]:
    """Return the distinct, non-title text pieces found by climbing from
    `anchor` up through its ancestors, stopping at the first ancestor that
    has any -- see `_MAX_CARD_CLIMB`'s docstring for why this is bounded
    and why climbing stops at the first hit rather than continuing to the
    top.
    """
    ancestor = anchor.getparent()
    for _ in range(_MAX_CARD_CLIMB):
        if ancestor is None:
            break
        lines = _lines_excluding_title(ancestor, title)
        if lines:
            return lines
        ancestor = ancestor.getparent()
    return []


def _extract_card_from_anchor(anchor: Any, url: str, source: str) -> AlertPosting | None:
    """Title = the anchor's own text, run through `split_title_and_company`
    in case that text itself is a whole "Title - Company - Source" card
    squashed into one string (see the module docstring). Company/location
    otherwise come from the first one or two distinct text pieces
    `_context_lines` finds nearby -- see that function's own docstring for
    why this single heuristic is used for every provider that has
    structured company/location fields at all -- with the company piece
    itself run through `strip_trailing_noise` in case *that* text is a
    "Company — City, ST" pair squashed into one node.

    The context-derived company always wins when both are present: it
    comes from a dedicated structural position in the markup, which is
    more reliable than text recovered from inside the title. The
    title-derived split is only used as a fallback when no context line
    was found at all.
    """
    raw_title = _clean_title("".join(anchor.itertext()))
    if raw_title is None:
        return None

    lines = _context_lines(anchor, raw_title)
    company = lines[0] if len(lines) >= 1 else None
    location = lines[1] if len(lines) >= 2 else None

    is_noise = _noise_check(url)
    title, split_company = split_title_and_company(raw_title, is_noise=is_noise)
    if company is not None:
        company = strip_trailing_noise(company, is_noise=is_noise)
    elif split_company is not None:
        company = split_company

    return AlertPosting(title=title, company=company, location=location, url=url, source=source)


def _extract_title_only_from_anchor(anchor: Any, url: str, source: str) -> AlertPosting | None:
    """Title and URL, plus a company only when the anchor's own text
    confidently states one -- never a location.

    Used for Google Alerts (see `_parse_google_alerts`), which surfaces a
    title and a free-text snippet, not a structured company/location the
    way a job board's own alert digest does. Guessing a company or
    location out of *nearby snippet* text would risk presenting an
    invented value as if the alert had actually stated it, which
    `AlertPosting`'s own docstring rules out -- but the anchor's *own*
    text is not a guess: when it confidently matches one of `split_title_
    and_company`'s recognized shapes (e.g. "AI Governance Consultant -
    Meridian Financial - Greenhouse"), the company is genuinely present in
    what the alert stated, not inferred from context. Location is never
    extracted this way, since none of the four recognized shapes carry a
    location alongside a Google Alert's title in practice.
    """
    raw_title = _clean_title("".join(anchor.itertext()))
    if raw_title is None:
        return None
    title, company = split_title_and_company(raw_title, is_noise=_noise_check(url))
    return AlertPosting(title=title, company=company, location=None, url=url, source=source)


def _extract_from_html(
    html: str,
    matches_href: Callable[[str], bool],
    source: str,
    unwrap: Callable[[str], str] = lambda href: href,
    *,
    title_only: bool = False,
) -> list[AlertPosting]:
    try:
        tree = lxml_html.fromstring(html)
    except Exception:
        return []

    postings: list[AlertPosting] = []
    seen_urls: set[str] = set()
    for anchor in tree.iter("a"):
        href = anchor.get("href")
        if not href or not matches_href(href):
            continue
        url = unwrap(href)
        if url in seen_urls:
            continue
        posting = (
            _extract_title_only_from_anchor(anchor, url, source)
            if title_only
            else _extract_card_from_anchor(anchor, url, source)
        )
        if posting is None:
            continue
        seen_urls.add(url)
        postings.append(posting)
    return postings


def _extract_from_plain_text(
    text: str,
    matches_href: Callable[[str], bool],
    source: str,
    unwrap: Callable[[str], str] = lambda href: href,
    *,
    title_only: bool = False,
) -> list[AlertPosting]:
    """The `text/plain` counterpart to `_extract_from_html`, used only when
    a message carries no `text/html` part.

    There is no markup to anchor a "card" to, so the up-to-three non-blank
    lines immediately preceding a matching URL are treated as
    title/company/location, in that order -- the same rough shape a human
    skimming a plain-text digest would read. The title line is run through
    `split_title_and_company` exactly as the HTML path's anchor text is,
    since a plain-text digest is just as likely to pack the whole card
    into one line. `title_only` skips the company/location lines
    entirely, for the same reason `_extract_title_only_from_anchor` exists
    on the HTML side -- though a company confidently found inside the
    title line itself is still kept, for the same reason that function
    now keeps one too.
    """
    lines = text.splitlines()
    postings: list[AlertPosting] = []
    seen_urls: set[str] = set()

    for index, line in enumerate(lines):
        match = _URL_RE.search(line)
        if not match:
            continue
        href = match.group(0).rstrip(").,>]}")
        if not matches_href(href):
            continue
        url = unwrap(href)
        if url in seen_urls:
            continue

        context: list[str] = []
        before = line[: match.start()].strip()
        cursor = index - 1
        while cursor >= 0 and len(context) < 3:
            candidate = lines[cursor].strip()
            if candidate:
                context.insert(0, candidate)
            elif context:
                break
            cursor -= 1
        if before:
            context.append(before)
        if not context:
            continue

        raw_title = _clean_title(context[0])
        if raw_title is None:
            continue
        is_noise = _noise_check(url)
        title, split_company = split_title_and_company(raw_title, is_noise=is_noise)

        if title_only:
            company = split_company
            location = None
        else:
            company = context[1] if len(context) > 1 else None
            location = context[2] if len(context) > 2 else None
            if company is not None:
                company = strip_trailing_noise(company, is_noise=is_noise)
            elif split_company is not None:
                company = split_company

        seen_urls.add(url)
        postings.append(
            AlertPosting(title=title, company=company, location=location, url=url, source=source)
        )
    return postings


def _extract(
    html: str | None,
    text: str | None,
    source: str,
    matches_href: Callable[[str], bool],
    unwrap: Callable[[str], str] = lambda href: href,
    *,
    title_only: bool = False,
) -> list[AlertPosting]:
    """Prefer `text/html`; fall back to `text/plain` only when there is no
    HTML part at all.
    """
    if html:
        return _extract_from_html(html, matches_href, source, unwrap, title_only=title_only)
    if text:
        return _extract_from_plain_text(text, matches_href, source, unwrap, title_only=title_only)
    return []


def _parse_linkedin(html: str | None, text: str | None) -> list[AlertPosting]:
    return _extract(html, text, "linkedin", _matches_any(_HREF_PATTERNS["linkedin"]))


def _parse_indeed(html: str | None, text: str | None) -> list[AlertPosting]:
    return _extract(html, text, "indeed", _matches_any(_HREF_PATTERNS["indeed"]))


def _parse_dice(html: str | None, text: str | None) -> list[AlertPosting]:
    return _extract(html, text, "dice", _matches_any(_HREF_PATTERNS["dice"]))


def _is_google_redirect(href: str) -> bool:
    lowered = href.lower()
    return "google.com/url" in lowered and "q=" in lowered


def _parse_google_alerts(html: str | None, text: str | None) -> list[AlertPosting]:
    return _extract(
        html,
        text,
        "google_alerts",
        _is_google_redirect,
        _unwrap_google_redirect,
        title_only=True,
    )


def _is_generic_job_link(href: str) -> bool:
    lowered = href.lower()
    return any(hint in lowered for hint in _GENERIC_HREF_HINTS)


def _parse_generic(html: str | None, text: str | None) -> list[AlertPosting]:
    return _extract(html, text, "generic", _is_generic_job_link)


def _detect_provider(sender: str, html: str | None, text: str | None) -> str:
    if "linkedin.com" in sender:
        return "linkedin"
    if "indeed.com" in sender:
        return "indeed"
    if "dice.com" in sender:
        return "dice"
    if "google.com" in sender and "alert" in sender:
        return "google_alerts"

    body = html or text or ""
    body_lower = body.lower()
    if "linkedin.com/comm/jobs/view" in body_lower or "linkedin.com/jobs/view" in body_lower:
        return "linkedin"
    if "indeed.com/rc/clk" in body_lower or "indeed.com/viewjob" in body_lower:
        return "indeed"
    if "dice.com/job-detail" in body_lower or "dice.com/jobs/detail" in body_lower:
        return "dice"
    if "google.com/url?q=" in body_lower and "google alert" in body_lower:
        return "google_alerts"
    return "generic"


def _get_bodies(msg: EmailMessage) -> tuple[str | None, str | None]:
    """Return `(html, plain)` for a `policy.default`-parsed message.

    `EmailMessage.get_body` already walks a multipart tree, decodes
    quoted-printable/base64 transfer encodings, and applies the part's
    declared charset -- there is no reason to hand-roll any of that.
    """
    html_part = msg.get_body(preferencelist=("html",))
    text_part = msg.get_body(preferencelist=("plain",))
    html = str(html_part.get_content()) if html_part is not None else None
    text = str(text_part.get_content()) if text_part is not None else None
    return html, text


def parse_alert_email(raw: bytes) -> list[AlertPosting]:
    """Extract every job posting out of one raw RFC 822 message.

    Pure: no I/O, no network, no filesystem, no database -- `raw` in,
    `AlertPosting`s out. An email that is not a job alert (wrong sender,
    no recognisable job-link shape anywhere in the body) yields an empty
    list, never a guessed or garbage posting.
    """
    msg = email.message_from_bytes(raw, policy=policy.default)
    if not isinstance(msg, EmailMessage):  # pragma: no cover -- policy.default guarantees this
        return []

    sender = parseaddr(str(msg.get("From", "")))[1].lower()
    html, text = _get_bodies(msg)
    provider = _detect_provider(sender, html, text)

    if provider == "linkedin":
        return _parse_linkedin(html, text)
    if provider == "indeed":
        return _parse_indeed(html, text)
    if provider == "dice":
        return _parse_dice(html, text)
    if provider == "google_alerts":
        return _parse_google_alerts(html, text)
    return _parse_generic(html, text)
