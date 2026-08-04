# Job Huntress Recruiter Console Design

**Date:** 2026-08-03
**Status:** Draft — awaiting written spec review
**Scope:** Modular public-source discovery, durable analysis history, and an interactive terminal
recruiter workflow
**Builds on:** `2026-08-01-job-huntress-mvp-design.md` and `handoff-doc.txt`

## 1. Purpose

Job Huntress should operate as a local, human-controlled recruiter. It discovers credible job
postings through manual and scheduled scans, preserves what each source reported, applies the
existing deterministic parsing and scoring rules, and presents a prioritized queue for review.

The system must remain easy to extend. New job sources, analysis skills, rulesets, search indexes,
and outbound event consumers should be added through small adapters rather than edits across the
CLI, persistence, and scoring layers.

## 2. Goals and Non-Goals

### Goals

- Scan configured sources manually or on a schedule.
- Add and remove source adapters without changing the scoring engine.
- Preserve source provenance and immutable posting snapshots.
- Store versioned deterministic and AI-produced findings for later analysis.
- Prescreen against an explicit, versioned candidate profile covering skills, location, work type,
  compensation, seniority, and exclusions.
- Provide a guided Typer and Rich terminal workflow for reviewing opportunities.
- Support non-interactive commands with stable JSON output for schedulers and automation.
- Keep SQLite as the local source of truth while leaving clean seams for FTS, vector search,
  alternate rulesets, AI skills, and webhooks.

### Non-Goals

- Automatic job applications or recruiter messages.
- Authenticated scraping, CAPTCHA bypass, browser evasion, or fake accounts.
- A resident cloud service, browser UI, or full-screen Textual application in this release.
- Generic HTML crawling or LinkedIn/Indeed automation.
- Vector embeddings before a concrete analysis query requires them.
- A dynamic third-party plugin marketplace. Initial extensibility uses typed protocols and an
  explicit registry owned by the application.

## 3. Architectural Principles

1. **Source evidence is immutable.** A changed posting creates a new snapshot; it never rewrites
   the earlier evidence.
2. **The score of record stays deterministic.** AI may add versioned qualitative findings but may
   not change the numeric fit score.
3. **Connectors discover; services decide.** Source-specific code fetches and normalizes records.
   It never scores, merges, changes application status, or generates application materials.
4. **Manual and scheduled scans use one service.** Scheduling selects due subscriptions and calls
   the same scan operation used by the CLI.
5. **Automation is explicit and inspectable.** Machine-readable output uses stable schemas; all
   external actions require opt-in configuration and emit audit records.
6. **Local-first does not mean history-free.** SQLite stores source observations, snapshots,
   findings, scan health, and workflow state needed for future analysis.

## 4. System Architecture

```text
Typer/Rich CLI         launchd or cron
      |                      |
      +---- manual/due ------+
                 |
             ScanService
                 |
       SourceConnector registry
      /          |           \
 ATS adapters   RSS     aggregator/demo
                 |
      source identity + snapshots
                 |
     existing parse/score/import services
                 |
      findings + current JobLead projection
                 |
       review queue / packet workflow
```

Presentation code depends on services, services depend on repository and connector protocols, and
pure parsing/scoring code depends on neither I/O nor persistence. A composition root builds the
registries and runtime context. Modules do not import a global service locator.

All state created for one observed posting is committed through a `PostingUnitOfWork`. Source
identity, snapshot, observation, findings, the `JobLead` projection, audit events, and outbox events
either commit together or roll back together. Repositories participating in this unit of work use
`flush`, not independent commits. Scan-run start/end records use a separate durable transaction so
a crashed scan remains visible. This deliberately replaces the current commit-per-repository-method
pattern for new orchestration paths.

## 5. Extension Contracts

The first release uses Python protocols and explicit registries. Removing an extension means
disabling its configuration or removing one registry entry; persisted provenance remains readable.

### 5.1 Source connectors

```python
class SourceConnector(Protocol):
    source_id: str
    capabilities: SourceCapabilities

    def validate(self, config: SourceConfig) -> None: ...
    def scan(
        self,
        request: ScanRequest,
        checkpoint: SourceCheckpoint | None,
    ) -> ScanPage: ...
```

