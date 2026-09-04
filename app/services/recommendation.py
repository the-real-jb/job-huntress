"""One persisted grade/risk-to-recommendation rule for service consumers."""

from app.domain.enums import Grade, Recommendation, RiskLevel


def recommendation_for(risk_level: RiskLevel, grade: Grade) -> Recommendation:
    """Mirror deterministic red-flag recommendation logic from persisted values."""
    if risk_level is RiskLevel.HIGH:
        return Recommendation.SKIP
    if risk_level is RiskLevel.MEDIUM or grade in (Grade.C, Grade.D):
        return Recommendation.INVESTIGATE
    return Recommendation.APPLY
