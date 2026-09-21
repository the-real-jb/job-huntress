# AI Consulting Opportunity Copilot

A human-in-the-loop automation system that helps identify, score, tailor, track, and prepare applications for AI consulting, contract, freelance, and staffing opportunities. 

## 🚫 What the tool does NOT do

**This system is designed around strict safe-automation boundaries.** It must NOT:
- Auto-submit applications to Indeed, LinkedIn, Dice, or other job boards.
- Bypass CAPTCHA or anti-bot controls.
- Scrape behind authenticated sessions unless explicitly supported by an official API or export.
- Send recruiter messages without explicit user approval.
- Fabricate experience, certifications, degrees, or compensation history.
- Create fake identities or alternate profiles.
- Apply to jobs blindly.
- Modify resumes without preserving factual accuracy.

## 🛠️ Setup Instructions

1. Ensure Python 3.11+ is installed.
2. Clone the repository and navigate into it.
3. Create a virtual environment and activate it:
   ```bash
   python -m venv .venv
   source .venv/bin/activate
   ```
4. Install the package and dependencies:
   ```bash
   pip install -e ".[dev]"
   ```
5. (Optional) Copy `.env.example` to `.env` if you want LLM-drafted prose or enrichment. **No key is required to run the tool** — see below.

## 🗝️ Environment Variables

Copy `.env.example` to `.env` to configure your environment. **Every variable is optional.** The core loop — parse, score, recommend, export — runs with no `.env` file at all and no API key set. Keys only unlock LLM-drafted summaries, positioning, and recruiter messages; everything else (parsing, scoring, resume-variant selection, tracking) is deterministic rules code with no network call.

| Variable | Default | Notes |
|---|---|---|
| `ANTHROPIC_API_KEY` | unset | Optional. Enables LLM-drafted content when `LLM_PROVIDER=anthropic`. |
| `OPENAI_API_KEY` | unset | Optional. Enables LLM-drafted content when `LLM_PROVIDER=openai`. |
| `GEMINI_API_KEY` | unset | Optional. Google AI Studio key used when `LLM_PROVIDER=gemini`. |
| `GEMINI_MODEL` | `gemini-3.8-flash` | Gemini model used for optional LLM-drafted content. |
| `LLM_PROVIDER` | `gemini` | Optional content provider: `anthropic`, `openai`, or `gemini`. |
| `DATABASE_URL` | `sqlite:///data/job_huntress.db` | Local SQLite database location. |
| `DATA_DIR` | `data` | Where job posts, exports, packets, and resume variants are stored. |
| `LOG_LEVEL` | `INFO` | Logging verbosity. |
| `IMAP_HOST` | unset | Optional. Enables `scan inbox` / `scan-inbox` (job-alert email ingestion). |
| `IMAP_PORT` | `993` | IMAP port. |
| `IMAP_USER` | unset | Mailbox username for `scan inbox`. |
| `IMAP_PASSWORD` | unset | An app-specific password, not your real one — see `.env.example`. Never logged. |
| `IMAP_FOLDER` | `INBOX` | Folder `scan inbox` reads. |
| `IMAP_USE_SSL` | `true` | Whether to connect over `IMAP4_SSL`. |

Gemini's model is configurable with `GEMINI_MODEL`; the Anthropic and OpenAI adapters retain their
built-in defaults.

**`openai` is not a project dependency.** It is imported lazily inside `OpenAIProvider`, so it is only needed at runtime if you actually set `LLM_PROVIDER=openai`; run `pip install openai` yourself before doing so, or you'll get an `ImportError` the first time the tool tries to call it.

For Gemini, set `GEMINI_API_KEY`, optionally set `GEMINI_MODEL`, and set
`LLM_PROVIDER=gemini`. The official `google-genai` SDK is installed with the project. Gemini is used
only for optional packet drafting and enrichment; ingest and numeric scoring remain deterministic.

**LLM data boundary.** The core ingest, parsing, scoring, and tracking loop is local and does not
need an API key. `packet --enrich` is different: when it runs, the selected provider receives the
job description, company/role context, and the contents of `data/resumes/resume.json`. Create that
exact, gitignored file yourself if you want résumé-aware enrichment; no résumé is bundled with this
repository. Review the provider's terms before enabling enrichment and treat generated text as a
draft that requires human fact-checking.

*Note: Never commit your `.env` file to version control.*

## 🚀 What the tool does

