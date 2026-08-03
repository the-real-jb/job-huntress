from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import Grade

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[2] / "config" / "scoring_rules.yml"


class GradeBand(BaseModel):
    model_config = ConfigDict(frozen=True)

    grade: Grade
    min: int
    action: str


class ScoringRules(BaseModel):
    model_config = ConfigDict(frozen=True)

    rate_floor: float
    weights: dict[str, int]
    grade_bands: list[GradeBand]
    target_locations: dict[str, list[str]]
    keywords: dict[str, list[str]]
    ai_direct_match: list[str] = Field(default_factory=list)
    ai_general_genai: list[str] = Field(default_factory=list)
    ai_general_ml: list[str] = Field(default_factory=list)


@lru_cache
def load_rules(path: Path | None = None) -> ScoringRules:
    target = path or DEFAULT_RULES_PATH
    data = yaml.safe_load(target.read_text())
    return ScoringRules.model_validate(data)
