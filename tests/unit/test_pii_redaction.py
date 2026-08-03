import logging

from app.security.pii_redaction import RedactingFormatter, configure_logging, redact


def test_redacts_email():
    assert "jb@example.com" not in redact("Contact jb@example.com for details")
    assert "[EMAIL]" in redact("Contact jb@example.com for details")


def test_redacts_phone_numbers():
    for phone in ["864-555-1234", "(864) 555-1234", "+1 864 555 1234"]:
        assert "555" not in redact(f"Call {phone} today")


def test_leaves_ordinary_text_untouched():
    text = "Senior SDET with Playwright experience."
    assert redact(text) == text


def test_redacts_street_address():
    assert "[ADDRESS]" in redact("Office at 123 Main Street, Charlotte")


# --- Additional cases: over-redaction risk in the phone/address patterns ---
#
# The phone pattern is a heuristic 3-3-4 digit matcher. Job postings are full
# of ten-digit runs that are not phone numbers: requisition IDs, PO numbers,
# version strings, arbitrary numeric identifiers embedded in alphanumeric
# codes. None of these have a separator between all three digit groups the
# way a formatted phone number does, so the implementation requires at least
# one separator character between the first and second digit groups. That
# keeps the brief's three required phone formats matching while rejecting
# bare/contiguous ten-digit runs that are almost certainly not phone numbers.


def test_does_not_redact_requisition_and_po_numbers():
    cases = [
        "Req ID: 2024011500",
        "PO Number 1234567890",
        "req# 1122334455 for this role",
        "Model number ABC-1234567890-XYZ",
    ]
    for text in cases:
        assert redact(text) == text, f"over-redacted: {text!r} -> {redact(text)!r}"


def test_does_not_redact_compensation_figures():
    cases = [
        "Salary range $120,000 - $150,000 annually",
        "Compensation: 120000 to 150000 USD",
        "Salary 100000-150000 range",
        "Rate: 65.50 per hour for 1000 hours",
    ]
    for text in cases:
        assert redact(text) == text, f"over-redacted: {text!r} -> {redact(text)!r}"


def test_does_not_redact_dates_and_counts():
    cases = [
        "Job posting date: 01-15-2024",
        "Job posting date: 2024-01-15",
        "ISO date 2024-01-15T10:30:00Z timestamp",
        "Founded in 1998 with 500 employees",
        "Employee count grew from 500 to 1500 in 2024",
    ]
    for text in cases:
        assert redact(text) == text, f"over-redacted: {text!r} -> {redact(text)!r}"


def test_still_redacts_formatted_phone_embedded_in_text():
    # A genuinely formatted phone number (separator between every group)
    # must still be caught even when other digits surround it.
    text = "Contact us at 800-555-0100 ext 1234"
    redacted = redact(text)
    assert "800-555-0100" not in redacted
    assert "[PHONE]" in redacted
    # The unrelated extension number is not a phone number and must survive.
    assert "1234" in redacted


def test_redact_is_idempotent():
    cases = [
        "Contact jb@example.com or call 864-555-1234",
        "Office at 123 Main Street, Charlotte",
        "Senior SDET with Playwright experience.",
        "Reach recruiter at +1 864 555 1234 or 123 Main St.",
    ]
    for text in cases:
        once = redact(text)
        twice = redact(once)
        assert once == twice, f"not idempotent: {once!r} -> {twice!r}"


def test_redacting_formatter_masks_pii_in_log_message():
    # Exercise the formatter directly against a hand-built LogRecord so this
    # test never touches the global logging configuration -- configure_logging
    # mutates the root logger, and any test that does that must restore it or
    # it leaks into every test that runs afterward in the same session.
    formatter = RedactingFormatter("%(message)s")
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Recruiter contact: jb@example.com",
        args=(),
        exc_info=None,
    )
    formatted = formatter.format(record)
    assert "jb@example.com" not in formatted
    assert "[EMAIL]" in formatted


def test_configure_logging_installs_redacting_handler_and_restores_after():
    root = logging.getLogger()
    original_handlers = list(root.handlers)
    original_level = root.level
    try:
        configure_logging("DEBUG")
        assert len(root.handlers) == 1
        assert isinstance(root.handlers[0].formatter, RedactingFormatter)
        assert root.level == logging.DEBUG
    finally:
        # configure_logging replaces root.handlers wholesale; a test that
        # calls it and does not restore the previous state leaks a handler
        # (and a changed level) into every test that runs after it in the
        # same session.
        root.handlers = original_handlers
        root.setLevel(original_level)