- **Ingests job leads** via manual file import, pasted text (`--stdin`), URL fetching, or `scan inbox` job-alert email ingestion (LinkedIn, Indeed, Dice, Google Alerts) over IMAP.
- **Parses and normalizes** job descriptions with deterministic regex and keyword rules — compensation, location, remote status, contract type, and skills are all extracted in plain Python with no network call and no AI involved. Fit scoring is likewise a deterministic rules engine.
- **Scores role fit** based on location, compensation, skills (QA, AI/LLM, Fintech/Security).
- **Recommends resume variants** best suited to the job requirements.
- **Optionally drafts application materials** with an LLM (tailored summaries, positioning notes, recruiter messages) — only when an API key is configured; otherwise the packet still generates with the deterministic content and simply omits the LLM prose.
- **Optionally enriches with company recon** (`packet --enrich`): a company-recon-aware cover letter plus a research checklist of things the LLM could not verify from training data and wants you to check yourself. Reads your résumé from `data/resumes/resume.json` — a gitignored file you create; it is sent to the selected provider only when enrichment is explicitly requested. The LLM is instructed to request missing résumé/company information rather than invent it, but every generated claim still needs human review.
- **Tracks applications** in a local SQLite database with statuses and follow-up dates.

## 💻 CLI Usage

The tool provides 12 top-level commands. Four are recruiter commands or groups: `scan`, `jobs`,
`review`, and `demo`. Eight flat compatibility commands remain available: `ingest`, `score`,
`packet`, `list`, `status`, `followups`, `export`, and `scan-inbox`.

**One-release IMAP migration note:** `scan` is now a command group. Replace the old
`python -m app scan [options]` form with `python -m app scan inbox [options]`. The flat
`python -m app scan-inbox [options]` alias remains available for this release.

### Offline recruiter walkthrough

The recruiter console includes a deterministic, network-free demo that persists three sample
postings graded A, B, and D. Run the walkthrough from an interactive terminal:

```bash
huntress demo reset
huntress scan run --source demo --format json
huntress review  # run from an interactive terminal to choose actions
huntress jobs list
huntress jobs show demo-a
```

`demo reset` removes demo-owned database records only; it does not remove manual leads or generated
packet files. The first scan creates the A/B/D examples, and rerunning the scan is idempotent: the
same three postings are reported as unchanged without duplicating snapshots or findings. `review`
offers the limited actions `reviewed`, `skip`, `packet`, `next`, and `quit` only when both input and
output are attached to a real terminal. In scripts or other noninteractive environments, it is
read-only; use `huntress jobs status <job> <status>` for an explicit automated transition. Packet
output remains a draft for manual review. No command applies to a job or sends a message.

```bash
# Ingest — from a file, from pasted text on stdin, or from a URL.
# Exactly one of --file / --url / --stdin is required.
python -m app ingest --file tests/fixtures/jobs/ai_qa_engineer.txt
cat job_post.txt | python -m app ingest --stdin
python -m app ingest --url "https://boards.greenhouse.io/example/jobs/12345"
# Each prints something like: Job <id>: AI QA Engineer — 100/100 Grade A

# Re-score a stored job (e.g. after the scoring rules change)
python -m app score --job-id <id>

# Generate an application packet; add --cover-letter to also draft a short cover letter
python -m app packet --job-id <id>
python -m app packet --job-id <id> --cover-letter
# Prints: Wrote data/application_packets/<id>/<date>_<company-slug>_<role-slug>_application-packet.md
#         Review it, then apply manually. This tool never submits applications.

# Add --enrich for a company-recon-aware cover letter plus a "Research Checklist" of things
# to verify yourself before applying. It requires a configured provider/API key, the job's company
# name to be known, and a résumé at data/resumes/resume.json (gitignored -- create it yourself).
# With any of those missing, the packet still generates normally, with a note explaining what did
# not run -- never an error.
python -m app packet --job-id <id> --enrich

# List stored jobs, optionally filtered by status and/or grade
python -m app list
python -m app list --status apply_now
python -m app list --grade A

# Update a job's tracked status — see "Status ladder" below for the allowed moves
python -m app status --job-id <id> --set reviewed

# Show follow-ups; --due limits to ones due today or earlier
python -m app followups
python -m app followups --due

# Print a stored job's cleaned description as text
python -m app export --job-id <id>

# Ingest job-alert emails (LinkedIn, Indeed, Dice, Google Alerts) over IMAP.
# Requires IMAP_HOST/IMAP_USER/IMAP_PASSWORD -- see Environment Variables above.
# With none configured, this prints a setup hint and exits non-zero; every
# other command is unaffected.
python -m app scan inbox                       # last 7 days, IMAP_FOLDER
python -m app scan inbox --since 14d --folder "Job Alerts" --limit 50
python -m app scan inbox --dry-run             # report what would be ingested; writes nothing
python -m app scan-inbox --dry-run             # one-release flat compatibility alias
# A posting whose real description can be fetched (ATS-hosted: Greenhouse, Lever, Workday,
# Ashby) is scored exactly like a pasted job. A posting the fetch can't reach (LinkedIn and
# Indeed block automated fetches by design) is stored as a scoreless stub -- no fit score is
# ever invented for a posting whose description was never read. Paste the description later
# (`ingest --file`/`--stdin`/`--url`) to enrich a stub into a scored lead; it dedupes onto the
# same record rather than creating a second one. Never marks, moves, or deletes mail.
```

