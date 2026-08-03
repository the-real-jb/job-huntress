import urllib.error

import pytest

from app.ingest import job_url_parser
from app.ingest.job_url_parser import (
    MIN_EXTRACTED_CHARS,
    FetchBlocked,
    ThinExtraction,
    _default_fetcher,
    _default_fetcher_with_final_url,
    import_from_url,
    is_fetch_allowed,
)

LONG_TEXT = "Senior SDET contract role. " * 40


def test_returns_raw_source_on_successful_extraction():
    raw = import_from_url(
        "https://boards.greenhouse.io/acme/jobs/1",
        fetcher=lambda url: "<html>ignored</html>",
        extractor=lambda html: LONG_TEXT,
    )
    assert raw.source == "greenhouse"
    assert raw.source_url == "https://boards.greenhouse.io/acme/jobs/1"
    assert "Senior SDET" in raw.raw_text


def test_raises_thin_extraction_when_text_too_short():
    with pytest.raises(ThinExtraction):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: "Apply now",
        )


def test_raises_thin_extraction_when_extractor_returns_none():
    with pytest.raises(ThinExtraction):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: None,
        )


def test_raises_fetch_blocked_when_fetcher_fails():
    def blocked(url: str) -> str:
        raise OSError("403 Forbidden")

    with pytest.raises(FetchBlocked):
        import_from_url(
            "https://www.linkedin.com/jobs/view/1", fetcher=blocked, extractor=lambda h: LONG_TEXT
        )


def test_error_messages_tell_the_user_to_paste():
    with pytest.raises(ThinExtraction, match="paste"):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: "short",
        )


def test_min_chars_threshold_is_meaningful():
    assert MIN_EXTRACTED_CHARS >= 200


def test_fetch_blocked_message_also_tells_the_user_to_paste():
    # Both failure exceptions lead the user to the same remedy, so both
    # messages should say so -- not just ThinExtraction, which is the only
    # one the brief's own test covers.
    def blocked(url: str) -> str:
        raise OSError("connection reset")

    with pytest.raises(FetchBlocked, match="paste"):
        import_from_url(
            "https://example.com/job/1", fetcher=blocked, extractor=lambda h: LONG_TEXT
        )


def test_whitespace_only_extraction_is_still_thin():
    # An extractor can return a string that clears the raw length
    # threshold on whitespace alone (e.g. hundreds of blank lines from a
    # near-empty page). The threshold must be checked against stripped
    # content, not raw length, or this sails through as "extracted".
    whitespace_padding = " \n" * 200  # 400 raw characters, zero usable ones
    with pytest.raises(ThinExtraction):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: whitespace_padding,
        )


def test_thin_extraction_message_reports_actual_usable_length():
    with pytest.raises(ThinExtraction, match=r"Extracted only 5 usable characters"):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: "short",
        )


# --- robots.txt handling (`is_fetch_allowed`) ---
#
# The brief's reference implementation called `RobotFileParser.read()`,
# which performs its own `urlopen()` and cannot be faked -- any test of it
# would have to hit the network. Routing the fetch through an injectable
# `opener` (fetches robots.txt's *text* given its URL) keeps every case
# here hermetic: no test constructs a socket or reads a real robots.txt.
#
# The brief's reference also swallowed every failure into `return True`
# ("allowed"). That conflates a 404 (no policy -> allowed), a 401/403 on
# robots.txt itself (actively gated -> not allowed), and a transient
# failure like a timeout or 500 (unknown -> fail closed, not allowed). The
# cases below pin all three outcomes separately.


def test_is_fetch_allowed_true_when_robots_permits_the_path():
    robots_txt = "User-agent: *\nAllow: /\n"
    assert is_fetch_allowed("https://example.com/jobs/1", opener=lambda u: robots_txt) is True


def test_is_fetch_allowed_false_when_robots_disallows_the_path():
    robots_txt = "User-agent: *\nDisallow: /jobs/\n"
    assert is_fetch_allowed("https://example.com/jobs/1", opener=lambda u: robots_txt) is False


def test_is_fetch_allowed_true_when_robots_txt_missing_404():
    def opener(robots_url: str) -> str:
        raise urllib.error.HTTPError(robots_url, 404, "Not Found", None, None)

    assert is_fetch_allowed("https://example.com/jobs/1", opener=opener) is True


