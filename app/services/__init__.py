"""Orchestration layer: the only place I/O and domain logic are allowed to mix.

Everything below `app/services` -- `app/parsing`, `app/scoring`,
`app/documents`, `app/ingest`, `app/tracker`, `app/llm`, `app/security` --
stays either pure or single-purpose I/O. This package is what wires them
together into the three operations a user (or, later, the CLI) actually
performs: import a posting, rescore an existing lead, and export an
application packet. See `app/services/import_job.py`,
`app/services/score_job.py`, and `app/services/build_packet.py`.
"""