**Status ladder.** Transitions are enforced and must happen in order — you cannot jump straight
from `new` to `applied`. Allowed moves:

- `new` → `reviewed` or `apply_now`
- `reviewed` → `apply_now` or `drafted`
- `apply_now` → `drafted`
- `drafted` → `applied`
- `applied` → `follow_up_due` or `interviewing`
- `follow_up_due` → `interviewing`

Any non-terminal status can also move directly to a terminal one (`rejected`, `closed`, `skip`)
at any point. A full walk from a fresh import to "applied" looks like:

```bash
python -m app status --job-id <id> --set reviewed
python -m app status --job-id <id> --set apply_now   # or skip straight to drafted from reviewed
python -m app status --job-id <id> --set drafted
python -m app status --job-id <id> --set applied
```

**`ingest --url` expectations.** It respects `robots.txt` and never renders JavaScript, bypasses a CAPTCHA, or scrapes behind a login — this is intended behavior, not a missing feature. In practice that means it succeeds on ATS-hosted postings (Greenhouse, Lever, Workday, and similar) and fails politely on major job boards that return a JS-only shell or a 403 to a plain fetch. On failure it raises an error telling you to paste the description instead — use `ingest --stdin` or `ingest --file`.

## 🖥️ Current interface

The supported interface is the `huntress`/`python -m app` CLI. There is no web dashboard in this
repository; use the CLI's `jobs`, `review`, `list`, and `followups` commands to inspect the queue.

## 🧰 Repository-local agent skills

The repository includes the `acquire-codebase-knowledge` skill in both `.agents/skills/` and
`.claude/skills/` so the same codebase-discovery workflow is available to the supported agent
tooling. The copies are intentionally kept in sync. These files are project tooling, not runtime
application dependencies. Local Claude settings (`.claude/settings.local.json`), caches, editor
metadata, credentials, and résumé data remain untracked and must not be committed.

## 🔒 Data Privacy Notes

- **Local-first storage**: Application tracking runs entirely on local SQLite.
- **PII redaction**: Logging automatically redacts emails, phone numbers, and addresses.
- **Provider boundary**: API keys remain local. Résumé data remains local unless you explicitly run
  `packet --enrich`, which sends the résumé and job context to the configured LLM provider.

## ✅ Example Workflow

1. User finds a job posting for "AI Quality & Governance Engineer."
2. User copies the job URL into the CLI (`python -m app ingest --url ...`).
3. App parses the role, computes a deterministic fit score, and assigns the corresponding grade.
4. App recommends the "AI Quality Engineer / LLM Evaluation" resume variant.
5. User runs the packet command (`python -m app packet --job-id ...`), generating a recruiter message, tailored resume summary, application notes, and a manual apply checklist.
6. User reviews the materials and manually applies to the job.
7. User walks the status ladder as the application progresses — each step must be run in order
   (see "Status ladder" above):
   ```bash
   python -m app status --job-id <id> --set reviewed
   python -m app status --job-id <id> --set drafted
   python -m app status --job-id <id> --set applied
   ```
8. App records a provisional follow-up date from the "applied" transition; use `followups` to review
   the queue rather than expecting a background notification service.

## 🧪 Testing Instructions

Run the full test suite using pytest:
```bash
pytest --cov=app tests/
```
Verify type strictness with mypy:
```bash
mypy --strict app/
```
The full-project check currently reports three pre-existing Click typing errors in
`app/console/review_commands.py`. Strict-check the changed modules separately when validating a
provider or CLI change:
```bash
mypy --strict app/config/settings.py app/llm/provider.py app/console/legacy_commands.py
```
Check code formatting with Ruff:
```bash
ruff check app tests
```
