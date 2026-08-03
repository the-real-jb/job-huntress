from pydantic import BaseModel, Field

from app.domain.enums import Grade, Recommendation, RiskLevel


class ComponentScore(BaseModel):
    name: str
    awarded: int
    possible: int
    reason: str
    matched_terms: list[str] = Field(default_factory=list)


class FitResult(BaseModel):
    total: int
    grade: Grade
    components: list[ComponentScore]


class RedFlagResult(BaseModel):
    red_flags: list[str] = Field(default_factory=list)
    risk_level: RiskLevel = RiskLevel.LOW
    recommendation: Recommendation = Recommendation.APPLY
