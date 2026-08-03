"""Reads a job posting from a local file or from stdin into a `RawSource`.

Both entry points are deliberately narrow: no clipboard support, no URL
fetch (that's Task 19), no archive extraction, no PDF parsing. Missing or
malformed input is always reported with a specific exception rather than
swallowed or left to surface as a raw `OSError` from a lower layer.
"""

from pathlib import Path
from typing import TextIO

from app.domain.job import RawSource

# Explicit rather than relying on `Path.read_text()`'s platform-dependent
# default (locale-preferred encoding). Job descriptions pasted from the web
# routinely carry smart quotes, an em dash, or non-breaking spaces; reading
# with an explicit "utf-8" guarantees those survive intact regardless of
# the host machine's locale, instead of only working by coincidence on
# machines whose locale default happens to be UTF-8.
_ENCODING = "utf-8"


def import_from_file(path: Path) -> RawSource:
    """Read a job posting from a local text file.

    Raises `FileNotFoundError` if `path` does not exist. Raises `ValueError`
    if `path` is a directory -- `Path.read_text()` would otherwise raise
    `IsADirectoryError`, which is an `OSError` but *not* a
    `FileNotFoundError`, and would surface as an unhandled exception to
    callers that only expect these two documented error types. Also raises
    `ValueError` if the file's bytes are not valid UTF-8, or if the file is
    empty or contains only whitespace.
    """
    if not path.exists():
        raise FileNotFoundError(f"No such job file: {path}")
    if path.is_dir():
        raise ValueError(f"Expected a job file but found a directory: {path}")
    try:
        text = path.read_text(encoding=_ENCODING)
    except UnicodeDecodeError as exc:
        raise ValueError(f"Job file is not valid UTF-8: {path}") from exc
    if not text.strip():
        raise ValueError(f"Job file is empty: {path}")
    return RawSource(source="manual_file", raw_text=text)


def import_from_stdin(stream: TextIO) -> RawSource:
    """Read a job posting pasted on stdin.

    Raises `ValueError` if the stream yields no non-whitespace content.
    """
    text = stream.read()
    if not text.strip():
        raise ValueError("No job description received on stdin")
    return RawSource(source="manual_paste", raw_text=text)