def test_is_fetch_allowed_false_when_robots_txt_forbidden_403():
    def opener(robots_url: str) -> str:
        raise urllib.error.HTTPError(robots_url, 403, "Forbidden", None, None)

    assert is_fetch_allowed("https://example.com/jobs/1", opener=opener) is False


def test_is_fetch_allowed_false_when_robots_txt_unauthorized_401():
    def opener(robots_url: str) -> str:
        raise urllib.error.HTTPError(robots_url, 401, "Unauthorized", None, None)

    assert is_fetch_allowed("https://example.com/jobs/1", opener=opener) is False


def test_is_fetch_allowed_false_on_server_error_fetching_robots_txt():
    # A 500 fetching robots.txt is not evidence of "no policy" the way a
    # 404 is -- it means the policy is simply unknown, so this fails
    # closed rather than optimistically allowing the fetch.
    def opener(robots_url: str) -> str:
        raise urllib.error.HTTPError(robots_url, 500, "Internal Server Error", None, None)

    assert is_fetch_allowed("https://example.com/jobs/1", opener=opener) is False


def test_is_fetch_allowed_false_on_network_error_fetching_robots_txt():
    # A timeout or connection failure is also "unknown", not "allowed".
    def opener(robots_url: str) -> str:
        raise TimeoutError("robots.txt fetch timed out")

    assert is_fetch_allowed("https://example.com/jobs/1", opener=opener) is False


def test_default_fetcher_raises_fetch_blocked_when_robots_disallows():
    # `_default_fetcher` consults `is_fetch_allowed` before ever touching
    # the URL's content. Faking `is_fetch_allowed` at the module level
    # (rather than injecting an opener two layers down) keeps this
    # hermetic while pinning that the check happens up front, before any
    # attempt to open the URL itself.
    original = job_url_parser.is_fetch_allowed
    job_url_parser.is_fetch_allowed = lambda url: False  # type: ignore[assignment]
    try:
        with pytest.raises(FetchBlocked, match="paste"):
            _default_fetcher("https://example.com/jobs/1")
    finally:
        job_url_parser.is_fetch_allowed = original  # type: ignore[assignment]


# --- `_default_fetcher` encoding and size behavior ---
#
# `_default_fetcher` is not part of this module's public interface, but it
# is the one place real bytes off the wire get decoded, and the brief's
# reference version had two real bugs: it always decoded as UTF-8
# regardless of the response's declared charset (mangling any
# non-UTF-8-declared page), and it had no upper bound on response size. Both
# are pinned here by faking `urllib.request.urlopen` itself so no test
# opens a real socket.


class _FakeHeaders:
    def __init__(self, charset: str | None) -> None:
        self._charset = charset

    def get_content_charset(self, failobj: str = "utf-8") -> str:
        return self._charset or failobj


class _FakeHTTPResponse:
    def __init__(self, body: bytes, charset: str | None, final_url: str | None = None) -> None:
        self._body = body
        self.headers = _FakeHeaders(charset)
        # Defaults to a sentinel rather than echoing back whatever URL was
        # requested, since a fake response has no way to know that URL on
        # its own -- tests that care about "no redirect happened" pass
        # `final_url=` explicitly equal to the requested URL instead of
        # relying on an assumption baked into this default.
        self._final_url = final_url or "https://example.com/jobs/1"

    def read(self, amt: int | None = None) -> bytes:
        if amt is None:
            return self._body
        return self._body[:amt]

    def geturl(self) -> str:
        return self._final_url

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *exc_info: object) -> None:
        return None


def test_default_fetcher_decodes_using_declared_charset(monkeypatch):
    # "café" encoded as Windows-1252/Latin-1 -- decoding it as UTF-8 (the
    # brief's reference behavior, unconditionally) would corrupt the
    # accented character into U+FFFD replacement characters instead of
    # preserving it.
    body = "Senior role at a caf\xe9 chain. ".encode("latin-1") * 20
    fake_response = _FakeHTTPResponse(body, charset="latin-1")
    monkeypatch.setattr(job_url_parser, "is_fetch_allowed", lambda url: True)
    monkeypatch.setattr(
        job_url_parser.urllib.request, "urlopen", lambda request, timeout=None: fake_response
    )

    html = _default_fetcher("https://example.com/jobs/1")

    assert "café" in html
    assert "�" not in html


