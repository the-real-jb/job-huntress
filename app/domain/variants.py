from pydantic import BaseModel, ConfigDict, Field


class ResumeVariant(BaseModel):
    # Loaded once and cached (see app.documents.resume_variant_selector.load_variants)
    # and shared across every caller for the process lifetime, so it must be
    # frozen -- the same fix ScoringRules already applies for the same reason:
    # a mutable cached config is one in-place edit away from corrupting every
    # other caller's view of it.
    model_config = ConfigDict(frozen=True)

    id: str
    name: str
    target_roles: list[str] = Field(default_factory=list)
    summary: str
    skill_emphasis: list[str] = Field(default_factory=list)
    bullet_priority_rules: list[str] = Field(default_factory=list)
    file_path: str | None = None


class VariantChoice(BaseModel):
    variant_id: str
    variant_name: str
    rationale: str
    runner_up: str | None = None


class LLMEnhancement(BaseModel):
    summary: str | None = None
    suggested_positioning: str | None = None
    recruiter_pitch_angle: str | None = None
    strongest_matches: list[str] = Field(default_factory=list)
    weak_points: list[str] = Field(default_factory=list)
