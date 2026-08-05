"""Company Recon

Uses an LLM to assemble what it can honestly offer about a target
company -- general knowledge from training data, clearly labelled as
such -- plus a checklist of the specific things the candidate should go
verify themselves.

`complete_structured` gives the model no tools and no web access. A
schema that asked it to assert financial outlook, cashflow risk, social
sentiment, or a health rating would just be asking it to confabulate
those facts from stale training data and present them as if researched
-- about a real employer, in a document meant to inform a real
decision. So those fields are optional here: the model may populate
them from genuine general knowledge (each carries its own `basis` so a
reader can see it was recall, not research), or leave them null when it
doesn't know. The one field that is *not* optional is
`information_needed` -- the list of things a human should actually look
up. That list is the feature: it turns a fabrication surface into a
research checklist.

Same degradation pattern as `app.documents.jd_parser`: `LLMUnavailable`
is caught and `None` is returned rather than propagated, since this is
an enrichment step the core loop must not depend on. As in that module,
`LLMNotConfigured` (no key -- expected, silent) is distinguished from
`LLMFailed` (a configured key that failed outright), and only the latter
is logged at WARNING.
"""

import logging

from pydantic import BaseModel, Field

from app.documents.templates import TEMPLATE_ENV
from app.llm.provider import LLMNotConfigured, LLMProvider, LLMUnavailable

logger = logging.getLogger(__name__)


class FinancialOutlook(BaseModel):
    status: str
    summary: str
    basis: str


class CashflowRiskHeatmap(BaseModel):
    risk_level: str
    analysis: str
    basis: str


class SocialMediaPresence(BaseModel):
    platforms_active: list[str]
    sentiment_and_engagement: str
    basis: str


class CompanyHealthAssessment(BaseModel):
    rating: str
    justification: str
    basis: str


class CompanyReconOutput(BaseModel):
    mission_and_value_prop: str | None
    mission_and_value_prop_basis: str
    culture_and_environment: str
    culture_and_environment_basis: str
    financial_outlook: FinancialOutlook | None = None
    cashflow_risk_heatmap: CashflowRiskHeatmap | None = None
    social_media_presence: SocialMediaPresence | None = None
    pressing_business_context: list[str] = Field(default_factory=list)
    company_health_assessment: CompanyHealthAssessment | None = None
    information_needed: list[str]


def run_company_recon(
    company_name: str, role_title: str, provider: LLMProvider
) -> CompanyReconOutput | None:
    """Assembles what the LLM can honestly offer about a company from
    general knowledge, plus a checklist of what the candidate should
    verify themselves.

    Returns `None` when no LLM is configured or the call otherwise
    fails -- callers must treat this as "recon unavailable", not as an
    error, and continue without it.
    """
    template = TEMPLATE_ENV.get_template("company_recon_prompt.md")
    prompt = template.render(COMPANY_NAME=company_name, ROLE_TITLE=role_title)

    try:
        return provider.complete_structured(prompt, CompanyReconOutput)
    except LLMNotConfigured:
        return None
    except LLMUnavailable as exc:
        logger.warning("Company recon unavailable: %s", exc)
        return None
