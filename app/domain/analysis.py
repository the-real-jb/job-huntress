"""Deeply immutable artifacts returned by deterministic posting analysis."""

from __future__ import annotations

from datetime import date
from typing import Any, NoReturn, SupportsIndex, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from app.domain.enums import ApplicationStatus
from app.domain.job import Compensation, ExtractionNote, ParsedJob
from app.domain.scoring import ComponentScore, FitResult, RedFlagResult
from app.domain.variants import VariantChoice
from app.tracker.models import JobLead


class FrozenDict(dict[str, object]):
    """A JSON-compatible dictionary that rejects every mutating operation."""

    @staticmethod
    def _immutable() -> NoReturn:
        raise TypeError("analysis output is immutable")

    def __setitem__(self, key: str, value: object) -> NoReturn:
        self._immutable()

    def __delitem__(self, key: str) -> NoReturn:
        self._immutable()

    def clear(self) -> NoReturn:
        self._immutable()

    def pop(self, key: str, default: object = None) -> NoReturn:
        self._immutable()

    def popitem(self) -> NoReturn:
        self._immutable()

    def setdefault(self, key: str, default: object = None) -> NoReturn:
        self._immutable()

    def update(self, *args: object, **kwargs: object) -> NoReturn:
        self._immutable()

    def __ior__(self, other: object) -> FrozenDict:  # type: ignore[misc, override]
        self._immutable()


class FrozenList(list[object]):
    """A JSON-compatible list that rejects every mutating operation."""

    @staticmethod
    def _immutable() -> NoReturn:
        raise TypeError("analysis output is immutable")

    def __setitem__(self, index: object, value: object) -> NoReturn:
        self._immutable()

    def __delitem__(self, index: object) -> NoReturn:
        self._immutable()

    def __iadd__(self, value: object) -> FrozenList:  # type: ignore[misc]
        self._immutable()

    def __imul__(self, value: object) -> NoReturn:
        self._immutable()

    def append(self, value: object) -> NoReturn:
        self._immutable()

    def clear(self) -> NoReturn:
        self._immutable()

    def extend(self, values: object) -> NoReturn:
        self._immutable()

    def insert(self, index: SupportsIndex, value: object) -> NoReturn:
        self._immutable()

    def pop(self, index: SupportsIndex = -1) -> NoReturn:
        self._immutable()

    def remove(self, value: object) -> NoReturn:
        self._immutable()

    def reverse(self) -> NoReturn:
        self._immutable()

    def sort(self, *args: object, **kwargs: object) -> NoReturn:
        self._immutable()


def deep_freeze(value: object) -> object:
    """Recursively freeze JSON-shaped containers while retaining Pydantic support."""
    if isinstance(value, dict):
        return FrozenDict({key: deep_freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return FrozenList([deep_freeze(item) for item in value])
    if isinstance(value, tuple):
        return tuple(deep_freeze(item) for item in value)
    return value


class FrozenCompensation(Compensation):
    model_config = ConfigDict(frozen=True)


class FrozenExtractionNote(ExtractionNote):
    model_config = ConfigDict(frozen=True)


class FrozenParsedJob(ParsedJob):
    """A parsed job snapshot whose direct fields and nested data cannot change."""

    model_config = ConfigDict(frozen=True)

    def model_post_init(self, __context: object) -> None:
        object.__setattr__(
            self, "compensation", FrozenCompensation.model_validate(self.compensation.model_dump())
        )
        object.__setattr__(
            self,
            "matched_skills",
            cast(dict[str, list[str]], deep_freeze(self.matched_skills)),
        )
        object.__setattr__(
            self,
            "extraction_notes",
            cast(
                list[ExtractionNote],
                FrozenList(
                    [
                        FrozenExtractionNote.model_validate(note.model_dump())
                        for note in self.extraction_notes
                    ]
                ),
            ),
        )


class FrozenComponentScore(ComponentScore):
    model_config = ConfigDict(frozen=True)

    def model_post_init(self, __context: object) -> None:
        object.__setattr__(self, "matched_terms", cast(list[str], deep_freeze(self.matched_terms)))


class FrozenFitResult(FitResult):
    model_config = ConfigDict(frozen=True)

    def model_post_init(self, __context: object) -> None:
        object.__setattr__(
            self,
            "components",
            cast(
                list[ComponentScore],
                FrozenList(
                    [
                        FrozenComponentScore.model_validate(item.model_dump())
                        for item in self.components
                    ]
                ),
            ),
        )


class FrozenRedFlagResult(RedFlagResult):
    model_config = ConfigDict(frozen=True)

    def model_post_init(self, __context: object) -> None:
        object.__setattr__(self, "red_flags", cast(list[str], deep_freeze(self.red_flags)))


class FrozenVariantChoice(VariantChoice):
    model_config = ConfigDict(frozen=True)


class FindingDraft(BaseModel):
    """A versioned, deeply immutable output from one analysis stage."""

    model_config = ConfigDict(frozen=True)

    kind: str
    producer_key: str
    producer_version: str
    output_schema_version: str = "1"
    config_hash: str | None = None
    payload: dict[str, JsonValue]

    def model_post_init(self, __context: object) -> None:
        object.__setattr__(self, "payload", cast(dict[str, JsonValue], deep_freeze(self.payload)))


class JobLeadDraft(BaseModel):
    """An immutable lead projection that receives its database identity only on save."""

    model_config = ConfigDict(frozen=True)

    source: str
    source_url: str | None = None
    role_title: str | None = None
    company: str | None = None
    location: str | None = None
    remote_status: str | None = None
    contract_type: str | None = None
    compensation_text: str | None = None
    min_hourly_rate: float | None = None
    max_hourly_rate: float | None = None
    annual_salary_min: float | None = None
    annual_salary_max: float | None = None
    description_raw: str
    description_clean: str
    date_found: date
    date_posted: date | None = None
    date_applied: date | None = None
    follow_up_date: date | None = None
    status: ApplicationStatus = ApplicationStatus.NEW
    fit_score: int | None = None
    fit_grade: str | None = None
    resume_variant: str | None = None
    risk_level: str | None = None
    red_flags: list[str]
    matched_keywords: list[str]
    missing_keywords: list[str] = Field(default_factory=list)
    score_breakdown: list[dict[str, Any]]
    notes: str | None = None

    def model_post_init(self, __context: object) -> None:
        object.__setattr__(self, "red_flags", cast(list[str], deep_freeze(self.red_flags)))
        object.__setattr__(
            self, "matched_keywords", cast(list[str], deep_freeze(self.matched_keywords))
        )
        object.__setattr__(
            self, "missing_keywords", cast(list[str], deep_freeze(self.missing_keywords))
        )
        object.__setattr__(
            self,
            "score_breakdown",
            cast(list[dict[str, Any]], deep_freeze(self.score_breakdown)),
        )

    def to_job_lead(self) -> JobLead:
        """Materialize a regular persisted lead, assigning its random ID at this boundary."""
        return JobLead(**self.model_dump())


class AnalyzedPosting(BaseModel):
    """The complete, deeply immutable deterministic result for one raw job posting."""

    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    parsed_job: FrozenParsedJob
    fit: FrozenFitResult
    risk: FrozenRedFlagResult
    variant: FrozenVariantChoice
    lead: JobLeadDraft
    findings: tuple[FindingDraft, ...]
