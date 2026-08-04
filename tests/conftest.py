import logging
from collections.abc import Callable, Iterator

import pytest

from app.config.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path}/test.db",
        data_dir=tmp_path,
    )


@pytest.fixture
def warning_records() -> Iterator[Callable[[str], list[logging.LogRecord]]]:
    """Capture log records directly from a named logger, bypassing the root
    logger and `caplog` entirely.

    `app.security.pii_redaction.configure_logging` replaces `root.handlers`
    wholesale by design (see its own docstring) -- any test that drives the
    CLI's `main()` calls it without restoring the previous handlers
    afterward, which permanently detaches pytest's own `caplog` handler
    from the root logger for the rest of the test session. A test that
    happens to run after one of those cannot rely on `caplog` to see
    anything at all, regardless of test order. Attaching a handler directly
    to the logger under test by name sidesteps that footgun completely.
    """
    cleanup: list[tuple[logging.Logger, logging.Handler, int]] = []

    def _capture(logger_name: str) -> list[logging.LogRecord]:
        captured: list[logging.LogRecord] = []

        class _Handler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured.append(record)

        target = logging.getLogger(logger_name)
        handler = _Handler()
        cleanup.append((target, handler, target.level))
        target.addHandler(handler)
        target.setLevel(logging.WARNING)
        return captured

    yield _capture

    for target, handler, original_level in cleanup:
        target.removeHandler(handler)
        target.setLevel(original_level)