`ScanPage` contains normalized `DiscoveredPosting` items, an opaque next cursor, exhaustion state,
and response metadata. A discovered posting retains the provider's external ID, canonical and
direct URLs, title, company, dates, structured fields, raw text, raw payload, content hashes, and
attribution requirements. It is not reduced immediately to the current minimal `RawSource`.

Initial connectors:

- deterministic demo connector for offline exploration and tests;
- Greenhouse, Lever, and Ashby public job-board APIs;
- configurable RSS/Atom connector for approved feeds;
- Adzuna later as the first credentialed broad-search adapter.

This release monitors boards and feeds explicitly configured by the user; it does not discover
arbitrary employer boards. A source is eligible only when it has a public official API, an approved
feed, or explicit aggregator access terms; requires no authenticated scraping; supplies stable
identity or canonical links; documents attribution and rate limits; and has a recorded policy URL
and review date. Only the demo source is enabled by default. Credibility tiers (`official_board`,
`approved_feed`, `licensed_aggregator`, `manual`, `unverified`) affect enablement and visible source
risk, never the deterministic fit score. Unverified sources are disabled until approved.

### 5.2 Analysis producers and skills

An `AnalysisProducer` consumes a posting snapshot plus an explicit analysis context and returns one
or more `AnalysisFinding` payloads. Producers declare a stable key, version, output schema version,
and whether they are deterministic or AI-backed.

The default producers wrap the existing parser, fit scorer, red-flag detector, and resume-variant
selector. Future producers may implement company research, semantic clustering, gap analysis, or
specialized AI skills. A producer cannot mutate a lead or another producer's finding. The service
appends findings and then updates the current lead projection within one transaction.

### 5.3 Rulesets

`RulesetProvider` returns an immutable, validated ruleset plus its content hash and semantic
version. The existing YAML rules remain the default. Alternative profiles may be registered later,
but every finding records the exact ruleset identity used. Required weight keys and the 100-point
sum are validated before a scan can score postings.

### 5.4 Candidate profiles

`CandidateProfileProvider` returns an immutable profile, semantic version, and content hash. A
profile defines required and preferred skills, excluded terms, target locations, remote/on-site
preferences, contract types, compensation floor, seniority boundaries, and source preferences.
The initial provider reads `config/candidate_profile.yml`; future providers may load other profiles
without changing scoring code.

Every parsed, scored, risk, and recommendation finding records the profile hash. All postings are
stored even when they fail a hard preference; exclusions affect recommendation and queue placement,
not evidence retention. `huntress analysis replay --profile PROFILE` rescreens existing immutable
snapshots without refetching them and appends new findings rather than overwriting history.

The default queue sorts by actionable recommendation, then lower risk, fit score descending,
posting date descending, first-seen time descending, and stable lead ID. Hard-excluded postings
remain available under `jobs list --recommendation skip` but do not appear in the default review
queue.

### 5.5 Search and vector indexes

`SearchIndex` defines indexing, removal, search, health, and rebuild operations. SQLite FTS5 is the
default implementation and is always derived from persisted snapshots and findings. If FTS5 is
unavailable, the CLI reports degraded capability and uses bounded `LIKE` search.

A future `VectorIndex` adapter may store embeddings in SQLite, a vector extension, or an external
database. Embeddings remain rebuildable derived data keyed by stable snapshot/finding hashes; they
never become the source of truth. No vector dependency ships in the first release.

### 5.6 Events and webhooks

Services publish typed internal domain events after committed state changes. `EventSink` adapters
may write audit records, local files, or future webhooks. Webhooks are disabled by default,
configured explicitly, retry from an outbox, redact sensitive fields, sign requests, and never
include raw resumes or full posting bodies unless a user opts in to that exact sink.

## 6. Persistence Model

The schema is additive. `JobLead` remains the terminal-facing current projection during migration.

### Source and scan tables

- `SourceDefinition`: adapter kind, display name, credibility tier, policy/terms URL, enabled state,
  non-secret configuration, and review timestamps.
- `SourceSubscription`: one source definition may own many independently named subscriptions, each
  with its own query, filters, cadence, timezone, next run, AI policy, and enabled state.
- `SourceCheckpoint`: subscription-scoped opaque cursor, ETag/Last-Modified values, and next
  eligible request time.
