# Job Huntress Recruiter Console Design

**Date:** 2026-08-03
**Status:** Approved for implementation planning
**Scope:** Modular source discovery, durable candidate and job analysis, application-material
drafts, and an interactive terminal recruiter workflow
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

- Discover and persist candidate job boards for IT-related work through policy-compliant source
  directories, then require review before enabling them.
- Maintain a durable catalog of discovered, approved, configured, disabled, and rejected sources.
- Import real resumes into immutable, evidence-backed candidate-profile snapshots.
- Create reusable resume and cover-letter templates and populate reviewable drafts from verified
  candidate evidence and a specific job description.
- Scan configured sources manually or on a schedule.
- Add and remove source adapters without changing the scoring engine.
- Preserve source provenance and immutable posting snapshots.
- Store versioned deterministic and AI-produced findings for later analysis.
- Create job-specific application profiles that pair scoped resume and cover-letter drafts with the
  posting and its responsibilities.
- Prescreen against an explicit, versioned candidate profile covering skills, location, work type,
  compensation, seniority, and exclusions.
- Provide ATS-style structure feedback and deterministic job-alignment scoring without claiming to
  reproduce any vendor's proprietary ATS algorithm.
- Provide a guided Typer and Rich terminal workflow for reviewing opportunities.
- Support non-interactive commands with stable JSON output for schedulers and automation.
- Keep SQLite as the local source of truth while leaving clean seams for FTS, vector search,
  alternate rulesets, AI skills, and webhooks.

### Non-Goals

- Automatic or assisted job submission. The application never submits a job application.
- Recruiter-message sending in this release. It creates drafts only; any future sender requires a
  separate design and explicit per-message approval.
- CAPTCHA or anti-bot bypass under any circumstances.
- Authenticated page scraping, browser evasion, or fake accounts. A dedicated connector may use an
  official authenticated API or user-authorized export when its terms permit.
- A resident cloud service, browser UI, or full-screen Textual application in this release.
- Generic HTML crawling or LinkedIn/Indeed automation in the initial release.
- Vector embeddings before a concrete analysis query requires them.
- A dynamic third-party plugin marketplace. Initial extensibility uses typed protocols and an
  explicit registry owned by the application.

## 3. Architectural Principles

1. **Source evidence is immutable.** A changed posting creates a new snapshot; it never rewrites
   earlier evidence. Derived diff metadata and labels make duplicate and changed listings visible.
2. **The score of record stays deterministic.** AI may add versioned qualitative findings but may
   not change a numeric fit finding. New inputs, profiles, or rules create a new finding rather
   than mutating the old one.
3. **Connectors discover; services decide.** Source-specific code fetches and normalizes records.
   It never scores, merges, changes application status, or generates application materials.
4. **Manual and scheduled scans use one service.** Scheduling selects due subscriptions and calls
   the same scan operation used by the CLI.
5. **Automation is explicit and inspectable.** Machine-readable output uses stable schemas; all
   external actions require opt-in configuration and emit audit records.
6. **Local-first does not mean history-free.** SQLite stores source observations, snapshots,
   findings, scan health, application state, and workflow history needed for later analysis.
7. **Candidate claims require evidence.** Generated resume and cover-letter claims must trace to an
   imported candidate document or an explicit user-authored profile fact.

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
    version: str
    config_schema_version: str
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
direct URLs, title, company, dates, structured fields, retrieved text and payload, content hashes,
and attribution requirements through the ingestion boundary. Before persistence, the service
routes contact PII to protected contact records and drops credentials, tokens, and signatures.
Only configured secret-reference names may persist. The item is not reduced immediately to the
current minimal `RawSource`.

Initial connectors:

- deterministic demo connector for offline exploration and tests;
- Greenhouse, Lever, and Ashby public job-board APIs;
- configurable RSS/Atom connector for approved feeds;
- Adzuna later as the first credentialed broad-search adapter.

