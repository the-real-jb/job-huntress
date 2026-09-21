# Quickstart

Everything below runs with **no API key**. Scoring, parsing, variant selection, and packet
export are deterministic — a key only adds optional LLM-drafted prose or résumé-aware enrichment.

## One-time setup

```bash
cd /path/to/job-huntress
python3 -m venv .venv                 # Python 3.11 or newer
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

Add a shell alias so you are not typing the venv path every time:

```bash
alias jh='python -m app'              # run this after activating .venv
```

The CLI works from any directory once that alias is set: a relative `DATABASE_URL` or `DATA_DIR`
(the defaults) is always resolved against the repository root — the directory containing
`pyproject.toml` — never against whatever directory you happened to run `jh` from. Run `jh
ingest` from the repo, from `/tmp`, or from `$HOME` and every one reads and writes the exact same
database. If you want a different location entirely, set `DATABASE_URL`/`DATA_DIR` to an
*absolute* path in `.env` — an absolute override always wins untouched.

## The loop

**1. Paste a posting.** Copy the job description into a file, or pipe it straight in:

```bash
jh ingest --file ~/job-hunt/some-role.txt
pbpaste | jh ingest --stdin                 # macOS: straight from the clipboard
jh ingest --url "https://boards.greenhouse.io/acme/jobs/123"
```

`--url` respects `robots.txt` and does not render JavaScript or bypass anti-bot controls, so it
works on ATS pages (Greenhouse, Lever, Workday) and fails politely on the big aggregators —
telling you to paste instead. That is intended, not a bug.

You get back a score immediately:

```
Job 0dc57a013bff: Senior AI Quality Engineer (Contract) — 100/100 Grade A
```

**2. See why it scored that way.**

```bash
jh score --job-id 0dc57a013bff
```

```
  work_type:        20/20 — W2 contract
  location:         20/20 — hybrid in target city
  compensation:     15/15 — $82/hr
  qa_sdet:          15/15 — strong direct match
  ai_llm:           20/20 — direct target match
  fintech_security: 10/10 — strong match
```

Every point traces to matched terms. Grades: **A** 85+ apply now · **B** 70–84 worth outreach ·
**C** 55–69 monitor · **D** below 55 skip.

**3. Generate the application packet.**

```bash
jh packet --job-id 0dc57a013bff --cover-letter
```

Writes a Markdown file under `data/application_packets/<job-id>/` containing the job summary,
the score breakdown, the recommended résumé variant and why, the skills to lead with, risk and
red-flag notes, a recruiter message, an optional cover letter, a manual application checklist,
and a provisional follow-up date.

Add `--enrich` after configuring Gemini (or another supported provider) and creating
`data/resumes/resume.json`. It adds a résumé-aware company-recon draft and a research checklist of
things to verify before you apply. The résumé and job context are sent to the selected provider
only for this explicit command. Without the required provider, company name, or résumé file, the
packet says what was skipped and still completes.

**4. Track it.**

```bash
jh list                          # everything, best score first
jh list --grade A                # only the strong ones
jh list --status apply_now

jh status --job-id <id> --set reviewed
jh status --job-id <id> --set drafted
jh status --job-id <id> --set applied      # starts the follow-up clock

jh followups                     # everything with a follow-up date
jh followups --due               # only what is due now
```

The status ladder is enforced: `new → reviewed / apply_now → drafted → applied →
follow_up_due / interviewing`. Any non-terminal status can jump straight to `rejected`,
`closed`, or `skip`. Invalid jumps are refused rather than silently accepted.

**5. Get the cleaned text back out.**

```bash
jh export --job-id <id>
```

## What it will not do

It never submits an application, never sends a message, never scrapes behind a login, and never
invents experience you do not have. Every artifact is a draft for you to review and send
yourself. Where a résumé or company claim cannot be grounded in the posting or your own résumé
data, the tool asks you for it rather than filling it in. Still fact-check every generated artifact
before using it.

## Optional: enable the LLM layer

```bash
cp .env.example .env
# then set GEMINI_API_KEY=..., GEMINI_MODEL=gemini-3.8-flash,
# and LLM_PROVIDER=gemini in .env
```

All settings are optional: `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`,
`GEMINI_MODEL`, `LLM_PROVIDER` (default `gemini`), `DATABASE_URL`, `DATA_DIR`, `LOG_LEVEL`.
Gemini support is installed with the project. To use `LLM_PROVIDER=openai`, install `openai`
separately — it is deliberately not a project dependency.

For Gemini enrichment, set `GEMINI_API_KEY`, optionally set `GEMINI_MODEL`, set
`LLM_PROVIDER=gemini`, and save your résumé JSON as the exact path `data/resumes/resume.json`.
That file is gitignored and is not bundled with the repository. Do not enable enrichment unless you
are comfortable sending that résumé and the job context to the selected provider.

## Where things live

The database always lives under the **repository root** — the directory containing
`pyproject.toml` — regardless of which directory you ran `jh` from, unless you have overridden
`DATABASE_URL`/`DATA_DIR` with an absolute path of your own.

| Path | What |
|---|---|
| `data/job_huntress.db` | SQLite tracker (created on first run, chmod 0700), always resolved from the repo root |
| `data/application_packets/<job-id>/` | Generated packets |
| `data/resumes/resume.json` | Optional local résumé input for `packet --enrich` (gitignored) |
| `config/scoring_rules.yml` | Weights, keyword lists, grade bands — tune scoring here, no code change |
| `templates/resume_summary_variants.yml` | Your five résumé variants |

## Tests

```bash
.venv/bin/pytest -q
.venv/bin/ruff check app tests
.venv/bin/mypy --strict app/
```

The full strict check currently reports three pre-existing Click typing errors in
`app/console/review_commands.py`; provider/CLI changes can be checked with:

```bash
.venv/bin/mypy --strict app/config/settings.py app/llm/provider.py app/console/legacy_commands.py
```
