"""Immutable results from deterministic posting analysis."""

from pydantic import BaseModel, ConfigDict, JsonValue

from app.domain.job import ParsedJob
from app.domain.scoring import FitResult, RedFlagResult
from app.domain.variants import VariantChoice
from app.tracker.models import JobLead


class FindingDraft(BaseModel):
    """A versioned, persistence-ready output from one analysis stage."""

    model_config = ConfigDict(frozen=True)

    kind: str
    producer_key: str
    producer_version: str
    output_schema_version: str = "1"
    config_hash: str | None = None
    payload: dict[str, JsonValue]


class AnalyzedPosting(BaseModel):
    """The complete deterministic result for one raw job posting."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    parsed_job: ParsedJob
    fit: FitResult
    risk: RedFlagResult
    variant: VariantChoice
    lead: JobLead
    findings: tuple[FindingDraft, ...]