- `SchedulerLease`: lease name, owner token, acquired time, expiry, and fencing generation.
- `ScanRun`: source, trigger, status, timestamps, adapter/config versions, before/after cursors,
  counts, and summarized errors.
- `ScanObservation`: every new, unchanged, changed, blocked, thin, malformed, or failed item seen
  during a run.

### Posting and analysis tables

- `SourcePosting`: stable source identity, canonical URL, first/last seen, closed state, and optional
  link to a logical lead.
- `PostingSnapshot`: append-only raw and normalized text, payload JSON, content hashes, retrieval
  metadata, posted/closing dates, and fetch time.
- `AnalysisFinding`: append-only producer/version/input/config/schema identity and JSON payload,
  optionally superseding an earlier finding.
- `JobLead`: current workflow state and current projections, augmented with current snapshot,
  canonical identity, first/last seen, and explicit merge linkage.

Typed columns hold fields used for filters and sorting. JSON holds sanitized source-specific
payloads and explanation-rich findings. An FTS5 virtual table indexes the current title, company,
description,
and skills and can be rebuilt entirely from canonical data.

## 7. Identity, Deduplication, and Merging

Automatic identity uses, in order:

1. source plus external job ID;
2. source instance or board ID plus connector-canonical URL.

Content hashes are evidence that two records may be duplicates, not authoritative job identity.
Identical descriptions can represent simultaneous requisitions or reopened roles. Content hash,
company, title, location, requisition ID, source instance, and posting date create a merge candidate
for human review. Manual imports without a stable ID follow the same candidate path.

Cross-source similarity in company, title, location, and dates creates a merge candidate; it never
merges automatically. Confirmed merges preserve every source posting and snapshot, link them to the
surviving lead, and leave an audit trail. Evidence is never deleted to make a queue look cleaner.

## 8. Scan Workflow

`ScanService.run(source_ids, trigger)` performs the shared manual/scheduled path:

1. Create and commit a running `ScanRun`.
2. Load source policy, subscription, checkpoint, and request budget.
3. Validate configuration and request a page using the last durable opaque cursor.
4. For each valid item, commit source identity, immutable snapshot, observation, findings, current
   lead projection, audit events, and outbox events through one `PostingUnitOfWork`.
5. Quarantine malformed items as failed observations and continue the page.
6. After every item in the page is durable, commit its next cursor and request the next page.
7. Stop at exhaustion, cancellation, 20 pages, 1,000 observed items, or five minutes—whichever
   occurs first—and record the limiting reason.
8. Finish the run with counts, partial failures, and next eligible time.

Transactions are short and per posting; a network scan does not hold a database transaction open.
Replaying a page is safe because identities, snapshot hashes, and finding analysis keys are
idempotent. A page-level failure leaves the prior cursor unchanged. A crash during a page therefore
replays that page, while already committed items become unchanged observations rather than
duplicates. Cancellation records a cancelled or partial run and preserves the last page cursor
whose items all committed.

## 9. Scheduling

Job Huntress does not run a permanent scheduler daemon. `huntress scan due` selects due
subscriptions and calls `ScanService`. On macOS, `huntress schedule install` creates a user-approved
`launchd` job that periodically invokes this non-interactive command. `schedule show`, `test`, and
`remove` make the state visible and reversible. Other platforms can use the same command from cron
or Task Scheduler.

Scheduling code contains no connector behavior. Only one due-scan process may hold the scheduler
lease. Lease acquisition is an atomic compare-and-swap against an expired lease, assigns a random
owner token and increasing fencing generation, expires after five minutes, and renews once per
minute. A crashed owner loses authority after expiry; stale owners cannot finish runs after a newer
generation acquires the lease. Each subscription permits only one running scan.

Subscription schedules retain their IANA timezone but persist `next_run_at` in UTC. A nonexistent
spring-forward time runs at the next valid local time; a repeated fall-back time runs once because
the previous UTC occurrence is recorded. Rate-limit backoff moves `next_run_at` no earlier than the
connector's next eligible time. Overlapping `scan due` processes, lease expiry, DST boundaries, and
crash recovery are required integration tests. SQLite WAL, a busy timeout, and short units of work
prevent ordinary CLI reads from blocking.

