"""Shared Jinja environment for the document-generation templates.

`recruiter_message_generator.py` and `cover_letter_generator.py` (and, from
Task 17, `application_packet.py`) all render Markdown drafts out of
`templates/*.md` and must share one `Environment` rather than each module
constructing (and silently drifting from) its own. `TEMPLATE_ENV` is that
single, public, shared instance -- every document generator should import
it from here rather than reaching into another generator module's private
attribute.

`autoescape=select_autoescape(default=False)` is confirmed correct here,
not just copied from the brief: these templates render plain Markdown for
a human to read and send by hand, never HTML for a browser. HTML-escaping
a recruiter's name or a job title (e.g. turning "Bob's Company" into
"Bob&#39;s Company") would corrupt the plain-text output for no security
benefit, since nothing produced by these generators is ever rendered as
HTML or served to a client.
"""

from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"

TEMPLATE_ENV = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=select_autoescape(default=False),
    trim_blocks=True,
    lstrip_blocks=True,
)