Catalog providers may discover candidate boards, but posting connectors monitor only sources the
user has configured. A source is eligible after a recorded policy review confirms an official
public API, approved feed, licensed aggregator access, or documented permission for unauthenticated
public-page retrieval. The review records attribution, rate limits, stable identity, retained-field
rules, a policy URL, and a review date. Only the deterministic demo source is enabled by default.
Credibility tiers (`official_board`, `approved_feed`, `licensed_aggregator`, `manual`, `unverified`)
affect enablement and visible source risk, never the deterministic fit score.

### 5.2 Source catalog providers

```python
class SourceCatalogProvider(Protocol):
    provider_id: str
    version: str
    config_schema_version: str

    def discover(
        self,
        request: CatalogRequest,
        checkpoint: CatalogCheckpoint | None,
    ) -> SourceCandidatePage: ...
```

A catalog provider discovers boards, not job postings. The first optional provider reads board
metadata and outbound links from the
[Job Search Database Tech & IT directory](https://www.jobsearchdb.com/job-board-categories/tech),
subject to a current policy review. It does not crawl the destination boards. Each candidate stores
its canonical domain, categories, geography, discovery evidence, detected API/feed/ATS endpoints,
access method, timestamps, confidence, and `pending`, `approved`, `rejected`, or `retired` state.
Approval may promote a candidate into `SourceDefinition`; it never enables a connector or scan
subscription automatically.

Catalog identity uses the provider's stable external ID when available; otherwise it uses the
normalized canonical domain plus board path or tenant key. A shared domain alone is only a
similarity signal because one ATS host may serve many independent boards.

### 5.3 Analysis producers and skills

An `AnalysisProducer` consumes an explicit `AnalysisInput` containing typed evidence references,
their content hashes, and an analysis context. It returns one or more `AnalysisFinding` payloads.
This supports posting-only findings as well as resume structure, profile extraction, job alignment,
and document-generation findings without coupling every producer to `JobLead`. Producers declare a
stable key, version, output schema version, and whether they are deterministic or AI-backed.

The default producers wrap the existing parser, fit scorer, red-flag detector, and resume-variant
selector. Future producers may implement company research, semantic clustering, gap analysis, or
specialized AI skills. A producer cannot mutate a lead or another producer's finding. The service
appends findings and updates the current lead projection within one transaction. Findings become
durable immediately; human approval is separate, versioned review state on application drafts and
workflow decisions.

A job listing profile is an `AnalysisFinding` with kind `job.parsed`, tied to one immutable posting
snapshot. It is not a second canonical job record. Resume structure, job alignment, and generation
similarly use distinct finding kinds with explicit evidence references.

### 5.4 Rulesets

`RulesetProvider` returns an immutable, validated ruleset plus its exact content, content hash,
schema version, and semantic version. The existing YAML rules remain the default. Every finding
records the exact persisted ruleset version used. Required weight keys and the 100-point sum are
validated before a scan can score postings.

### 5.5 Candidate profiles

`CandidateProfileProvider` returns an approved immutable composite profile version, semantic
version, and content hash. `CandidateEvidenceProfileVersion` contains capabilities and experience
supported by approved facts. `SearchPreferenceVersion` separately contains user-authored target
locations, remote/on-site preferences, contract types, compensation floor, seniority boundaries,
exclusions, and source preferences. `CandidateProfileVersion` binds exact evidence and preference
versions. The initial provider maps `config/candidate_profile.yml` into these parts; a
stored-profile provider loads approved versions. Future providers may load other profiles without
changing scoring code.
Skill aliases remain versioned profile or ruleset data initially. A `SkillResolver` seam normalizes
terms for later taxonomies without requiring a global skill table in this release.

Each finding records only dependencies it consumes. Parsing depends on posting and parser versions;
resume structure depends on a resume extraction. Fit, risk, recommendation, and alignment findings
also record the exact evidence, preference, and ruleset versions they use. All postings are stored
even when they fail a hard preference; exclusions affect recommendation and queue placement, not
evidence retention. `huntress analysis replay --profile PROFILE` rescreens existing immutable
snapshots without refetching them and appends new findings rather than overwriting history.

The default queue sorts by actionable recommendation, then lower risk, fit score descending,
posting date descending, first-seen time descending, and stable lead ID. Hard-excluded postings
remain available under `jobs list --recommendation skip` but do not appear in the default review
queue.

### 5.6 Candidate documents and application drafts

`DocumentExtractor` implementations import bounded, user-selected UTF-8 text, DOCX, and text-based
PDF files. They return text and structural blocks with page, paragraph, or line locators; extraction
warnings; and an extractor version. MIME and content signatures are validated. Encrypted,
malformed, oversized, or image-only documents fail with typed errors; OCR is deferred.

Each immutable `ResumeAsset` records file identity and an optional user-controlled file reference.
Every extraction creates a `ResumeExtractionVersion` containing the extractor key/version,
warnings, structural metadata, and bounded professional evidence blocks with locators and hashes.
This restricted local record keeps evidence reviewable if the original moves, without copying the
whole file. Extraction proposes `CandidateFact` records with exact evidence locators and confidence;
append-only `CandidateFactReview` records approval or rejection. A current-state projection supports
the UI. `CandidateEvidenceProfileVersion` is compiled only from approved facts and explicit
user-authored capability facts; `CandidateProfile` holds current approved version pointers.

`ResumeStructureAnalyzer` deterministically reports extraction quality, recognizable headings,
chronology, contact visibility, and table/header/footer risks. `JobAlignmentAnalyzer` separately
scores explained overlap between approved candidate evidence and one job snapshot, reports matched
and missing terms, and guards against keyword stuffing. This alignment score is distinct from job
fit. AI may add commentary but cannot set either numeric score.

`DocumentTemplate` provides a stable template key and current-version pointer;
`DocumentTemplateVersion` stores immutable layout and rendering rules. A `ResumeVariant` stores the
targeting strategy, while `GeneratedArtifactVersion` binds immutable rendered output in the managed
owner-only artifact store to the job snapshot, candidate-profile hash, template hash, ruleset, and
optional model/prompt identity. Every
substantive statement has a `ClaimManifest` entry referencing approved `CandidateFact` IDs.
`MaterialReview` records append-only review decisions separately from artifact content. Job
requirements never become candidate claims; missing evidence becomes a visible gap. A deterministic
template-only path works without an AI provider, and every artifact remains a draft until reviewed.
After user review, the layout and section choices extracted from an imported resume may seed a new
template version; candidate facts remain separate from presentation rules.

### 5.7 Search and vector indexes

`SearchIndex` defines indexing, removal, search, health, and rebuild operations. SQLite FTS5 is the
default implementation and is always derived from persisted snapshots and findings. If FTS5 is
unavailable, the CLI reports degraded capability and uses bounded `LIKE` search.

A future `VectorIndex` adapter may store embeddings in SQLite, a vector extension, or an external
database. Embeddings remain rebuildable derived data keyed by stable snapshot/finding hashes; they
never become the source of truth. No vector dependency ships in the first release.

### 5.8 Events and webhooks

Services publish typed internal domain events after committed state changes. `EventSink` adapters
may write audit records, local files, or future webhooks. Webhook delivery is deferred and disabled
by default. A future sink requires a destination and field allowlist, HTTPS by default, signed and
timestamped schema-versioned events, bounded retries, replay protection, and redirect/DNS
revalidation. Raw resumes, candidate PII, recruiter contacts, secrets, and full posting bodies are
never webhook fields.

## 6. Persistence Model

The schema is additive. `JobLead` remains the terminal-facing current projection during migration.

### Source and scan tables

- `SourceCandidate`: canonical domain and jobs URL, display name, categories, geography, detected
  access methods, confidence, policy state, approval state, and first/last seen times.
- `SourceCatalogObservation`: append-only catalog provider/version/query, evidence URL, sanitized
  payload hash, retrieval metadata, and link to a candidate.
- `CatalogRun` and `CatalogCheckpoint`: provider/query-scoped status, counts, errors, durable opaque
  cursor, and before/after cursor metadata for resumable catalog discovery.
- `SourceDefinition`: adapter kind, display name, credibility tier, source URL, policy/terms URL,
  enabled state, non-secret configuration, retained-field rules, and review timestamps.
- `SourceSubscription`: one source definition may own many independently named subscriptions, each
  with its own query, filters, cadence, timezone, next run, AI policy, and enabled state.
- `SourceCheckpoint`: subscription-scoped opaque cursor, ETag/Last-Modified values, and next
  eligible request time.
- `SchedulerLease`: lease name, owner token, acquired time, expiry, and fencing generation.
- `ScanInvocation`: one CLI or scheduler request, its selected subscriptions, aggregate outcome, and
  stable output identity.
- `ScanRun`: exactly one subscription attempt, trigger, status, timestamps, adapter/config versions,
  before/after cursors, counts, and summarized errors.
- `ScanObservation`: every new, unchanged, changed, blocked, thin, malformed, or failed item seen
  during a run.

### Posting and analysis tables

- `SourcePosting`: stable source identity, canonical URL, first/last seen, availability state
  (`open`, `closed`, or `unknown`), status evidence, and optional link to a logical lead. `closed`
  means no longer advertised or accepting applications, not necessarily filled.
- `PostingSnapshot`: append-only redacted and normalized text, sanitized payload JSON, original and
  stored content hashes, retrieval metadata, posted/closing dates, and fetch time.
- `AnalysisFinding`: append-only producer/version/input/config/schema identity and JSON payload,
  optionally superseding an earlier finding.
- `AnalysisFindingInput`: ordered typed subject/config references and content hashes consumed by a
  finding; their canonical manifest hash participates in finding identity.
- `RulesetVersion`: immutable ruleset key, exact validated content, semantic/schema versions, and
  content hash.
- `JobLead`: current workflow state and current projections, augmented with current snapshot,
  canonical identity, first/last seen, and explicit merge linkage.
- `RecruiterContact`, `ContactObservation`, and `JobContactLink`: optional contact details,
  field-level provenance, first/last seen times, relationship, confidence, and verification state.
  Contacts may be user supplied or explicitly present in an approved posting source; they never
  establish posting identity or authorize profile scraping or automated outreach.

### Candidate and application tables

- `CandidateIdentity`: protected user-selected name and contact fields. The initial release has one
  local candidate; the schema retains an explicit owner ID for future multi-profile support.
- `ResumeAsset`: immutable import metadata, content hash, media type, size, original filename,
  import time, and optional user-controlled file reference. The original file is not copied by
  default.
- `ResumeExtractionVersion`: immutable extractor key/version, bounded evidence blocks, structure,
  locators, hashes, and warnings for one asset extraction.
- `CandidateFact`: normalized professional fact, exact source locator and excerpt hash, confidence,
  and current review projection. Every resume-derived fact is sensitive personal data; identity and
  contact PII are stored separately but receive the same privacy controls.
- `CandidateFactReview`: append-only approval or rejection decision, reviewer, time, and reason.
- `CandidateProfile`, `CandidateEvidenceProfileVersion`, `SearchPreferenceVersion`, and
  `CandidateProfileVersion`: stable ownership/current pointers plus immutable, separately sourced
  evidence, preference, and composite versions with schema/content hashes and contributing fact IDs.
- `DocumentTemplate` and `DocumentTemplateVersion`: stable template key/current pointer plus
  immutable resume or cover-letter layout, rendering rules, kind, versions, and content hash.
- `GeneratedArtifactVersion`: immutable output linked to the exact posting snapshot, candidate
  profile, template, ruleset, generation finding, managed artifact URI, and output hash.
- `ClaimManifest`: substantive artifact statement, approved evidence references, and validation
  status. Unsupported claims prevent a draft from becoming review-ready.
- `MaterialReview`: append-only artifact review decision, reviewer, timestamp, and reason.
- `ApplicationRecord` and `ApplicationEvent`: canonical user-maintained application attempt and its
  append-only state timeline, exact artifact links, follow-up dates, and notes. A lead may have zero
  or more attempts. They record actions but never perform them.
- `OutboxEvent`: event ID, schema version, aggregate references and hashes, allowlist class,
  sanitized payload, delivery state, attempts, and timestamps. It commits atomically with domain
  state even while webhook delivery is deferred.

Typed columns hold fields used for filters and sorting. JSON holds sanitized source-specific
payloads and explanation-rich findings. An FTS5 virtual table indexes title, company, description,
location text, and normalized job skills and can be rebuilt entirely from canonical data. Numeric
salary ranges remain typed filter columns. Candidate PII and recruiter contacts are never indexed.

`ApplicationRecord` becomes canonical for application state. Legacy `JobLead` status/date fields
remain dual-write projections for one release. Existing `ApplicationPacketRow` records are
backfilled as generated artifact versions and retained as compatibility projections during the
same window.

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

`ScanService.run(subscription_ids, trigger)` performs the shared manual/scheduled path:

1. Create one `ScanInvocation`, then create one running `ScanRun` per selected subscription.
2. For each run, load source policy, subscription, checkpoint, and request budget.
3. Validate configuration and request a page using the last durable opaque cursor.
4. For each valid item, commit source identity, immutable snapshot, observation, findings, current
   lead projection, audit events, and outbox events through one `PostingUnitOfWork`.
5. Quarantine malformed items as failed observations and continue the page.
6. After every item in the page is durable, commit its next cursor and request the next page.
7. Stop at exhaustion, cancellation, 20 pages, 1,000 observed items, or five minutes—whichever
   occurs first—and record the limiting reason.
8. Finish each run with counts, partial failures, and next eligible time, then summarize the
   invocation.

Transactions are short and per posting; a network scan does not hold a database transaction open.
Replaying a page is safe because identities, snapshot hashes, and finding analysis keys are
idempotent. A page-level failure leaves the prior cursor unchanged. A crash during a page therefore
replays that page, while already committed items become unchanged observations rather than
duplicates. Cancellation records a cancelled or partial run and preserves the last page cursor
whose items all committed.

Catalog discovery is a separate workflow. `CatalogService.discover()` appends candidates and
observations, while `catalog approve` records the policy decision and creates or links a disabled
source definition. A catalog result can never invoke `ScanService` or enable a subscription.
Provider/query checkpoints advance only after a catalog page is durable. Repeated or interrupted
discovery is idempotent by provider ID or normalized domain-plus-board identity, records partial
runs, and appends new observations without duplicating candidates.

`CandidateImportUnitOfWork` commits an asset, extraction version, proposed facts, audit records, and
outbox events together; asset-plus-extractor identity makes replay idempotent. Material generation
first stages owner-only content in a managed, content-addressed artifact store, validates its claim
manifest, then commits the artifact record and atomic final path. Failures remove staged files;
startup recovery quarantines orphan or hash-mismatched files so no partial artifact becomes
reviewable. Profile compilation, material review, and application transitions each use their own
short transaction and append audit history.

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
- `huntress catalog discover|list|show|approve|reject|retire`
- `huntress sources list|add|enable|disable|test`
- `huntress subscriptions list|add|edit|enable|disable|test`
- `huntress scan run [--subscription ID|--source ID|--all]`
- `huntress scan due`
- `huntress scan history|show`
- `huntress jobs list|show|score|status|search`
- `huntress review`
- `huntress resumes import|list|show|validate|review`
- `huntress profile build|show|history`
- `huntress templates list|show|derive`
- `huntress resume analyze|draft`
- `huntress cover-letter draft`
- `huntress materials list|show|review|approve|reject|export`
- `huntress applications list|show|status`
- `huntress packet build`
- `huntress followups --due`
- `huntress schedule install|show|test|remove`
- `huntress analysis run|replay|history`
- `huntress privacy delete candidate|contact`
- `huntress demo reset|seed-resume`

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

The demo scan creates one invocation and subscription run, three source postings and snapshots,
three deterministic finding sets, and three leads graded A, B, and D. Re-running it creates a new
successful invocation/run with unchanged observations and no additional leads or snapshots. The
guided review selects the A-grade lead, displays its provenance and score breakdown, changes it to
`reviewed`, and can build a draft packet without network access.

The candidate-material walkthrough is also fully offline:

```bash
huntress demo seed-resume
huntress resumes review --latest
huntress profile build --latest-approved
huntress resume analyze --job demo-a
huntress resume draft --job demo-a --template default
huntress cover-letter draft --job demo-a --template default
huntress materials review --latest
```

The seed is clearly labeled synthetic demo evidence. Review screens expose extracted fact locators,
alignment components, missing requirements, and each generated claim's evidence. The final screen
can approve or reject the draft but cannot submit an application or send a message.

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

`analysis run` selects evidence subjects and producers explicitly. `analysis replay` recomputes
findings after a consumed input or dependency changes without refetching source data. Each producer
declares its typed inputs and relevant configuration dependencies. An analysis key hashes their
canonical input manifest, producer/version, output schema, and only the profile, preference,
ruleset, model, or prompt versions actually consumed. The same key is idempotent; any meaningful
consumed dependency change produces a new append-only finding.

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

- Resume import is local and user initiated. The original is not copied by default; import stores
  its hash, bounded metadata, restricted professional evidence blocks, locators, and proposed facts.
- Extracted facts become active only after review. All candidate facts are sensitive personal data.
  Candidate identity/contact fields are stored separately, and both classes are excluded from logs,
  audit metadata, FTS/vector indexes, analytics exports, and events. AI-backed document work
  requires per-operation opt-in and a disclosed preview of the exact selected fields.
- No posting or resume bodies appear in logs, webhook payloads, or audit metadata.
- The local database and artifact directories use restrictive permissions where supported.
- Redacted job snapshots and non-candidate findings are retained by default because provenance is a
  core feature. Candidate/contact retention is separately visible and user controlled.
- Whole listing pages are not retained. Stored job snapshots contain the individual redacted posting
  text, sanitized source payload, hashes, and retrieval metadata. An exact raw copy requires
  explicit opt-in to a restricted sensitive-artifact store and is never indexed or exported.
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
- Evidence immutability prevents silent rewriting; it does not override privacy deletion.
  `privacy delete` removes selected candidate/contact bodies, evidence blocks, file references,
  derived indexes, and managed artifacts; invalidates dependent profiles and drafts; and retains
  only non-identifying hashes and tombstone audit records. Backup, external-AI, and future vector
  retention domains are disclosed separately because local deletion cannot recall their copies.
- Analytics and bulk exports never contain candidate or recruiter PII. A reviewed application-
  material export may include only candidate identity/contact fields selected in its disclosed
  preview, is written with owner-only permissions, and remains excluded from events and webhooks.
- Disabling or removing a connector never cascades into deletion of existing evidence.

## 14. Testing Strategy

- A shared connector contract suite validates identity, pagination, checkpointing, attribution,
  rate-limit behavior, and typed failures.
- A catalog-provider contract suite proves candidates never auto-create enabled subscriptions and
  that stale or missing policy reviews block source enablement. It also covers cursor recovery,
  partial-run visibility, canonical-domain dedupe, and idempotent rediscovery observations.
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
  fields, and protected PII do not enter job snapshots, logs, analytics exports, audit records, or
  event sinks.
- Equivalent TXT, DOCX, and text-bearing PDF fixtures test extraction, locators, idempotent imports,
  and schema-valid profiles. Encrypted, malformed, oversized, image-only, and archive-bomb fixtures
  fail safely without logging their contents.
- Claim-validation tests prove job requirements cannot become candidate claims, unsupported skills
  block review-ready drafts, and AI output cannot alter deterministic fit or alignment scores.
- Golden alignment fixtures prove repeated unsupported keywords cannot raise alignment, while each
  supported skill contributes through a traceable, versioned score component.
- Candidate and material failure injection proves imports, extraction versions, facts, profiles,
  claim manifests, managed artifacts, review records, and outbox rows never become partially
  visible. Moving the original resume does not break evidence review; deleting candidate/contact
  data removes derived indexes and artifacts while retaining only PII-free tombstones.

## 15. Delivery Boundaries

Implementation planning should divide the design into independently reviewable milestones:

1. Alembic bootstrap plus the thin vertical slice: minimal additive schema, demo connector, scan
   service, deterministic findings, Typer/Rich review, status change, and the offline smoke path.
2. Legacy backfill, unit-of-work repositories, compatibility projections, and database hardening.
3. Complete extension protocols, registries, candidate profiles, persisted rulesets, and replay.
4. Production scan orchestration, pagination, provenance, findings, and failure isolation.
5. Greenhouse, Lever, Ashby, and generic RSS connectors.
6. Resume extractors, candidate-fact review, and stored profile versions.
7. Deterministic resume structure and job-alignment analysis.
8. Resume and cover-letter templates, evidence manifests, and reviewable drafts.
9. Source-catalog discovery, policy review, and candidate promotion.
10. Scheduling and operational health commands.
11. FTS5 search and analysis export.

Vector indexes, external skill packages, arbitrary board crawling, OCR, automated contact
discovery, ATS-vendor emulation, dynamic third-party plugins, webhook delivery, Adzuna, and a
Textual dashboard remain explicit expansion points rather than hidden requirements of the first
release.

## 16. Acceptance Criteria

- A user can run an offline demo scan and explore the complete recruiter workflow.
- The exact demo smoke path creates the specified records, supports review and a status change, and
  is idempotent on its second scan.
- A user can configure, test, enable, disable, manually scan, and schedule supported sources.
- A scheduled scan never prompts and records a durable run result.
- Each discovered posting retains source identity, attribution, snapshots, and observations.
- New or changed postings are deterministically parsed, scored, and queued with explanations.
- Findings record the candidate-profile and ruleset hashes; changing either can rescreen stored
  snapshots without refetching or overwriting history. Findings omit dependencies they did not
  consume, so a preference change does not invalidate posting-only parsing.
- Repeated scans are idempotent; content-only or uncertain cross-source duplicates require human
  confirmation.
- Every deterministic or AI finding records producer, input, rules/config, schema, and model/prompt
  identity where applicable.
- Source failures are isolated and visible as partial runs.
- The recruiter queue supports human review, status changes, packet generation, and follow-ups.
- No command submits applications, bypasses source controls, or sends recruiter messages.
- New connectors, rulesets, analysis skills, search/vector indexes, and event sinks can be added
  through their contracts without changes to pure parsing/scoring modules.
- Failure injection proves each posting's evidence, findings, projection, audit, and outbox state
  commits atomically or not at all.
- Catalog discovery is idempotent by provider ID or normalized domain-plus-board identity, resumes
  from its last durable page, retains failed or partial runs, and appends observations without
  duplicating candidates.
- The documented offline candidate-material walkthrough supports fact review, profile compilation,
  alignment inspection, resume and cover-letter drafting, claim inspection, and approval/rejection.
- Equivalent UTF-8 text, DOCX, and text-bearing PDF resumes produce schema-valid profile drafts with
  traceable evidence locators; re-importing the same asset is idempotent.
- Resume facts require review before entering an approved profile. Encrypted, malformed, oversized,
  or image-only inputs fail with typed errors and do not leak content.
- Deterministic template-only resume and cover-letter drafts work without an AI provider; every
  factual claim references approved candidate evidence, and missing evidence is shown as a gap.
- Resume structure and job-alignment scores are reproducible, component-explained, and separate
  from job fit; unsupported keyword repetition cannot increase alignment, and AI can add
  qualitative suggestions but cannot change numeric scores.
- A discovered board stays disabled until its access method, identity, attribution, retention, and
  policy basis are explicitly reviewed and approved.
- Application materials remain drafts. A user may explicitly export a reviewed local file, but the
  application never submits it or sends a recruiter message.