## 10. Terminal Interface

Typer provides the command tree and automation-safe parameters. Rich renders tables, progress, and
panels only for human output.

- `huntress doctor`
- `huntress sources list|add|enable|disable|test`
- `huntress subscriptions list|add|edit|enable|disable|test`
- `huntress scan run [--subscription ID|--source ID|--all]`
- `huntress scan due`
- `huntress scan history|show`
- `huntress jobs list|show|score|status|search`
- `huntress review`
- `huntress packet build`
- `huntress followups --due`
- `huntress schedule install|show|test|remove`
- `huntress analysis run|replay|history`
- `huntress demo reset`

`huntress review` shows a prioritized queue and then source provenance, score explanations, matched
and missing skills, risks, raw excerpts, and available actions for one lead at a time. It never
submits an application or sends a message.

Human mode uses colors and prompts only on a TTY. Automation mode uses `--format json|jsonl`,
`--no-color`, stable field names, stdout for data, and stderr for diagnostics. Exit codes are 0 for
success, 1 for domain/runtime failure, 2 for usage/configuration error, 3 for a partial multi-source
scan, and 130 for user interruption.

The package adds `huntress = "app.cli:app"` as its console entry point. `python -m app` remains a
compatibility shim, and the seven existing flat commands remain aliases for one release. Human TTY
use prints a migration hint; JSON/JSONL output never contains deprecation prose.

`scan run --subscription` scans exactly one subscription, `--source` scans all enabled
subscriptions for that source, and `--all` scans every enabled subscription. `scan due` selects
only enabled subscriptions whose UTC `next_run_at` is due. Checkpoints are never shared between
subscriptions, even when they use the same connector and board.

The exact offline smoke path is:

```bash
huntress demo reset
huntress scan run --source demo --format json
huntress review
```

The demo scan creates one scan run, three source postings and snapshots, three deterministic
finding sets, and three leads graded A, B, and D. Re-running it creates a new successful scan run
with unchanged observations and no additional leads or snapshots. The guided review selects the
A-grade lead, displays its provenance and score breakdown, changes it to `reviewed`, and can build
a draft packet without network access.

## 11. Error and Policy Handling

Connectors raise typed failures: misconfigured, policy-blocked, rate-limited, temporary, permanent,
or malformed-item. One source failure does not discard successful sources. Partial scans persist
their results and errors and exit with code 3.

Rate limits, attribution text, direct-link requirements, request budgets, cache TTLs, and policy
review dates live with each source definition. Secrets are referenced by environment-variable name
and never stored in source JSON. Retry-After and conditional requests are honored; retries are
bounded and apply only to transient failures.

Scheduled scans run deterministic producers only by default. AI producers require explicit
per-subscription opt-in plus nonzero item and token limits. Usage and model identity are recorded;
reaching a budget skips remaining AI work without affecting deterministic findings.

`analysis run` selects snapshots and producers explicitly. `analysis replay` recomputes findings
after a profile, ruleset, producer, prompt, or model change without refetching source data. An
analysis key hashes the snapshot, producer/version, profile, ruleset, producer configuration,
schema, and optional model/prompt identities. The same key is idempotent; any meaningful version
change produces a new append-only finding.

## 12. Migration and Database Operations

Alembic replaces `create_all`-only evolution before the new schema lands. The first migration:

1. backs up the database and runs `PRAGMA integrity_check`;
2. creates new tables, indexes, and FTS structures;
3. backfills legacy leads into source postings and snapshots;
4. records current score/red-flag state as versioned legacy findings;
5. verifies row counts and hashes;
6. retains legacy projection columns during a dual-read transition.

Connections enable foreign keys, WAL, a busy timeout, and `synchronous=NORMAL`. New scan entities
use full UUID/ULID-style identifiers and timezone-aware UTC timestamps.

## 13. Security and Retention

- No posting or resume bodies appear in logs, webhook payloads, or audit metadata by default.
- The local database and artifact directories use restrictive permissions where supported.
- Snapshots and findings are retained by default because provenance is a core feature.
- Whole listing pages are not retained; only the individual posting text, source payload, hashes,
  and retrieval metadata are stored.
- Each connector declares which raw payload fields may be retained. Unknown fields are dropped by
  default; allow/deny lists are tested per connector.