def test_default_fetcher_refuses_oversized_response(monkeypatch):
    oversized_body = b"x" * (job_url_parser.MAX_RESPONSE_BYTES + 1)
    fake_response = _FakeHTTPResponse(oversized_body, charset="utf-8")
    monkeypatch.setattr(job_url_parser, "is_fetch_allowed", lambda url: True)
    monkeypatch.setattr(
        job_url_parser.urllib.request, "urlopen", lambda request, timeout=None: fake_response
    )

    with pytest.raises(FetchBlocked, match="paste"):
        _default_fetcher("https://example.com/jobs/1")


# --- extractor exceptions become ThinExtraction, not a raw traceback ---
#
# `extract(html)` had no guard: if `trafilatura.extract()` (or an injected
# extractor) raised on malformed markup instead of returning `None`, the
# exception would propagate straight past `import_from_url` and past the
# CLI's `(FetchBlocked, ThinExtraction, FileNotFoundError, ValueError)`
# handler, surfacing as an unhandled traceback instead of a "paste the
# description instead" message. Every failure path in this module is
# supposed to be typed and paste-directed; this closes the one that wasn't.


def test_extractor_exception_becomes_thin_extraction_with_paste_hint():
    def broken_extractor(html: str) -> str | None:
        raise ValueError("malformed markup")

    with pytest.raises(ThinExtraction, match="paste"):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=broken_extractor,
        )


# --- robots.txt is re-checked against the URL actually fetched, not just
# the URL requested ---
#
# `urlopen` follows redirects (301/302/303/307/308) on its own via the
# default `HTTPRedirectHandler`, with no robots.txt re-check of its own. A
# site could 302 an allowed URL to a disallowed path -- or to a different
# host entirely -- and, absent a second check, have that content fetched
# anyway: a real gap in the "never ignore robots.txt" guarantee. These
# cases pin that the final URL (`response.geturl()`) is re-checked, that a
# disallowed final URL raises `FetchBlocked` rather than being silently
# fetched, and that a successful redirect to an *allowed* URL is recorded
# as the actual `source_url` -- reflecting what was fetched, not what was
# requested. Both exercise `import_from_url`'s real default path (no
# `fetcher` injected) against a faked `urlopen`, so nothing here opens a
# real socket.


def test_default_fetcher_with_final_url_reports_the_redirected_url(monkeypatch):
    requested_url = "https://example.com/jobs/1"
    final_url = "https://example.com/jobs/1/canonical"
    fake_response = _FakeHTTPResponse(
        LONG_TEXT.encode("utf-8"), charset="utf-8", final_url=final_url
    )
    monkeypatch.setattr(job_url_parser, "is_fetch_allowed", lambda url: True)
    monkeypatch.setattr(
        job_url_parser.urllib.request, "urlopen", lambda request, timeout=None: fake_response
    )

    html, reported_final_url = _default_fetcher_with_final_url(requested_url)

    assert reported_final_url == final_url
    assert "Senior SDET" in html


def test_import_from_url_records_final_url_after_allowed_redirect(monkeypatch):
    requested_url = "https://example.com/jobs/1"
    final_url = "https://example.com/jobs/1/canonical"
    fake_response = _FakeHTTPResponse(
        LONG_TEXT.encode("utf-8"), charset="utf-8", final_url=final_url
    )
    monkeypatch.setattr(job_url_parser, "is_fetch_allowed", lambda url: True)
    monkeypatch.setattr(
        job_url_parser.urllib.request, "urlopen", lambda request, timeout=None: fake_response
    )

    raw = import_from_url(requested_url, extractor=lambda html: LONG_TEXT)

    assert raw.source_url == final_url


def test_import_from_url_raises_fetch_blocked_when_redirect_target_disallowed(monkeypatch):
    requested_url = "https://example.com/jobs/1"
    disallowed_final_url = "https://tracker.example.com/blocked/1"
    fake_response = _FakeHTTPResponse(
        LONG_TEXT.encode("utf-8"), charset="utf-8", final_url=disallowed_final_url
    )

    def fake_is_fetch_allowed(url: str) -> bool:
        # The originally requested URL is allowed; only the redirect
        # target is not -- pinning that the second check is what catches
        # this, not the first.
        return url == requested_url

    monkeypatch.setattr(job_url_parser, "is_fetch_allowed", fake_is_fetch_allowed)
    monkeypatch.setattr(
        job_url_parser.urllib.request, "urlopen", lambda request, timeout=None: fake_response
    )

    with pytest.raises(FetchBlocked, match="paste"):
        import_from_url(requested_url, extractor=lambda html: LONG_TEXT)
