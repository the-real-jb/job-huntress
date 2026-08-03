"""PII redaction for logs and audit payloads.

`redact` is deliberately conservative about phone numbers: job postings are
full of ten-digit runs that are not phone numbers (requisition IDs, PO
numbers, version strings, numeric codes embedded in alphanumeric identifiers
such as "ABC-1234567890-XYZ"). A naive "any 3-3-4 digit grouping, all
separators optional" pattern treats every bare ten-digit run as a phone
number and redacts business data the user needs to read back later out of
an audit log.

The pattern below requires at least one separator character (space, dot, or
dash) between the first and second digit groups -- real formatted phone
numbers always have one there (`864-555-1234`, `(864) 555-1234`,
`+1 864 555 1234`), while a bare ID/version/PO number is a contiguous digit
run with no separator anywhere and so never matches. This keeps the three
formats required by spec working while rejecting the over-redaction cases
enumerated above (see `tests/unit/test_pii_redaction.py`).

The address pattern is a much cruder heuristic (`<number> <Capitalized
words> <street-suffix word>`) and can still false-positive on business/venue
names that happen to have the same shape (e.g. "24 Hour Fitness Dr"). That
is a known, currently-unresolved limitation: distinguishing a venue name
from a street address is not solvable with a regex alone, and no test case
requires it. It is not a phone-style bulk-digit hazard, so it is out of
scope for the more targeted fix here.
"""

import logging
import re

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PHONE = re.compile(r"(?:\+1[\s.-]?)?\(?\b\d{3}\)?[\s.-]\d{3}[\s.-]?\d{4}\b")
_ADDRESS = re.compile(
    r"\b\d{1,5}\s+[A-Z][a-zA-Z]*(?:\s+[A-Z][a-zA-Z]*)*\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr)\b",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    """Replace email, phone, and street-address patterns with placeholders.

    Idempotent: the placeholders (`[EMAIL]`, `[PHONE]`, `[ADDRESS]`) contain
    no digits and no `@`, so re-running `redact` on already-redacted text is
    a no-op.
    """
    redacted = _EMAIL.sub("[EMAIL]", text)
    redacted = _PHONE.sub("[PHONE]", redacted)
    return _ADDRESS.sub("[ADDRESS]", redacted)


class RedactingFormatter(logging.Formatter):
    """A `logging.Formatter` that redacts PII from the fully formatted line.

    Redaction happens on the final rendered string (after `%`-substitution),
    so PII embedded in `record.args` is caught too, not just in `record.msg`.
    """

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(level: str = "INFO") -> None:
    """Install a single redacting handler on the root logger.

    This replaces the root logger's handlers wholesale, which is correct
    for the CLI's own startup (call once) but means calling it more than
    once -- e.g. from multiple tests in the same process -- overwrites
    whatever handlers were there before (including test infrastructure like
    pytest's log-capture handler) and leaks into every test that runs
    afterward unless the caller saves and restores `logging.getLogger()`'s
    handlers/level around the call. Tests in this module do that.
    """
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