- Persisted canonical URLs strip fragments and tracking or secret query parameters, including
  `utm_*`, `token`, `key`, `signature`, and `auth`, unless a connector explicitly allowlists a
  non-secret query field required for identity.
- Extracted posting text is limited to 1 MiB and sanitized raw JSON to 2 MiB. Oversized items are
  quarantined with hashes and error metadata rather than truncated silently.
- The first release does not add application-level SQLite encryption. It relies on OS full-disk
  encryption, creates database and artifact files with owner-only permissions where supported, and
  makes `huntress doctor` warn when permissions are broader. SQLCipher remains an optional future
  database adapter.
- A future explicit prune operation may remove old diagnostic bodies while retaining hashes,
  findings, application-linked evidence, and tombstone audit records.
- Disabling or removing a connector never cascades into deletion of existing evidence.

## 14. Testing Strategy

- A shared connector contract suite validates identity, pagination, checkpointing, attribution,
  rate-limit behavior, and typed failures.
- Demo and fake connectors make scan integration tests hermetic.
- Temporary SQLite tests cover migrations, snapshots, idempotent replay, failure isolation,
  dedupe, human-confirmed merging, finding versioning, FTS rebuilds, and queue ordering.
- Transaction tests inject failures after each posting write and prove snapshots, observations,
  findings, projections, audit events, and outbox rows are never partially durable.
- Identity tests keep simultaneous same-body requisitions and reopened roles distinct.
- Pagination tests crash after page N and resume from the last fully committed cursor without loss
  or duplicate leads.
- Typer `CliRunner` tests cover command parsing, help, exit codes, JSON schemas, no-color output,
  and scripted review prompts without brittle ANSI snapshots.
- A scheduler contract test runs `scan due --format json --no-color` with stdin closed and proves it
  never prompts.
- Layer-boundary tests keep connector, database, Rich, Typer, and AI imports out of pure parsing and
  scoring modules.
- Existing no-key, no-network, scoring-regression, packet, and audit tests remain required.
- Security tests verify permissions and prove credentials, tracking tokens, disallowed payload
  fields, and protected PII do not enter snapshots, logs, exports, audit records, or event sinks.

## 15. Delivery Boundaries

Implementation planning should divide the design into independently reviewable milestones:

1. Thin vertical slice: minimal additive schema, demo connector, scan service, deterministic
   findings, Typer/Rich review, status change, and the exact offline smoke path.
2. Alembic migration/backfill, unit-of-work repositories, and database hardening.
3. Complete extension protocols, registries, candidate profiles, and deterministic replay.
4. Production scan orchestration, pagination, provenance, findings, and failure isolation.
5. Greenhouse, Lever, Ashby, and generic RSS connectors.
6. Scheduling and operational health commands.
7. FTS5 search and analysis export.

Vector indexes, external skill packages, arbitrary third-party plugins, webhook delivery, Adzuna,
and a Textual dashboard remain explicit expansion points rather than hidden requirements of the
first release.

## 16. Acceptance Criteria

- A user can run an offline demo scan and explore the complete recruiter workflow.
- The exact demo smoke path creates the specified records, supports review and a status change, and
  is idempotent on its second scan.
- A user can configure, test, enable, disable, manually scan, and schedule supported sources.
- A scheduled scan never prompts and records a durable run result.
- Each discovered posting retains source identity, attribution, snapshots, and observations.
- New or changed postings are deterministically parsed, scored, and queued with explanations.
- Findings record the candidate-profile and ruleset hashes; changing either can rescreen stored
  snapshots without refetching or overwriting history.
- Repeated scans are idempotent; content-only or uncertain cross-source duplicates require human
  confirmation.
- Every deterministic or AI finding records producer, input, rules/config, schema, and model/prompt
  identity where applicable.
- Source failures are isolated and visible as partial runs.
- The recruiter queue supports human review, status changes, packet generation, and follow-ups.
- No command submits applications, bypasses source controls, or sends messages without approval.
- New connectors, rulesets, analysis skills, search/vector indexes, and event sinks can be added
  through their contracts without changes to pure parsing/scoring modules.
- Failure injection proves each posting's evidence, findings, projection, audit, and outbox state
  commits atomically or not at all.
