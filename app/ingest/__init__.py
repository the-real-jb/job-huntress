"""Ingest layer: brings job postings into the system from local files, stdin,
and (later) URLs.

This package is the I/O boundary for job intake. Unlike `app/parsing` and
`app/scoring`, which must stay pure (see `tests/unit/test_layer_boundaries.py`),
modules here are expected to touch the filesystem and stdin. Nothing in this
package fetches from the network or crosses an authentication boundary --
Task 18 only reads local files and stdin; URL fetching is Task 19.
"""
