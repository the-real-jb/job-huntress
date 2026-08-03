"""Prompt builders for the optional LLM enhancement layer.

Every prompt here is advisory text for human review -- none of it ever
sends outbound messages (email, job-board submissions, etc.), and none of
it computes or overrides `total_score`/`grade`. Those stay owned by the
deterministic rules engine in `app.scoring`; the model is explicitly told
not to touch them. Every prompt also forbids fabricating experience,
certifications, or credentials the candidate profile does not state.
"""

from app.domain.job import ParsedJob
from app.domain.scoring import FitResult

CANDIDATE_PROFILE = """\
- Senior SDET / QA automation engineer
- Fintech testing background
- API, UI, E2E, regression, and integration testing
- CI/CD and observability experience
- Interested in AI quality, LLM evaluation, RAG testing, AI governance, AI security, agentic AI testing
- Target compensation: $40/hr or higher
- Target locations: remote U.S., Greenville/Spartanburg, Charlotte/Fort Mill, Atlanta/Alpharetta
- Preferred work type: contract, consulting, W2 contract, 1099, contract-to-hire"""


def enhancement_prompt(job: ParsedJob, fit: FitResult, variant_name: str) -> str:
    return f"""\
You are advising a candidate on a job opportunity. The fit score has already been computed by a
deterministic rules engine. Do not assign or second-guess the score.

Candidate profile:
{CANDIDATE_PROFILE}

Role title: {job.role_title or "unknown"}
Company: {job.company or "unknown"}
Computed fit score: {fit.total}/100 (grade {fit.grade.value})
Recommended resume variant: {variant_name}

Job posting:
{job.description_clean[:6000]}

Provide a summary, suggested positioning, a recruiter pitch angle, the strongest matches, and the
weak points. Do not fabricate experience, certifications, or credentials the candidate profile does
not state. Use only overlap that is genuinely present."""


def recruiter_message_prompt(job: ParsedJob, top_matches: list[str]) -> str:
    return f"""\
Write a concise recruiter message for this role.

Constraints:
- 120 words or less
- Direct and professional
- No exaggerated claims
- Do not fabricate experience
- Emphasize only relevant overlap
- Mention contract availability if appropriate
- Include a clear call to discuss fit

Role: {job.role_title or "the role"} at {job.company or "the company"}
Strongest overlap: {", ".join(top_matches) or "general QA automation"}

Candidate positioning:
Senior SDET and automation engineer focused on GenAI quality gates, LLM evaluation,
API/integration testing, AI governance evidence, and production observability for enterprise
AI systems."""


def cover_letter_prompt(job: ParsedJob, variant_summary: str) -> str:
    return f"""\
Write a short cover letter for this job.

Constraints:
- 250 words or less
- No generic fluff
- Emphasize practical delivery experience
- Tie QA automation to AI reliability, governance, and production readiness
- Do not fabricate ML research experience
- Appropriate for a contract or consulting role

Role: {job.role_title or "the role"} at {job.company or "the company"}
Candidate positioning: {variant_summary}

Job posting:
{job.description_clean[:4000]}"""
