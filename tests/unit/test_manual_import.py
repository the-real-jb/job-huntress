import io

import pytest

from app.ingest.manual_import import import_from_file, import_from_stdin
from app.ingest.source_normalizer import normalize_source


def test_import_from_file_reads_text(tmp_path):
    path = tmp_path / "job.txt"
    path.write_text("Senior SDET\nRemote US\n$70/hr")
    raw = import_from_file(path)
    assert "Senior SDET" in raw.raw_text
    assert raw.source == "manual_file"


def test_import_from_file_raises_on_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        import_from_file(tmp_path / "nope.txt")


def test_import_from_file_raises_on_empty_file(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n  ")
    with pytest.raises(ValueError, match="empty"):
        import_from_file(path)


def test_import_from_stdin_reads_stream():
    raw = import_from_stdin(io.StringIO("AI QA Engineer\nCharlotte, NC"))
    assert raw.source == "manual_paste"
    assert "AI QA Engineer" in raw.raw_text


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://boards.greenhouse.io/acme/jobs/123", "greenhouse"),
        ("https://jobs.lever.co/acme/abc", "lever"),
        ("https://www.linkedin.com/jobs/view/123", "linkedin"),
        ("https://www.indeed.com/viewjob?jk=1", "indeed"),
        ("https://www.dice.com/job/detail/1", "dice"),
        ("https://acme.com/careers/1", "acme.com"),
        (None, "manual"),
    ],
)
def test_normalize_source(url, expected):
    assert normalize_source(url) == expected


# --- Additional cases below: encoding round-trip and hostile/unusual hosts. ---
# `normalize_source`'s brief implementation matched known job boards with a
# bare `host.endswith(domain)` check, which is a substring test, not a
# domain-boundary test. That lets a host that merely *ends in* the right
# characters -- a lookalike domain -- be mislabeled as a trusted board. The
# fixed version requires `host == domain` or `host.endswith("." + domain)`.


@pytest.mark.parametrize(
    "url,expected",
    [
        # Lookalike hosts: each ends with a known board's domain as a bare
        # substring, but is not that board and not a subdomain of it.
        ("https://notgreenhouse.io/jobs/1", "notgreenhouse.io"),
        ("https://evil-lever.co/apply/1", "evil-lever.co"),
        ("https://fake-indeed.com/viewjob?jk=1", "fake-indeed.com"),
        # A genuine subdomain of a known board still matches (dot-anchored).
        ("https://sub.boards.greenhouse.io/acme/1", "greenhouse"),
        # The bare apex domain of a known board (no subdomain) still matches.
        ("https://greenhouse.io/acme/1", "greenhouse"),
        # Host matching is case-insensitive.
        ("https://BOARDS.GREENHOUSE.IO/acme/1", "greenhouse"),
        # No scheme: urlparse puts everything in the path, hostname is None,
        # so this falls back to "manual" rather than misreading the path as
        # a host.
        ("acme.com/careers/1", "manual"),
        # file:// URLs have no host component; falls back to "manual".
        ("file:///etc/passwd", "manual"),
        # An IP address host is not a known board; falls through to the
        # literal host string, same as any other unrecognized host.
        ("http://192.168.1.10/careers/44", "192.168.1.10"),
    ],
)
def test_normalize_source_hostile_and_edge_case_hosts(url, expected):
    assert normalize_source(url) == expected


def test_import_from_file_preserves_smart_punctuation_and_nbsp(tmp_path):
    # Job descriptions pasted from the web routinely carry smart quotes, an
    # em dash, and non-breaking spaces. These must survive ingest byte-for-
    # byte since they flow on into parsing and the final packet.
    text = "We’re hiring a “Senior” SDET — remote only."
    path = tmp_path / "job.txt"
    path.write_text(text, encoding="utf-8")
    raw = import_from_file(path)
    assert raw.raw_text == text


def test_import_from_stdin_preserves_smart_punctuation_and_nbsp():
    text = "We’re hiring — remote only “ASAP”."
    raw = import_from_stdin(io.StringIO(text))
    assert raw.raw_text == text


def test_import_from_file_raises_on_directory(tmp_path):
    # Path.read_text() on a directory raises IsADirectoryError, which is
    # not a FileNotFoundError. Left unhandled it would surface as a raw
    # OSError; instead it must be reported as a clear ValueError like any
    # other malformed input.
    with pytest.raises(ValueError, match="directory"):
        import_from_file(tmp_path)


def test_import_from_file_raises_on_invalid_utf8(tmp_path):
    path = tmp_path / "bad_encoding.txt"
    # Valid Latin-1 bytes that are not valid UTF-8 (0xff is never a valid
    # UTF-8 lead or continuation byte).
    path.write_bytes(b"Senior SDET \xff\xfe Remote")
    with pytest.raises(ValueError, match="UTF-8"):
        import_from_file(path)
