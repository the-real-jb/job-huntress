# Engineering Portfolio Modernization — Project #4

**Authoritative GitHub Project:** https://github.com/users/the-real-jb/projects/4/views/1  
**Owner:** the-real-jb  
**Planning epic:** https://github.com/the-real-jb/job-huntress/issues/5

## Mission and guardrails

Make the software engineering portfolio recruiter-ready, using verifiable evidence of testing, security, reliability, AI evaluation, and delivery. One cross-repository Project (#4) is the planning source of truth. GitHub repository issues remain the implementation source of truth. Pull requests and CI checks provide implementation evidence; a passing check alone does not mean a task is complete.

**Do not recreate Project #2 or move work back to it.** Migration was reconciled: all nine source issues exist in Project #4. Three preexisting `therealgametime` issues (#21–23) were retained. Project #2 may be archived only after field-value and view reconciliation.

## Actual field inventory (last user-provided CLI output)

Native/built-in fields: Title, Assignees, Status, Labels, Linked pull requests, Milestone, Repository, Reviewers, Parent issue, Sub-issues progress, Created, Updated, Closed.

Existing custom fields: Priority (single select), Size (single select), Estimate, Start date, Target date, Category (single select), Risk (single select), Approval (single select), Target Role (single select), Effort. `Evidence URL` was created successfully afterward.

**Sprint:** Native Iteration field creation must be done in GitHub's project UI; `gh project field-create` cannot create ITERATION. Check whether a `Sprint` iteration field has since been created before further setup.

Avoid creating duplicate `Target date`, `Size`, `Estimate`, or `Effort` fields. Prefer `Effort` as the planning estimate after confirming current assignments.

## Desired statuses

Backlog → Ready → In Progress → In Review → Verified → Done. Use Blocked for an exception requiring explicit resolution.

- **Ready:** scope, owner, acceptance criteria and approval requirements defined.
- **In Progress:** authorized implementation underway.
- **In Review:** patch or documentation submitted; tests and independent review pending.
- **Verified:** acceptance criteria demonstrably satisfied with CI/test links or other evidence.
- **Done:** human accepts outcomes and relevant case-study/docs updates.
- **Blocked:** dependency, permission, security, or failed prerequisite prevents progress.

Never automatically mark `Verified` or `Done` solely because a pull request merged or Actions passed.

## Initial backlog

| ID | Repository issue | Priority | Intended sprint | Stream |
|---|---|---|---|---|
| PORT-000 | [job-huntress#5](https://github.com/the-real-jb/job-huntress/issues/5) | P0 | 0 | Program tracking |
| PORT-001 | [job-huntress#2](https://github.com/the-real-jb/job-huntress/issues/2) | P0 | 0 | Security baseline |
| PORT-003 | [job-huntress#3](https://github.com/the-real-jb/job-huntress/issues/3) | P1 | 1 | CI quality |
| PORT-004 | [job-huntress#4](https://github.com/the-real-jb/job-huntress/issues/4) | P1 | 1 | Agent evaluation |
| PORT-005 | [therealgametime#99](https://github.com/the-real-jb/therealgametime/issues/99) | P0 | 0 | PR readiness/security |
| PORT-006 | [therealgametime#100](https://github.com/the-real-jb/therealgametime/issues/100) | P1 | 2 | Case study |
| PORT-007 | LLM_crypto_trader — Issues disabled; tracked in PORT-000 | P1 | 1 | CI and fixtures |
| PORT-008 | [jbresearchsolutions#20](https://github.com/the-real-jb/jbresearchsolutions/issues/20) | P0 | 0 | Public site security/QA |
| PORT-009 | [f150-obd-lab#2](https://github.com/the-real-jb/f150-obd-lab/issues/2) | P2 | 3 | Diagnostic demo |
| PORT-010 | [deep-ai-job-researcher#6](https://github.com/the-real-jb/deep-ai-job-researcher/issues/6) | P1 | 2 | CI and URL safety |

Supporting preexisting project items: `therealgametime` #21, #22, #23. Review and associate as supporting work; don't delete or convert to duplicates.

## Workflow automation, phased

1. **Read-only foundation:** scheduled + manually dispatched Action generates an artifact enumerating portfolio-labeled issues across the permitted repositories; identify missing issue metadata and links without modifying them. Requires no Project-write token.
2. **Project synchronization:** after explicit approval and GitHub App permission setup, synchronize issue additions / metadata with Project #4. Use idempotency and dry-run support. Never put access tokens into issues or logs.
3. **CI evidence collection:** collect checks and PR references; suggest transitions to In Review / Verified, but do not mark Done automatically.
4. **Human-governed agentic orchestration:** agent proposes issues and patches, an independent verifier checks outcomes, explicit human approval gates any repository changes, merge, deployment, visibility changes or secret operations.

## Delivery plan

- **Sprint 0** (baseline): verify field options, assign 3 P0 issues, run secret/dependency reviews, establish baseline CI and PR findings.
- **Sprint 1** (AI quality): Job Huntress CI, agent eval fixtures, Semantic Signal deterministic tests.
- **Sprint 2** (full stack): therealgametime merge readiness and case study; Deep AI Job Researcher security/CI.
- **Sprint 3** (portfolio): F150 simulation demo, sanitized case studies, tailored resume evidence.
- **Sprint 4+** (automation): project-sync bot, independent-verifier agent, dashboards and metrics.

## Acceptance and measures

For every project deliverable, capture source issue, PR/commit, test/CI evidence, independent review, approval record, and documented limitations. Measure issue-cycle time, CI pass rates, verified remediation rate, issue duplicates, and portfolio readiness. State measurement coverage, never invent metrics.

## Manual verification commands

```bash
gh project field-list 4 --owner the-real-jb
gh project item-list 4 --owner the-real-jb --limit 100 --format json
gh project view 4 --owner the-real-jb --web
```

Do not expose tokens in logs. The locally configured `GH_TOKEN`/`GITHUB_TOKEN` is not automatically available to ChatGPT's separate GitHub connector.
