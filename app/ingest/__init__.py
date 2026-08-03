"""Ingest layer: brings job postings into the system from local files, stdin,
and URLs.

This package is the I/O boundary for job intake. Unlike `app/parsing` and
`app/scoring`, which must stay pure (see `tests/unit/test_layer_boundaries.py`),
modules here are expected to touch the filesystem, stdin, and -- as of
`job_url_parser.py` -- the network. That module is this project's only
outbound HTTP path, and it never crosses an authentication boundary or
bypasses a block: robots.txt is checked before every default fetch, and a
blocked fetch or a too-thin extraction raises a typed error asking the
human to paste the description instead of trying harder (rotated headers,
JS rendering, CAPTCHA handling, retries).
"""
