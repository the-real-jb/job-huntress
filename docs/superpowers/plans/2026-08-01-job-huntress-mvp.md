# job-huntress MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Phase 1 core loop — paste or fetch a job posting, get a deterministic explainable fit score, a recommended resume variant, and an exported application packet, all persisted in SQLite and driven from a CLI.

**Architecture:** Four layers with one-directional dependencies: CLI → services → (ingest, parsing, scoring, documents, tracker) → (llm, db, security). `parsing/` and `scoring/` are pure functions with no I/O, no network, and no LLM — text in, Pydantic out. The LLM is an optional enhancement layer between scoring and packet assembly; removing it degrades output quality but never breaks the loop.

**Tech Stack:** Python 3.11+, Pydantic v2, pydantic-settings, SQLModel, Jinja2, trafilatura, anthropic SDK, argparse, pytest, pytest-cov, ruff, mypy.

**Spec:** `docs/superpowers/specs/2026-08-01-job-huntress-mvp-design.md`

## Global Constraints

Every task's requirements implicitly include this section.

- Python 3.11+ — use modern union syntax (`str | None`), never `Optional`.
- **No auto-submit.** No code path may submit an application, send an email, or POST to a job board. Ever.
- **No fabrication.** Generated text may only restate facts present in the resume variant config or the job posting.
- **The core loop must run with no API key set.** Parsing, scoring, variant selection, and packet export never require network access.
- `parsing/` and `scoring/` modules must not import from `llm/`, `tracker/`, or `ingest/`. Enforced by a test in Task 8.
- All unit tests are hermetic — no network, no filesystem writes outside `tmp_path`, no mocks of our own code.
- `ruff check` and `mypy --strict app/` must pass before every commit.
- Missing data is priced, never raised: absent compensation scores 5 points, unclear work type scores 5 points.
- Line length 100. Double quotes. Enforced by ruff.

## Parallelization Map

Tasks within a wave are independent and can be dispatched concurrently.

| Wave | Tasks | Notes |
|---|---|---|
| A | 1 | Blocking. Everything depends on the scaffold. |
| B | 2, 3 | Domain models and scoring-rules data. |
| C | 4, 5, 6, 7, 12, 14 | Four parsers + tracker + security. Fully independent. |
| D | 8, 9, 11, 13, 15 | Orchestrator, scorer, variants, status, LLM. |
| E | 10, 16, 17 | Red flags, templates, packet. |
| F | 18, 19 | Ingest paths. |
| G | 20, 21 | Services, CLI. |
| H | 22, 23 | Fixtures, integration, README. |

---

### Task 1: Project Scaffold, Settings, and Test Harness

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.env.example`, `README.md` (stub)
- Create: `app/__init__.py`, `app/config/__init__.py`, `app/config/settings.py`
- Test: `tests/__init__.py`, `tests/conftest.py`, `tests/unit/test_settings.py`

**Interfaces:**
- Consumes: nothing
- Produces: `app.config.settings.Settings` (pydantic-settings model), `app.config.settings.get_settings() -> Settings`. Fields: `anthropic_api_key: str | None`, `openai_api_key: str | None`, `llm_provider: str = "anthropic"`, `database_url: str = "sqlite:///data/job_huntress.db"`, `data_dir: Path = Path("data")`, `log_level: str = "INFO"`. Property `has_llm: bool`.

- [ ] **Step 1: Write `pyproject.toml`**

```toml
[project]
name = "job-huntress"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = [
    "pydantic>=2.7",
    "pydantic-settings>=2.2",
    "sqlmodel>=0.0.22",
    "jinja2>=3.1",
    "trafilatura>=1.12",
    "pyyaml>=6.0",
    "anthropic>=0.40",
]

[project.optional-dependencies]
dev = ["pytest>=8.0", "pytest-cov>=5.0", "ruff>=0.6", "mypy>=1.11", "types-PyYAML"]

[build-system]
requires = ["hatchling"]
build-backend = "hatchling.build"

[tool.hatch.build.targets.wheel]
packages = ["app"]

[tool.ruff]
line-length = 100
[tool.ruff.lint]
select = ["E", "F", "I", "UP", "B", "SIM"]

[tool.mypy]
python_version = "3.11"
strict = true
plugins = []

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-q"
```

- [ ] **Step 2: Write `.gitignore` and `.env.example`**

`.gitignore`:
```
__pycache__/
*.py[cod]
.venv/
venv/
.env
*.db
.pytest_cache/
.mypy_cache/
.ruff_cache/
.coverage
htmlcov/
data/exports/
data/application_packets/
data/job_posts/
data/resumes/
!data/**/.gitkeep
```

`.env.example`:
```
# Optional. The core loop (parse, score, recommend, export) runs without these.
# They enable LLM-drafted summaries, positioning, and recruiter messages.
ANTHROPIC_API_KEY=
OPENAI_API_KEY=
LLM_PROVIDER=anthropic
DATABASE_URL=sqlite:///data/job_huntress.db
LOG_LEVEL=INFO
```

- [ ] **Step 3: Write the failing test**

`tests/unit/test_settings.py`:
```python
from app.config.settings import Settings


def test_settings_load_without_any_api_key():
    s = Settings(_env_file=None)
    assert s.anthropic_api_key is None
    assert s.has_llm is False
    assert s.llm_provider == "anthropic"


def test_settings_reports_llm_available_when_key_present():
    s = Settings(_env_file=None, anthropic_api_key="sk-test")
    assert s.has_llm is True
```

- [ ] **Step 4: Run test to verify it fails**

Run: `pytest tests/unit/test_settings.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.config.settings'`

- [ ] **Step 5: Implement `app/config/settings.py`**

```python
from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    anthropic_api_key: str | None = None
    openai_api_key: str | None = None
    llm_provider: str = "anthropic"
    database_url: str = "sqlite:///data/job_huntress.db"
    data_dir: Path = Path("data")
    log_level: str = "INFO"

    @property
    def has_llm(self) -> bool:
        if self.llm_provider == "anthropic":
            return self.anthropic_api_key is not None
        if self.llm_provider == "openai":
            return self.openai_api_key is not None
        return False


@lru_cache
def get_settings() -> Settings:
    return Settings()
```

- [ ] **Step 6: Write `tests/conftest.py`**

```python
import pytest

from app.config.settings import Settings


@pytest.fixture
def settings(tmp_path):
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path}/test.db",
        data_dir=tmp_path,
    )
```

- [ ] **Step 7: Run tests, ruff, and mypy**

Run: `pip install -e ".[dev]" && pytest -v && ruff check . && mypy --strict app/`
Expected: 2 passed, ruff clean, mypy clean.

- [ ] **Step 8: Commit**

```bash
git add pyproject.toml .gitignore .env.example app/ tests/
git commit -m "feat: project scaffold, settings, and test harness"
```

---

### Task 2: Domain Models and Enums

**Files:**
- Create: `app/domain/__init__.py`, `app/domain/enums.py`, `app/domain/job.py`, `app/domain/scoring.py`, `app/domain/variants.py`
- Test: `tests/unit/test_domain.py`

**Note:** The spec's §5 layout has no `domain/` package. It is added here deliberately: `ParsedJob` is consumed by `parsing/`, `scoring/`, and `documents/`, so it needs a home that does not create circular imports. This is the only deviation from the spec layout.

**Interfaces:**
- Consumes: nothing
- Produces: `ApplicationStatus`, `RemoteStatus`, `ContractType`, `Grade`, `RiskLevel`, `Recommendation` (all `str, Enum`); `ExtractionNote`, `RawSource`, `Compensation`, `ParsedJob`; `ComponentScore`, `FitResult`, `RedFlagResult`; `ResumeVariant`, `VariantChoice`, `LLMEnhancement`.

- [ ] **Step 1: Write the failing test**

`tests/unit/test_domain.py`:
```python
from app.domain.enums import ApplicationStatus, ContractType, Grade, RemoteStatus
from app.domain.job import Compensation, ParsedJob
from app.domain.scoring import ComponentScore, FitResult


def test_parsed_job_tolerates_all_unknown_fields():
    job = ParsedJob(description_raw="raw", description_clean="clean")
    assert job.role_title is None
    assert job.company is None
    assert job.remote_status is RemoteStatus.UNKNOWN
    assert job.contract_type is ContractType.UNKNOWN
    assert job.compensation == Compensation()
    assert job.matched_skills == {}
    assert job.extraction_notes == []


def test_fit_result_total_is_sum_of_components():
    components = [
        ComponentScore(name="work_type", awarded=20, possible=20, reason="w2 contract"),
        ComponentScore(name="location", awarded=15, possible=20, reason="onsite target city"),
    ]
    result = FitResult(total=35, grade=Grade.D, components=components)
    assert sum(c.awarded for c in result.components) == result.total


def test_status_values_match_spec():
    assert ApplicationStatus.APPLY_NOW.value == "apply_now"
    assert ApplicationStatus.FOLLOW_UP_DUE.value == "follow_up_due"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_domain.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.domain'`

- [ ] **Step 3: Implement `app/domain/enums.py`**

```python
from enum import Enum


class ApplicationStatus(str, Enum):
    NEW = "new"
    REVIEWED = "reviewed"
    APPLY_NOW = "apply_now"
    DRAFTED = "drafted"
    APPLIED = "applied"
    FOLLOW_UP_DUE = "follow_up_due"
    INTERVIEWING = "interviewing"
    REJECTED = "rejected"
    CLOSED = "closed"
    SKIP = "skip"


class RemoteStatus(str, Enum):
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"


class ContractType(str, Enum):
    W2_CONTRACT = "w2_contract"
    INDEPENDENT_1099 = "1099"
    CONTRACT_TO_HIRE = "contract_to_hire"
    CONSULTING = "consulting"
    STAFFING_PLACEMENT = "staffing_placement"
    FULL_TIME = "full_time"
    UNKNOWN = "unknown"


class Grade(str, Enum):
    A = "A"
    B = "B"
    C = "C"
    D = "D"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class Recommendation(str, Enum):
    APPLY = "apply"
    INVESTIGATE = "investigate"
    SKIP = "skip"
```

- [ ] **Step 4: Implement `app/domain/job.py`**

```python
from datetime import date, datetime

from pydantic import BaseModel, Field

from app.domain.enums import ContractType, RemoteStatus


class ExtractionNote(BaseModel):
    field: str
    reason: str


class RawSource(BaseModel):
    source: str
    source_url: str | None = None
    raw_text: str
    fetched_at: datetime = Field(default_factory=datetime.now)


class Compensation(BaseModel):
    text: str | None = None
    min_hourly: float | None = None
    max_hourly: float | None = None
    annual_min: float | None = None
    annual_max: float | None = None


class ParsedJob(BaseModel):
    role_title: str | None = None
    company: str | None = None
    location: str | None = None
    remote_status: RemoteStatus = RemoteStatus.UNKNOWN
    contract_type: ContractType = ContractType.UNKNOWN
    compensation: Compensation = Field(default_factory=Compensation)
    description_raw: str
    description_clean: str
    date_posted: date | None = None
    matched_skills: dict[str, list[str]] = Field(default_factory=dict)
    extraction_notes: list[ExtractionNote] = Field(default_factory=list)
```

- [ ] **Step 5: Implement `app/domain/scoring.py`**

```python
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
```

- [ ] **Step 6: Implement `app/domain/variants.py`**

```python
from pydantic import BaseModel, Field


class ResumeVariant(BaseModel):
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
```

- [ ] **Step 7: Run tests, ruff, mypy**

Run: `pytest tests/unit/test_domain.py -v && ruff check . && mypy --strict app/`
Expected: 3 passed, clean.

- [ ] **Step 8: Commit**

```bash
git add app/domain/ tests/unit/test_domain.py
git commit -m "feat: domain models and enums"
```

---

### Task 3: Scoring Rules Data File and Loader

**Files:**
- Create: `app/scoring/__init__.py`, `app/scoring/scoring_rules.py`, `config/scoring_rules.yml`
- Test: `tests/unit/test_scoring_rules.py`

**Interfaces:**
- Consumes: nothing
- Produces: `ScoringRules` (Pydantic model with `weights: dict[str, int]`, `keywords: dict[str, list[str]]`, `grade_bands: list[GradeBand]`, `target_locations: dict[str, list[str]]`, `rate_floor: float`), and `load_rules(path: Path | None = None) -> ScoringRules` defaulting to `config/scoring_rules.yml`.

**Why data, not code:** the spec requires tuning the scorer to be a config edit, not a refactor.

- [ ] **Step 1: Write `config/scoring_rules.yml`**

Keyword lists are transcribed verbatim from handoff-doc §9.

```yaml
rate_floor: 40.0

weights:
  work_type: 20
  location: 20
  compensation: 15
  qa_sdet: 15
  ai_llm: 20
  fintech_security: 10

grade_bands:
  - {grade: A, min: 85, action: "Apply now"}
  - {grade: B, min: 70, action: "Worth outreach"}
  - {grade: C, min: 55, action: "Monitor"}
  - {grade: D, min: 0,  action: "Skip"}

target_locations:
  tier_1:
    - charlotte
    - fort mill
    - greenville
    - spartanburg
  tier_2:
    - atlanta
    - alpharetta

keywords:
  qa_sdet:
    - playwright
    - cypress
    - selenium
    - api testing
    - postman
    - rest api
    - test automation
    - ci/cd
    - github actions
    - jenkins
    - regression testing
    - e2e testing
    - end-to-end testing
    - test strategy
    - quality gates
    - release readiness
    - test evidence
    - defect management
  ai_llm:
    - llm evaluation
    - rag
    - retrieval augmented generation
    - langchain
    - langgraph
    - llamaindex
    - promptfoo
    - deepeval
    - ragas
    - langsmith
    - llmops
    - mlops
    - agentic ai
    - multi-agent
    - prompt engineering
    - prompt injection
    - ai governance
    - responsible ai
    - model risk
    - ai observability
    - ai monitoring
    - hallucination
    - grounding
    - drift detection
    - safety assessment
  fintech_security:
    - financial services
    - banking
    - fintech
    - regulated
    - governance
    - risk
    - compliance
    - nist
    - owasp
    - iso
    - soc 2
    - audit evidence
    - observability
    - datadog
    - splunk
    - dynatrace
    - opentelemetry
    - api integration
    - microservices
    - security testing

# Terms that mark a posting as a *direct* target match rather than adjacent.
ai_direct_match:
  - llm evaluation
  - rag
  - prompt injection
  - ai governance
  - agentic ai
  - llmops
  - ai observability
  - model risk
  - hallucination
ai_general_genai:
  - generative ai
  - genai
  - large language model
  - prompt engineering
ai_general_ml:
  - machine learning
  - deep learning
  - data science
```

- [ ] **Step 2: Write the failing test**

`tests/unit/test_scoring_rules.py`:
```python
from app.scoring.scoring_rules import load_rules


def test_weights_sum_to_100():
    rules = load_rules()
    assert sum(rules.weights.values()) == 100


def test_keyword_categories_present_and_lowercase():
    rules = load_rules()
    assert {"qa_sdet", "ai_llm", "fintech_security"} <= set(rules.keywords)
    for terms in rules.keywords.values():
        assert all(t == t.lower() for t in terms)


def test_grade_bands_descend_and_cover_zero():
    rules = load_rules()
    mins = [b.min for b in rules.grade_bands]
    assert mins == sorted(mins, reverse=True)
    assert mins[-1] == 0
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/unit/test_scoring_rules.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.scoring'`

- [ ] **Step 4: Implement `app/scoring/scoring_rules.py`**

```python
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from app.domain.enums import Grade

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[2] / "config" / "scoring_rules.yml"


class GradeBand(BaseModel):
    grade: Grade
    min: int
    action: str


class ScoringRules(BaseModel):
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
```

- [ ] **Step 5: Run tests, ruff, mypy**

Run: `pytest tests/unit/test_scoring_rules.py -v && ruff check . && mypy --strict app/`
Expected: 3 passed, clean.

- [ ] **Step 6: Commit**

```bash
git add app/scoring/ config/scoring_rules.yml tests/unit/test_scoring_rules.py
git commit -m "feat: scoring rules config and loader"
```

---

### Task 4: Compensation Parser

**Files:**
- Create: `app/parsing/__init__.py`, `app/parsing/compensation_parser.py`
- Test: `tests/unit/test_compensation_parser.py`

**Interfaces:**
- Consumes: `app.domain.job.Compensation`
- Produces: `parse_compensation(text: str) -> Compensation`

- [ ] **Step 1: Write the failing test**

```python
import pytest

from app.parsing.compensation_parser import parse_compensation


@pytest.mark.parametrize(
    "text,expected_min,expected_max",
    [
        ("Pay: $65/hr", 65.0, 65.0),
        ("$55 - $70 per hour", 55.0, 70.0),
        ("Rate: $80.50/hour W2", 80.5, 80.5),
        ("Compensation: $45–$60/hr", 45.0, 60.0),
    ],
)
def test_parses_hourly_rates(text, expected_min, expected_max):
    comp = parse_compensation(text)
    assert comp.min_hourly == expected_min
    assert comp.max_hourly == expected_max


@pytest.mark.parametrize(
    "text,expected_min,expected_max",
    [
        ("Salary: $120,000 - $150,000 annually", 120000.0, 150000.0),
        ("$130,000 per year", 130000.0, 130000.0),
        ("Base: $95K-$115K", 95000.0, 115000.0),
    ],
)
def test_parses_annual_salaries(text, expected_min, expected_max):
    comp = parse_compensation(text)
    assert comp.annual_min == expected_min
    assert comp.annual_max == expected_max


def test_returns_empty_when_no_compensation_mentioned():
    comp = parse_compensation("We are looking for a great engineer to join our team.")
    assert comp.min_hourly is None
    assert comp.annual_min is None
    assert comp.text is None


def test_captures_matched_text_for_audit():
    comp = parse_compensation("The rate is $65/hr depending on experience.")
    assert comp.text is not None
    assert "65" in comp.text
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_compensation_parser.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/parsing/compensation_parser.py`**

`–` and `—` are en/em dashes — job posts use them for ranges, so the separator class must include them.

```python
import re

from app.domain.job import Compensation

_MONEY = r"\$\s*([\d,]+(?:\.\d+)?)\s*([kK])?"
_SEP = r"\s*(?:-|–|—|to)\s*"

_HOURLY = re.compile(
    rf"{_MONEY}(?:{_SEP}{_MONEY})?\s*(?:/|per\s+)?\s*(?:hr|hour|hourly)\b",
    re.IGNORECASE,
)
_ANNUAL = re.compile(
    rf"{_MONEY}(?:{_SEP}{_MONEY})?\s*(?:/|per\s+)?\s*(?:yr|year|annually|annual)?\b",
    re.IGNORECASE,
)


def _to_float(value: str | None, k_suffix: str | None) -> float | None:
    if value is None:
        return None
    amount = float(value.replace(",", ""))
    return amount * 1000 if k_suffix else amount


def parse_compensation(text: str) -> Compensation:
    hourly = _HOURLY.search(text)
    if hourly:
        low = _to_float(hourly.group(1), hourly.group(2))
        high = _to_float(hourly.group(3), hourly.group(4)) or low
        return Compensation(text=hourly.group(0).strip(), min_hourly=low, max_hourly=high)

    for match in _ANNUAL.finditer(text):
        low = _to_float(match.group(1), match.group(2))
        high = _to_float(match.group(3), match.group(4)) or low
        if low is not None and low >= 10000:
            return Compensation(text=match.group(0).strip(), annual_min=low, annual_max=high)

    return Compensation()
```

- [ ] **Step 4: Run tests**

Run: `pytest tests/unit/test_compensation_parser.py -v`
Expected: all PASS. If the `$95K-$115K` case fails, confirm the `[kK]` group is applied to both range endpoints.

- [ ] **Step 5: Run ruff and mypy, then commit**

```bash
ruff check . && mypy --strict app/
git add app/parsing/ tests/unit/test_compensation_parser.py
git commit -m "feat: compensation parser"
```

---

### Task 5: Location Parser and Remote-Status Classifier

**Files:**
- Create: `app/parsing/location_parser.py`, `app/parsing/remote_status_parser.py`
- Test: `tests/unit/test_location_parser.py`, `tests/unit/test_remote_status_parser.py`

**Interfaces:**
- Consumes: `app.domain.enums.RemoteStatus`
- Produces: `parse_location(text: str) -> str | None`, `classify_remote_status(text: str) -> RemoteStatus`

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_location_parser.py`:
```python
import pytest

from app.parsing.location_parser import parse_location


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Location: Charlotte, NC", "Charlotte, NC"),
        ("Based in Greenville, SC with occasional travel", "Greenville, SC"),
        ("Atlanta, GA (Hybrid)", "Atlanta, GA"),
        ("Fort Mill, SC", "Fort Mill, SC"),
    ],
)
def test_extracts_city_state(text, expected):
    assert parse_location(text) == expected


def test_returns_none_when_no_location():
    assert parse_location("Fully distributed engineering team.") is None
```

`tests/unit/test_remote_status_parser.py`:
```python
import pytest

from app.domain.enums import RemoteStatus
from app.parsing.remote_status_parser import classify_remote_status


@pytest.mark.parametrize(
    "text,expected",
    [
        ("100% remote position, US-based", RemoteStatus.REMOTE),
        ("Fully remote", RemoteStatus.REMOTE),
        ("Hybrid - 3 days onsite in Charlotte", RemoteStatus.HYBRID),
        ("This role is onsite in our Atlanta office", RemoteStatus.ONSITE),
        ("Must relocate to New York", RemoteStatus.ONSITE),
        ("Great opportunity for an engineer", RemoteStatus.UNKNOWN),
    ],
)
def test_classifies_remote_status(text, expected):
    assert classify_remote_status(text) is expected
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_location_parser.py tests/unit/test_remote_status_parser.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/parsing/location_parser.py`**

```python
import re

_CITY_STATE = re.compile(
    r"\b([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?),\s*([A-Z]{2})\b"
)


def parse_location(text: str) -> str | None:
    match = _CITY_STATE.search(text)
    if not match:
        return None
    return f"{match.group(1)}, {match.group(2)}"
```

- [ ] **Step 4: Implement `app/parsing/remote_status_parser.py`**

Order matters: hybrid is checked before remote because "hybrid remote" is hybrid.

```python
import re

from app.domain.enums import RemoteStatus

_HYBRID = re.compile(r"\bhybrid\b|\bdays?\s+(?:on-?site|in\s+office)\b", re.IGNORECASE)
_REMOTE = re.compile(r"\b(?:fully\s+remote|100%\s+remote|remote|work\s+from\s+home|wfh)\b", re.IGNORECASE)
_ONSITE = re.compile(r"\bon-?site\b|\bin-?office\b|\brelocat(?:e|ion)\b", re.IGNORECASE)


def classify_remote_status(text: str) -> RemoteStatus:
    if _HYBRID.search(text):
        return RemoteStatus.HYBRID
    if _REMOTE.search(text):
        return RemoteStatus.REMOTE
    if _ONSITE.search(text):
        return RemoteStatus.ONSITE
    return RemoteStatus.UNKNOWN
```

- [ ] **Step 5: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_location_parser.py tests/unit/test_remote_status_parser.py -v
ruff check . && mypy --strict app/
git add app/parsing/ tests/unit/
git commit -m "feat: location parser and remote status classifier"
```

---

### Task 6: Contract-Type Classifier

**Files:**
- Create: `app/parsing/contract_type_parser.py`
- Test: `tests/unit/test_contract_type_parser.py`

**Interfaces:**
- Consumes: `app.domain.enums.ContractType`
- Produces: `classify_contract_type(text: str) -> ContractType`

- [ ] **Step 1: Write the failing test**

```python
import pytest

from app.domain.enums import ContractType
from app.parsing.contract_type_parser import classify_contract_type


@pytest.mark.parametrize(
    "text,expected",
    [
        ("This is a W2 contract position", ContractType.W2_CONTRACT),
        ("1099 independent contractor", ContractType.INDEPENDENT_1099),
        ("Contract-to-hire opportunity", ContractType.CONTRACT_TO_HIRE),
        ("6 month consulting engagement", ContractType.CONSULTING),
        ("Placed through our staffing agency", ContractType.STAFFING_PLACEMENT),
        ("Full-time permanent role with benefits", ContractType.FULL_TIME),
        ("Join our growing team", ContractType.UNKNOWN),
    ],
)
def test_classifies_contract_type(text, expected):
    assert classify_contract_type(text) is expected


def test_contract_to_hire_wins_over_bare_contract():
    assert classify_contract_type("contract to hire, W2 contract") is ContractType.CONTRACT_TO_HIRE
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_contract_type_parser.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/parsing/contract_type_parser.py`**

Patterns are ordered most-specific first; the first match wins.

```python
import re

from app.domain.enums import ContractType

_PATTERNS: list[tuple[re.Pattern[str], ContractType]] = [
    (re.compile(r"contract[\s-]*to[\s-]*hire|c2h", re.IGNORECASE), ContractType.CONTRACT_TO_HIRE),
    (re.compile(r"\bw-?2\b", re.IGNORECASE), ContractType.W2_CONTRACT),
    (re.compile(r"\b1099\b|independent\s+contractor|corp[\s-]*to[\s-]*corp|c2c", re.IGNORECASE),
     ContractType.INDEPENDENT_1099),
    (re.compile(r"consult(?:ing|ant)\s+(?:engagement|role|position)|fractional|freelance", re.IGNORECASE),
     ContractType.CONSULTING),
    (re.compile(r"staffing\s+agency|placement\s+(?:firm|agency)|our\s+client\s+is\s+seeking", re.IGNORECASE),
     ContractType.STAFFING_PLACEMENT),
    (re.compile(r"full[\s-]*time|permanent|direct\s+hire|fte\b", re.IGNORECASE), ContractType.FULL_TIME),
    (re.compile(r"\bcontract\b", re.IGNORECASE), ContractType.W2_CONTRACT),
]


def classify_contract_type(text: str) -> ContractType:
    for pattern, contract_type in _PATTERNS:
        if pattern.search(text):
            return contract_type
    return ContractType.UNKNOWN
```

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_contract_type_parser.py -v
ruff check . && mypy --strict app/
git add app/parsing/contract_type_parser.py tests/unit/test_contract_type_parser.py
git commit -m "feat: contract type classifier"
```

---

### Task 7: Skill Extractor

**Files:**
- Create: `app/parsing/skill_extractor.py`
- Test: `tests/unit/test_skill_extractor.py`

**Interfaces:**
- Consumes: `app.scoring.scoring_rules.ScoringRules`
- Produces: `extract_skills(text: str, rules: ScoringRules) -> dict[str, list[str]]` mapping category name to the sorted list of matched terms.

- [ ] **Step 1: Write the failing test**

```python
from app.parsing.skill_extractor import extract_skills
from app.scoring.scoring_rules import load_rules


def test_extracts_terms_by_category():
    rules = load_rules()
    text = "You will build Playwright suites and evaluate RAG pipelines for a fintech client."
    found = extract_skills(text, rules)
    assert "playwright" in found["qa_sdet"]
    assert "rag" in found["ai_llm"]
    assert "fintech" in found["fintech_security"]


def test_is_case_insensitive():
    rules = load_rules()
    found = extract_skills("PLAYWRIGHT and Cypress", rules)
    assert set(found["qa_sdet"]) == {"cypress", "playwright"}


def test_matches_whole_words_only():
    rules = load_rules()
    found = extract_skills("We use a storage system with no relevant tooling.", rules)
    assert "rag" not in found.get("ai_llm", [])


def test_returns_empty_lists_for_categories_with_no_hits():
    rules = load_rules()
    found = extract_skills("Nothing relevant here at all.", rules)
    assert found["qa_sdet"] == []


def test_results_are_sorted_for_determinism():
    rules = load_rules()
    found = extract_skills("Cypress, Playwright, Selenium", rules)
    assert found["qa_sdet"] == sorted(found["qa_sdet"])
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_skill_extractor.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/parsing/skill_extractor.py`**

`test_matches_whole_words_only` is the load-bearing test here — substring matching would find "rag" inside "storage" and inflate every AI score.

```python
import re
from functools import lru_cache

from app.scoring.scoring_rules import ScoringRules


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(term)}(?!\w)", re.IGNORECASE)


def extract_skills(text: str, rules: ScoringRules) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for category, terms in rules.keywords.items():
        matches = [term for term in terms if _term_pattern(term).search(text)]
        found[category] = sorted(matches)
    return found
```

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_skill_extractor.py -v
ruff check . && mypy --strict app/
git add app/parsing/skill_extractor.py tests/unit/test_skill_extractor.py
git commit -m "feat: skill extractor with whole-word matching"
```

---

### Task 8: Job Parser Orchestrator and Layer-Boundary Test

**Files:**
- Create: `app/parsing/job_parser.py`
- Test: `tests/unit/test_job_parser.py`, `tests/unit/test_layer_boundaries.py`

**Interfaces:**
- Consumes: all Task 4–7 functions, `RawSource`, `ParsedJob`, `ScoringRules`
- Produces: `parse_job(raw: RawSource, rules: ScoringRules) -> ParsedJob`

- [ ] **Step 1: Write the failing test**

`tests/unit/test_job_parser.py`:
```python
from app.domain.enums import ContractType, RemoteStatus
from app.domain.job import RawSource
from app.parsing.job_parser import parse_job
from app.scoring.scoring_rules import load_rules

POSTING = """AI Quality Engineer
Acme Analytics - Charlotte, NC
Hybrid - 2 days onsite. W2 contract, 12 months.
Rate: $70/hr
You will build Playwright automation and evaluate RAG pipelines for a fintech client.
"""


def test_parses_all_fields_from_a_realistic_posting():
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.location == "Charlotte, NC"
    assert job.remote_status is RemoteStatus.HYBRID
    assert job.contract_type is ContractType.CONTRACT_TO_HIRE or job.contract_type is ContractType.W2_CONTRACT
    assert job.compensation.min_hourly == 70.0
    assert "playwright" in job.matched_skills["qa_sdet"]
    assert job.description_raw == POSTING


def test_records_extraction_notes_for_missing_fields():
    job = parse_job(RawSource(source="manual", raw_text="Nothing useful."), load_rules())
    noted = {note.field for note in job.extraction_notes}
    assert "location" in noted
    assert "compensation" in noted


def test_role_title_defaults_to_first_nonempty_line():
    job = parse_job(RawSource(source="manual", raw_text=POSTING), load_rules())
    assert job.role_title == "AI Quality Engineer"
```

`tests/unit/test_layer_boundaries.py`:
```python
import ast
from pathlib import Path

import pytest

PURE_PACKAGES = ["app/parsing", "app/scoring"]
FORBIDDEN = ("app.llm", "app.tracker", "app.ingest", "app.services")


@pytest.mark.parametrize("package", PURE_PACKAGES)
def test_pure_layers_do_not_import_io_layers(package):
    for path in Path(package).rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith(FORBIDDEN), f"{path} imports {node.module}"
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not alias.name.startswith(FORBIDDEN), f"{path} imports {alias.name}"
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_job_parser.py tests/unit/test_layer_boundaries.py -v`
Expected: `test_job_parser` fails with `ModuleNotFoundError`; `test_layer_boundaries` should already PASS.

- [ ] **Step 3: Implement `app/parsing/job_parser.py`**

```python
import re

from app.domain.job import ExtractionNote, ParsedJob, RawSource
from app.parsing.compensation_parser import parse_compensation
from app.parsing.contract_type_parser import classify_contract_type
from app.parsing.location_parser import parse_location
from app.parsing.remote_status_parser import classify_remote_status
from app.parsing.skill_extractor import extract_skills
from app.scoring.scoring_rules import ScoringRules

_WHITESPACE = re.compile(r"[ \t]+")
_BLANK_LINES = re.compile(r"\n{3,}")


def _clean(text: str) -> str:
    collapsed = _WHITESPACE.sub(" ", text)
    return _BLANK_LINES.sub("\n\n", collapsed).strip()


def _first_line(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def parse_job(raw: RawSource, rules: ScoringRules) -> ParsedJob:
    text = raw.raw_text
    notes: list[ExtractionNote] = []

    location = parse_location(text)
    if location is None:
        notes.append(ExtractionNote(field="location", reason="no city/state pattern found"))

    compensation = parse_compensation(text)
    if compensation.text is None:
        notes.append(ExtractionNote(field="compensation", reason="no rate or salary found"))

    role_title = _first_line(text)
    if role_title is None:
        notes.append(ExtractionNote(field="role_title", reason="posting is empty"))

    return ParsedJob(
        role_title=role_title,
        company=None,
        location=location,
        remote_status=classify_remote_status(text),
        contract_type=classify_contract_type(text),
        compensation=compensation,
        description_raw=text,
        description_clean=_clean(text),
        matched_skills=extract_skills(text, rules),
        extraction_notes=notes,
    )
```

Company extraction is intentionally left to the LLM enhancement layer and manual entry — no reliable rules-based signal exists for it, and guessing produces worse data than a null.

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/ -v && ruff check . && mypy --strict app/
git add app/parsing/job_parser.py tests/unit/
git commit -m "feat: job parser orchestrator and layer boundary enforcement"
```

---

### Task 9: Fit Scoring Engine

**Files:**
- Create: `app/scoring/fit_score.py`
- Test: `tests/unit/test_fit_score.py`

**Interfaces:**
- Consumes: `ParsedJob`, `ScoringRules`, `ComponentScore`, `FitResult`, `Grade`
- Produces: `score_job(job: ParsedJob, rules: ScoringRules) -> FitResult`, `grade_for(total: int, rules: ScoringRules) -> Grade`

This is the heart of the system. All six component functions are pure and individually testable.

- [ ] **Step 1: Write the failing test**

```python
from app.domain.enums import ContractType, Grade, RemoteStatus
from app.domain.job import Compensation, ParsedJob
from app.scoring.fit_score import grade_for, score_job
from app.scoring.scoring_rules import load_rules


def make_job(**overrides) -> ParsedJob:
    defaults = dict(description_raw="x", description_clean="x")
    defaults.update(overrides)
    return ParsedJob(**defaults)


def test_total_equals_sum_of_components_and_never_exceeds_100():
    rules = load_rules()
    job = make_job(
        contract_type=ContractType.W2_CONTRACT,
        remote_status=RemoteStatus.REMOTE,
        compensation=Compensation(min_hourly=75.0),
        matched_skills={
            "qa_sdet": ["playwright", "api testing", "ci/cd"],
            "ai_llm": ["llm evaluation", "rag"],
            "fintech_security": ["fintech", "observability"],
        },
    )
    result = score_job(job, rules)
    assert result.total == sum(c.awarded for c in result.components)
    assert 0 <= result.total <= 100
    assert len(result.components) == 6


def test_scoring_is_deterministic():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.REMOTE)
    assert score_job(job, rules).total == score_job(job, rules).total


def test_every_component_carries_a_reason():
    rules = load_rules()
    result = score_job(make_job(), rules)
    assert all(c.reason for c in result.components)


def test_remote_us_scores_full_location_points():
    rules = load_rules()
    result = score_job(make_job(remote_status=RemoteStatus.REMOTE), rules)
    location = next(c for c in result.components if c.name == "location")
    assert location.awarded == 20


def test_hybrid_in_target_city_scores_full_location_points():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.HYBRID, location="Charlotte, NC")
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 20


def test_hybrid_atlanta_scores_18():
    rules = load_rules()
    job = make_job(remote_status=RemoteStatus.HYBRID, location="Atlanta, GA")
    location = next(c for c in score_job(job, rules).components if c.name == "location")
    assert location.awarded == 18


def test_missing_compensation_scores_five_not_zero():
    rules = load_rules()
    comp = next(c for c in score_job(make_job(), rules).components if c.name == "compensation")
    assert comp.awarded == 5
    assert "not listed" in comp.reason.lower()


def test_below_rate_floor_scores_zero_compensation():
    rules = load_rules()
    job = make_job(compensation=Compensation(min_hourly=30.0))
    comp = next(c for c in score_job(job, rules).components if c.name == "compensation")
    assert comp.awarded == 0


def test_component_lists_the_terms_that_earned_the_points():
    rules = load_rules()
    job = make_job(matched_skills={"qa_sdet": ["playwright", "cypress", "ci/cd"]})
    qa = next(c for c in score_job(job, rules).components if c.name == "qa_sdet")
    assert "playwright" in qa.matched_terms


def test_grade_bands():
    rules = load_rules()
    assert grade_for(92, rules) is Grade.A
    assert grade_for(85, rules) is Grade.A
    assert grade_for(84, rules) is Grade.B
    assert grade_for(70, rules) is Grade.B
    assert grade_for(69, rules) is Grade.C
    assert grade_for(55, rules) is Grade.C
    assert grade_for(54, rules) is Grade.D
    assert grade_for(0, rules) is Grade.D
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_fit_score.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/scoring/fit_score.py`**

Rules transcribed from handoff-doc §9.

```python
from app.domain.enums import ContractType, Grade, RemoteStatus
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult
from app.scoring.scoring_rules import ScoringRules

_WORK_TYPE_POINTS: dict[ContractType, tuple[int, str]] = {
    ContractType.W2_CONTRACT: (20, "W2 contract"),
    ContractType.INDEPENDENT_1099: (20, "1099 contract"),
    ContractType.CONSULTING: (20, "consulting engagement"),
    ContractType.CONTRACT_TO_HIRE: (20, "contract-to-hire"),
    ContractType.STAFFING_PLACEMENT: (15, "staffing agency placement"),
    ContractType.FULL_TIME: (10, "full-time role"),
    ContractType.UNKNOWN: (5, "work type unclear"),
}


def _score_work_type(job: ParsedJob) -> ComponentScore:
    awarded, reason = _WORK_TYPE_POINTS[job.contract_type]
    return ComponentScore(name="work_type", awarded=awarded, possible=20, reason=reason)


def _score_location(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    location = (job.location or "").lower()
    tier_1 = any(city in location for city in rules.target_locations["tier_1"])
    tier_2 = any(city in location for city in rules.target_locations["tier_2"])

    if job.remote_status is RemoteStatus.REMOTE:
        return ComponentScore(name="location", awarded=20, possible=20, reason="remote U.S.")
    if job.remote_status is RemoteStatus.HYBRID and tier_1:
        return ComponentScore(name="location", awarded=20, possible=20, reason="hybrid in target city")
    if job.remote_status is RemoteStatus.HYBRID and tier_2:
        return ComponentScore(name="location", awarded=18, possible=20, reason="hybrid in Atlanta metro")
    if job.remote_status is RemoteStatus.ONSITE and (tier_1 or tier_2):
        return ComponentScore(name="location", awarded=15, possible=20, reason="onsite in target city")
    if job.remote_status is RemoteStatus.UNKNOWN:
        return ComponentScore(name="location", awarded=10, possible=20, reason="location not stated")
    return ComponentScore(name="location", awarded=0, possible=20, reason="outside target geography")


def _score_compensation(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    comp = job.compensation
    floor = rules.rate_floor
    rate = comp.max_hourly or comp.min_hourly

    if rate is not None:
        if rate >= 70:
            return ComponentScore(name="compensation", awarded=15, possible=15, reason=f"${rate:.0f}/hr")
        if rate >= 55:
            return ComponentScore(name="compensation", awarded=12, possible=15, reason=f"${rate:.0f}/hr")
        if rate >= floor:
            return ComponentScore(name="compensation", awarded=10, possible=15, reason=f"${rate:.0f}/hr")
        return ComponentScore(
            name="compensation", awarded=0, possible=15, reason=f"${rate:.0f}/hr is below the ${floor:.0f} floor"
        )

    annual = comp.annual_max or comp.annual_min
    if annual is not None:
        if annual >= floor * 2000:
            return ComponentScore(
                name="compensation", awarded=8, possible=15, reason=f"${annual:,.0f}/yr likely above target"
            )
        return ComponentScore(
            name="compensation", awarded=0, possible=15, reason=f"${annual:,.0f}/yr is below target"
        )

    return ComponentScore(name="compensation", awarded=5, possible=15, reason="compensation not listed")


def _score_keyword_category(
    job: ParsedJob, category: str, possible: int, thresholds: list[tuple[int, int, str]]
) -> ComponentScore:
    matched = job.matched_skills.get(category, [])
    count = len(matched)
    for minimum, awarded, label in thresholds:
        if count >= minimum:
            return ComponentScore(
                name=category, awarded=awarded, possible=possible, reason=label, matched_terms=matched
            )
    return ComponentScore(name=category, awarded=0, possible=possible, reason="no match", matched_terms=[])


def _score_qa_sdet(job: ParsedJob) -> ComponentScore:
    return _score_keyword_category(
        job, "qa_sdet", 15,
        [(3, 15, "strong direct match"), (2, 10, "partial match"), (1, 5, "weak adjacent match")],
    )


def _score_ai_llm(job: ParsedJob, rules: ScoringRules) -> ComponentScore:
    matched = job.matched_skills.get("ai_llm", [])
    lowered = {term.lower() for term in matched}
    if lowered & set(rules.ai_direct_match):
        awarded, reason = 20, "direct target match"
    elif len(matched) >= 2:
        awarded, reason = 15, "strong related AI implementation match"
    elif lowered & set(rules.ai_general_genai) or len(matched) == 1:
        awarded, reason = 10, "general GenAI role"
    elif lowered & set(rules.ai_general_ml):
        awarded, reason = 5, "general ML role"
    else:
        awarded, reason = 0, "no AI relevance"
    return ComponentScore(name="ai_llm", awarded=awarded, possible=20, reason=reason, matched_terms=matched)


def _score_fintech_security(job: ParsedJob) -> ComponentScore:
    return _score_keyword_category(
        job, "fintech_security", 10,
        [(3, 10, "strong match"), (2, 7, "moderate match"), (1, 4, "weak match")],
    )


def grade_for(total: int, rules: ScoringRules) -> Grade:
    for band in rules.grade_bands:
        if total >= band.min:
            return band.grade
    return Grade.D


def score_job(job: ParsedJob, rules: ScoringRules) -> FitResult:
    components = [
        _score_work_type(job),
        _score_location(job, rules),
        _score_compensation(job, rules),
        _score_qa_sdet(job),
        _score_ai_llm(job, rules),
        _score_fintech_security(job),
    ]
    total = sum(c.awarded for c in components)
    return FitResult(total=total, grade=grade_for(total, rules), components=components)
```

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_fit_score.py -v
ruff check . && mypy --strict app/
git add app/scoring/fit_score.py tests/unit/test_fit_score.py
git commit -m "feat: deterministic fit scoring engine with per-component explanations"
```

---

### Task 10: Red Flag Detection

**Files:**
- Create: `app/scoring/red_flags.py`
- Test: `tests/unit/test_red_flags.py`

**Interfaces:**
- Consumes: `ParsedJob`, `FitResult`, `ScoringRules`, `RedFlagResult`, `RiskLevel`, `Recommendation`
- Produces: `detect_red_flags(job: ParsedJob, fit: FitResult, rules: ScoringRules) -> RedFlagResult`

- [ ] **Step 1: Write the failing test**

```python
from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import Compensation, ParsedJob
from app.domain.scoring import FitResult
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import load_rules


def make(text: str, **overrides) -> ParsedJob:
    defaults = dict(description_raw=text, description_clean=text, company="Acme")
    defaults.update(overrides)
    return ParsedJob(**defaults)


NEUTRAL_FIT = FitResult(total=75, grade=Grade.B, components=[])


def test_flags_payment_request_as_high_risk():
    job = make("Please send a $200 processing fee to begin onboarding.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("payment" in f.lower() for f in result.red_flags)
    assert result.risk_level is RiskLevel.HIGH
    assert result.recommendation is Recommendation.SKIP


def test_flags_banking_information_request():
    job = make("Provide your bank account and routing number to set up direct deposit today.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.risk_level is RiskLevel.HIGH


def test_flags_rate_below_floor():
    job = make("Rate is $25/hr", compensation=Compensation(min_hourly=25.0))
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("below" in f.lower() for f in result.red_flags)


def test_flags_missing_company_name():
    job = make("Great opportunity available now.", company=None)
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("company" in f.lower() for f in result.red_flags)


def test_flags_relocation_requirement():
    job = make("Candidate must relocate to Seattle at own expense.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("relocat" in f.lower() for f in result.red_flags)


def test_flags_deep_ml_research_with_no_qa_relevance():
    job = make("PhD required. Publish novel research on transformer architectures.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert any("research" in f.lower() for f in result.red_flags)


def test_clean_posting_has_no_flags():
    job = make("W2 contract for a Senior SDET. Remote US. $70/hr. Playwright and API testing.")
    result = detect_red_flags(job, NEUTRAL_FIT, load_rules())
    assert result.red_flags == []
    assert result.risk_level is RiskLevel.LOW
    assert result.recommendation is Recommendation.APPLY
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_red_flags.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/scoring/red_flags.py`**

```python
import re

from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import ParsedJob
from app.domain.scoring import FitResult, RedFlagResult
from app.scoring.scoring_rules import ScoringRules

_HIGH_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:processing|application|training|onboarding)\s+fee\b|send\s+\$", re.IGNORECASE),
     "Requests payment from the applicant"),
    (re.compile(r"bank\s+account|routing\s+number|wire\s+transfer|direct\s+deposit\s+today", re.IGNORECASE),
     "Requests banking information"),
]

_MEDIUM_RISK_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\brelocat(?:e|ion)\b", re.IGNORECASE), "Requires relocation"),
    (re.compile(r"\bph\.?d\b|novel\s+research|publish(?:ing)?\s+papers|research\s+scientist", re.IGNORECASE),
     "Requires deep ML research background"),
    (re.compile(r"unlimited\s+overtime|rockstar|ninja|wear\s+many\s+hats", re.IGNORECASE),
     "Unrealistic or inflated requirements"),
    (re.compile(r"\b(?:us\s+citizen(?:ship)?\s+required|security\s+clearance|ts/sci)\b", re.IGNORECASE),
     "May require unsupported clearance or visa status"),
]


def detect_red_flags(job: ParsedJob, fit: FitResult, rules: ScoringRules) -> RedFlagResult:
    text = job.description_raw
    flags: list[str] = []
    risk = RiskLevel.LOW

    for pattern, label in _HIGH_RISK_PATTERNS:
        if pattern.search(text):
            flags.append(label)
            risk = RiskLevel.HIGH

    for pattern, label in _MEDIUM_RISK_PATTERNS:
        if pattern.search(text):
            flags.append(label)
            if risk is RiskLevel.LOW:
                risk = RiskLevel.MEDIUM

    rate = job.compensation.max_hourly or job.compensation.min_hourly
    if rate is not None and rate < rules.rate_floor:
        flags.append(f"Compensation ${rate:.0f}/hr is below the ${rules.rate_floor:.0f}/hr floor")
        if risk is RiskLevel.LOW:
            risk = RiskLevel.MEDIUM

    if not job.company:
        flags.append("No company name identified")

    if risk is RiskLevel.HIGH:
        recommendation = Recommendation.SKIP
    elif risk is RiskLevel.MEDIUM or fit.grade in (Grade.C, Grade.D):
        recommendation = Recommendation.INVESTIGATE
    else:
        recommendation = Recommendation.APPLY

    return RedFlagResult(red_flags=flags, risk_level=risk, recommendation=recommendation)
```

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_red_flags.py -v
ruff check . && mypy --strict app/
git add app/scoring/red_flags.py tests/unit/test_red_flags.py
git commit -m "feat: red flag detection with risk levels"
```

---

### Task 11: Resume Variants Config and Selector

**Files:**
- Create: `templates/resume_summary_variants.yml`, `app/documents/__init__.py`, `app/documents/resume_variant_selector.py`
- Test: `tests/unit/test_resume_variant_selector.py`

**Interfaces:**
- Consumes: `ParsedJob`, `FitResult`, `ResumeVariant`, `VariantChoice`
- Produces: `load_variants(path: Path | None = None) -> list[ResumeVariant]`, `select_variant(job: ParsedJob, fit: FitResult, variants: list[ResumeVariant]) -> VariantChoice`

- [ ] **Step 1: Write `templates/resume_summary_variants.yml`**

Content transcribed from handoff-doc §10 and §26.

```yaml
- id: ai_quality
  name: "AI Quality Engineer / LLM Evaluation"
  target_roles: [llm evaluation, rag testing, ai qa, genai test automation, ai validation,
                 ai quality engineer, ai assurance]
  summary: >-
    Senior SDET and automation engineer focused on GenAI quality gates, LLM evaluation,
    API/integration testing, AI governance evidence, and production observability for
    enterprise AI systems.
  skill_emphasis: [llm evaluation, rag, hallucination, grounding, test automation, api testing,
                   quality gates, regression testing, ci/cd, test evidence]
  bullet_priority_rules: ["Lead with LLM/RAG validation work", "Follow with SDET automation depth"]

- id: senior_sdet
  name: "Senior SDET / QA Automation"
  target_roles: [sdet, qa automation engineer, test automation lead, quality engineering consultant,
                 api automation]
  summary: >-
    QA automation engineer with fintech experience, specializing in test strategy, API validation,
    CI/CD quality gates, and emerging AI reliability workflows including RAG testing, agentic
    workflow validation, and LLM evaluation.
  skill_emphasis: [playwright, cypress, api testing, test automation, ci/cd, regression testing,
                   e2e testing, defect management, observability]
  bullet_priority_rules: ["Lead with framework ownership", "Quantify regression suite improvements"]

- id: ai_governance
  name: "AI Governance / Risk Controls"
  target_roles: [ai governance consultant, ai model risk, ai risk controls, responsible ai,
                 ai compliance]
  summary: >-
    Quality engineering professional helping regulated teams produce test evidence, release
    controls, audit-ready documentation, and measurable validation workflows for enterprise
    AI adoption.
  skill_emphasis: [ai governance, responsible ai, model risk, compliance, risk, audit evidence,
                   regulated, governance, test evidence, soc 2, nist, iso]
  bullet_priority_rules: ["Lead with regulated fintech delivery", "Emphasize audit readiness"]

- id: ai_security
  name: "AI Security / Agentic Testing"
  target_roles: [agentic ai security, prompt injection assessment, ai red team, llm security,
                 application security testing]
  summary: >-
    Security-minded SDET focused on testing AI-enabled applications, agent workflows, API
    integrations, prompt-injection risk, tool-permission boundaries, and production-readiness
    controls.
  skill_emphasis: [prompt injection, agentic ai, multi-agent, owasp, security testing,
                   api integration, safety assessment, observability]
  bullet_priority_rules: ["Lead with security-minded QA", "Emphasize authorization testing"]

- id: llmops
  name: "LLMOps / AI Observability"
  target_roles: [llmops consultant, ai observability engineer, ai monitoring,
                 production ai reliability, ai platform quality]
  summary: >-
    Senior SDET and automation engineer focused on production AI reliability — observability
    pipelines, latency, cost and error tracking, drift and safety monitoring, and CI/CD
    readiness for enterprise AI systems.
  skill_emphasis: [llmops, mlops, ai observability, ai monitoring, drift detection, datadog,
                   opentelemetry, splunk, dynatrace, observability, ci/cd]
  bullet_priority_rules: ["Lead with observability pipeline work", "Quantify monitoring coverage"]
```

- [ ] **Step 2: Write the failing test**

```python
from app.domain.enums import Grade
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult
from app.documents.resume_variant_selector import load_variants, select_variant


def make_fit(**component_scores) -> FitResult:
    components = [
        ComponentScore(name=name, awarded=awarded, possible=20, reason="test")
        for name, awarded in component_scores.items()
    ]
    return FitResult(total=sum(component_scores.values()), grade=Grade.B, components=components)


def test_loads_all_five_variants():
    variants = load_variants()
    assert len(variants) == 5
    assert {v.id for v in variants} == {
        "ai_quality", "senior_sdet", "ai_governance", "ai_security", "llmops"
    }


def test_selects_ai_quality_for_llm_evaluation_role():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"ai_llm": ["llm evaluation", "rag", "hallucination"], "qa_sdet": ["test automation"]},
    )
    choice = select_variant(job, make_fit(ai_llm=20, qa_sdet=10), load_variants())
    assert choice.variant_id == "ai_quality"


def test_selects_senior_sdet_for_playwright_role_with_no_ai():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"qa_sdet": ["playwright", "cypress", "api testing", "ci/cd"], "ai_llm": []},
    )
    choice = select_variant(job, make_fit(qa_sdet=15, ai_llm=0), load_variants())
    assert choice.variant_id == "senior_sdet"


def test_selects_ai_security_for_prompt_injection_role():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"ai_llm": ["prompt injection", "agentic ai"], "fintech_security": ["owasp", "security testing"]},
    )
    choice = select_variant(job, make_fit(ai_llm=20, fintech_security=10), load_variants())
    assert choice.variant_id == "ai_security"


def test_choice_includes_rationale_and_runner_up():
    job = ParsedJob(
        description_raw="x", description_clean="x",
        matched_skills={"ai_llm": ["llm evaluation", "rag"]},
    )
    choice = select_variant(job, make_fit(ai_llm=20), load_variants())
    assert choice.rationale
    assert choice.runner_up is not None


def test_selection_is_deterministic_when_scores_tie():
    job = ParsedJob(description_raw="x", description_clean="x", matched_skills={})
    variants = load_variants()
    first = select_variant(job, make_fit(qa_sdet=0), variants)
    second = select_variant(job, make_fit(qa_sdet=0), variants)
    assert first.variant_id == second.variant_id
```

- [ ] **Step 3: Run test to verify it fails**

Run: `pytest tests/unit/test_resume_variant_selector.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 4: Implement `app/documents/resume_variant_selector.py`**

Ties break on the variants file's declaration order, which makes selection reproducible.

```python
from functools import lru_cache
from pathlib import Path

import yaml

from app.domain.job import ParsedJob
from app.domain.scoring import FitResult
from app.domain.variants import ResumeVariant, VariantChoice

DEFAULT_VARIANTS_PATH = Path(__file__).resolve().parents[2] / "templates" / "resume_summary_variants.yml"


@lru_cache
def load_variants(path: Path | None = None) -> tuple[ResumeVariant, ...]:
    target = path or DEFAULT_VARIANTS_PATH
    data = yaml.safe_load(target.read_text())
    return tuple(ResumeVariant.model_validate(item) for item in data)


def _overlap(job: ParsedJob, variant: ResumeVariant) -> tuple[int, list[str]]:
    matched = {term.lower() for terms in job.matched_skills.values() for term in terms}
    emphasis = {term.lower() for term in variant.skill_emphasis}
    hits = sorted(matched & emphasis)
    return len(hits), hits


def _title_bonus(job: ParsedJob, variant: ResumeVariant) -> int:
    title = (job.role_title or "").lower()
    return sum(2 for role in variant.target_roles if role.lower() in title)


def select_variant(
    job: ParsedJob, fit: FitResult, variants: tuple[ResumeVariant, ...] | list[ResumeVariant]
) -> VariantChoice:
    ranked: list[tuple[int, list[str], ResumeVariant]] = []
    for index, variant in enumerate(variants):
        count, hits = _overlap(job, variant)
        score = count * 10 + _title_bonus(job, variant) - index
        ranked.append((score, hits, variant))

    ranked.sort(key=lambda row: row[0], reverse=True)
    best_score, best_hits, best = ranked[0]
    runner_up = ranked[1][2].name if len(ranked) > 1 else None

    if best_hits:
        rationale = f"Matched emphasis terms: {', '.join(best_hits)}."
    else:
        rationale = "No strong signal match; defaulted to the primary variant."

    return VariantChoice(
        variant_id=best.id, variant_name=best.name, rationale=rationale, runner_up=runner_up
    )
```

- [ ] **Step 5: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_resume_variant_selector.py -v
ruff check . && mypy --strict app/
git add templates/ app/documents/ tests/unit/test_resume_variant_selector.py
git commit -m "feat: resume variant config and deterministic selector"
```

---

### Task 12: Tracker — Database, Entities, Repository

**Files:**
- Create: `app/tracker/__init__.py`, `app/tracker/models.py`, `app/tracker/db.py`, `app/tracker/repository.py`
- Test: `tests/unit/test_repository.py`

**Interfaces:**
- Consumes: `app.domain.enums.ApplicationStatus`, `app.config.settings.Settings`
- Produces: SQLModel entities `JobLead`, `ApplicationPacketRow`, `AuditEvent`, `SchemaVersion`; `create_engine_for(settings) -> Engine`, `init_db(engine) -> None`, `session_scope(engine) -> Iterator[Session]`; `JobRepository` with `add(lead) -> JobLead`, `get(job_id) -> JobLead | None`, `list(status=None, grade=None) -> list[JobLead]`, `update(lead) -> JobLead`, `find_duplicate(company, role_title, source_url) -> JobLead | None`.

- [ ] **Step 1: Write the failing test**

```python
import pytest

from app.domain.enums import ApplicationStatus
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


@pytest.fixture
def repo(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        yield JobRepository(session)


def make_lead(**overrides) -> JobLead:
    defaults = dict(
        source="manual", role_title="AI QA Engineer", company="Acme",
        description_raw="raw", description_clean="clean",
        status=ApplicationStatus.NEW, fit_score=88, fit_grade="A",
    )
    defaults.update(overrides)
    return JobLead(**defaults)


def test_add_assigns_id_and_persists(repo):
    saved = repo.add(make_lead())
    assert saved.id
    assert repo.get(saved.id) is not None


def test_list_filters_by_status(repo):
    repo.add(make_lead(status=ApplicationStatus.APPLY_NOW))
    repo.add(make_lead(status=ApplicationStatus.SKIP))
    assert len(repo.list(status=ApplicationStatus.APPLY_NOW)) == 1


def test_list_filters_by_grade(repo):
    repo.add(make_lead(fit_grade="A"))
    repo.add(make_lead(fit_grade="D"))
    assert len(repo.list(grade="A")) == 1


def test_json_columns_round_trip(repo):
    saved = repo.add(make_lead(red_flags=["one", "two"], matched_keywords=["playwright"]))
    fetched = repo.get(saved.id)
    assert fetched is not None
    assert fetched.red_flags == ["one", "two"]
    assert fetched.matched_keywords == ["playwright"]


def test_score_breakdown_survives_round_trip(repo):
    breakdown = [{"name": "work_type", "awarded": 20, "possible": 20, "reason": "W2 contract"}]
    saved = repo.add(make_lead(score_breakdown=breakdown))
    fetched = repo.get(saved.id)
    assert fetched is not None
    assert fetched.score_breakdown[0]["awarded"] == 20


def test_find_duplicate_matches_on_company_role_and_url(repo):
    repo.add(make_lead(source_url="https://example.com/job/1"))
    found = repo.find_duplicate("Acme", "AI QA Engineer", "https://example.com/job/1")
    assert found is not None


def test_find_duplicate_returns_none_for_new_job(repo):
    repo.add(make_lead())
    assert repo.find_duplicate("Other Co", "Different Role", None) is None
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_repository.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/tracker/models.py`**

```python
import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import JSON, Column
from sqlmodel import Field, SQLModel

from app.domain.enums import ApplicationStatus


def _new_id() -> str:
    return uuid.uuid4().hex[:12]


class JobLead(SQLModel, table=True):
    id: str = Field(default_factory=_new_id, primary_key=True)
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
    date_found: date = Field(default_factory=date.today)
    date_posted: date | None = None
    date_applied: date | None = None
    follow_up_date: date | None = None
    status: ApplicationStatus = ApplicationStatus.NEW
    fit_score: int | None = None
    fit_grade: str | None = None
    resume_variant: str | None = None
    risk_level: str | None = None
    red_flags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    matched_keywords: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    missing_keywords: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    score_breakdown: list[dict[str, Any]] = Field(default_factory=list, sa_column=Column(JSON))
    notes: str | None = None


class ApplicationPacketRow(SQLModel, table=True):
    id: str = Field(default_factory=_new_id, primary_key=True)
    job_lead_id: str = Field(foreign_key="joblead.id", index=True)
    resume_variant: str
    tailored_summary: str
    recruiter_message: str
    cover_letter: str | None = None
    application_notes: str = ""
    created_at: datetime = Field(default_factory=datetime.now)
    export_path: str | None = None


class AuditEvent(SQLModel, table=True):
    id: str = Field(default_factory=_new_id, primary_key=True)
    event_type: str = Field(index=True)
    job_lead_id: str | None = Field(default=None, index=True)
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=datetime.now)


class SchemaVersion(SQLModel, table=True):
    id: int = Field(default=1, primary_key=True)
    version: int = 1
```

- [ ] **Step 4: Implement `app/tracker/db.py`**

```python
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from app.config.settings import Settings
from app.tracker.models import SchemaVersion

CURRENT_SCHEMA_VERSION = 1


def create_engine_for(settings: Settings) -> Engine:
    url = settings.database_url
    if url.startswith("sqlite:///"):
        db_path = Path(url.removeprefix("sqlite:///"))
        db_path.parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, echo=False)


def init_db(engine: Engine) -> None:
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        if session.exec(select(SchemaVersion)).first() is None:
            session.add(SchemaVersion(id=1, version=CURRENT_SCHEMA_VERSION))
            session.commit()


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
```

- [ ] **Step 5: Implement `app/tracker/repository.py`**

```python
from sqlmodel import Session, select

from app.domain.enums import ApplicationStatus
from app.tracker.models import ApplicationPacketRow, AuditEvent, JobLead


class JobRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, lead: JobLead) -> JobLead:
        self.session.add(lead)
        self.session.commit()
        self.session.refresh(lead)
        return lead

    def get(self, job_id: str) -> JobLead | None:
        return self.session.get(JobLead, job_id)

    def update(self, lead: JobLead) -> JobLead:
        self.session.add(lead)
        self.session.commit()
        self.session.refresh(lead)
        return lead

    def list(
        self, status: ApplicationStatus | None = None, grade: str | None = None
    ) -> list[JobLead]:
        statement = select(JobLead)
        if status is not None:
            statement = statement.where(JobLead.status == status)
        if grade is not None:
            statement = statement.where(JobLead.fit_grade == grade)
        return list(self.session.exec(statement.order_by(JobLead.fit_score.desc())).all())

    def find_duplicate(
        self, company: str | None, role_title: str | None, source_url: str | None
    ) -> JobLead | None:
        statement = select(JobLead).where(
            JobLead.company == company,
            JobLead.role_title == role_title,
            JobLead.source_url == source_url,
        )
        return self.session.exec(statement).first()

    def add_packet(self, packet: ApplicationPacketRow) -> ApplicationPacketRow:
        self.session.add(packet)
        self.session.commit()
        self.session.refresh(packet)
        return packet

    def add_audit(self, event: AuditEvent) -> None:
        self.session.add(event)
        self.session.commit()
```

- [ ] **Step 6: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_repository.py -v
ruff check . && mypy --strict app/
git add app/tracker/ tests/unit/test_repository.py
git commit -m "feat: SQLite tracker with entities and repository"
```

---

### Task 13: Status Manager

**Files:**
- Create: `app/tracker/status_manager.py`
- Test: `tests/unit/test_status_manager.py`

**Interfaces:**
- Consumes: `ApplicationStatus`
- Produces: `InvalidTransition(Exception)`, `can_transition(current, target) -> bool`, `transition(lead: JobLead, target: ApplicationStatus, today: date | None = None) -> JobLead`, `follow_up_date_for(applied_on: date) -> date`, `business_days_after(start: date, days: int) -> date`

- [ ] **Step 1: Write the failing test**

```python
from datetime import date

import pytest

from app.domain.enums import ApplicationStatus
from app.tracker.models import JobLead
from app.tracker.status_manager import (
    InvalidTransition,
    business_days_after,
    can_transition,
    transition,
)


def make_lead(status: ApplicationStatus) -> JobLead:
    return JobLead(source="manual", description_raw="r", description_clean="c", status=status)


def test_allows_forward_transitions():
    assert can_transition(ApplicationStatus.NEW, ApplicationStatus.REVIEWED)
    assert can_transition(ApplicationStatus.DRAFTED, ApplicationStatus.APPLIED)


def test_rejects_nonsense_transitions():
    assert not can_transition(ApplicationStatus.REJECTED, ApplicationStatus.NEW)
    assert not can_transition(ApplicationStatus.NEW, ApplicationStatus.INTERVIEWING)


def test_transition_raises_on_invalid():
    lead = make_lead(ApplicationStatus.REJECTED)
    with pytest.raises(InvalidTransition):
        transition(lead, ApplicationStatus.NEW)


def test_applying_sets_date_applied_and_follow_up():
    lead = make_lead(ApplicationStatus.DRAFTED)
    updated = transition(lead, ApplicationStatus.APPLIED, today=date(2026, 8, 3))
    assert updated.date_applied == date(2026, 8, 3)
    assert updated.follow_up_date == date(2026, 8, 10)


def test_business_days_skips_weekends():
    # Monday 2026-08-03 + 5 business days = Monday 2026-08-10
    assert business_days_after(date(2026, 8, 3), 5) == date(2026, 8, 10)
    # Friday 2026-08-07 + 1 business day = Monday 2026-08-10
    assert business_days_after(date(2026, 8, 7), 1) == date(2026, 8, 10)


def test_skip_is_reachable_from_any_open_status():
    for status in (ApplicationStatus.NEW, ApplicationStatus.REVIEWED, ApplicationStatus.APPLY_NOW):
        assert can_transition(status, ApplicationStatus.SKIP)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_status_manager.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/tracker/status_manager.py`**

```python
from datetime import date, timedelta

from app.domain.enums import ApplicationStatus
from app.tracker.models import JobLead

FOLLOW_UP_BUSINESS_DAYS = 5

_TERMINAL = {ApplicationStatus.REJECTED, ApplicationStatus.CLOSED, ApplicationStatus.SKIP}

_ALLOWED: dict[ApplicationStatus, set[ApplicationStatus]] = {
    ApplicationStatus.NEW: {ApplicationStatus.REVIEWED, ApplicationStatus.APPLY_NOW},
    ApplicationStatus.REVIEWED: {ApplicationStatus.APPLY_NOW, ApplicationStatus.DRAFTED},
    ApplicationStatus.APPLY_NOW: {ApplicationStatus.DRAFTED},
    ApplicationStatus.DRAFTED: {ApplicationStatus.APPLIED},
    ApplicationStatus.APPLIED: {ApplicationStatus.FOLLOW_UP_DUE, ApplicationStatus.INTERVIEWING},
    ApplicationStatus.FOLLOW_UP_DUE: {ApplicationStatus.INTERVIEWING},
    ApplicationStatus.INTERVIEWING: set(),
    ApplicationStatus.REJECTED: set(),
    ApplicationStatus.CLOSED: set(),
    ApplicationStatus.SKIP: set(),
}


class InvalidTransition(Exception):
    pass


def business_days_after(start: date, days: int) -> date:
    current = start
    remaining = days
    while remaining > 0:
        current += timedelta(days=1)
        if current.weekday() < 5:
            remaining -= 1
    return current


def follow_up_date_for(applied_on: date) -> date:
    return business_days_after(applied_on, FOLLOW_UP_BUSINESS_DAYS)


def can_transition(current: ApplicationStatus, target: ApplicationStatus) -> bool:
    if current in _TERMINAL:
        return False
    if target in _TERMINAL:
        return True
    return target in _ALLOWED[current]


def transition(lead: JobLead, target: ApplicationStatus, today: date | None = None) -> JobLead:
    if not can_transition(lead.status, target):
        raise InvalidTransition(f"Cannot move from {lead.status.value} to {target.value}")

    lead.status = target
    if target is ApplicationStatus.APPLIED:
        applied_on = today or date.today()
        lead.date_applied = applied_on
        lead.follow_up_date = follow_up_date_for(applied_on)
    return lead
```

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_status_manager.py -v
ruff check . && mypy --strict app/
git add app/tracker/status_manager.py tests/unit/test_status_manager.py
git commit -m "feat: status manager with transition guards and follow-up dates"
```

---

### Task 14: Security — PII Redaction and Audit Log

**Files:**
- Create: `app/security/__init__.py`, `app/security/pii_redaction.py`, `app/security/audit_log.py`
- Test: `tests/unit/test_pii_redaction.py`, `tests/unit/test_audit_log.py`

**Interfaces:**
- Consumes: `JobRepository`, `AuditEvent`
- Produces: `redact(text: str) -> str`, `RedactingFormatter(logging.Formatter)`, `configure_logging(level: str) -> None`; `AuditLogger` with `record(event_type: str, job_lead_id: str | None = None, **payload) -> None` and the eight event-type constants.

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_pii_redaction.py`:
```python
from app.security.pii_redaction import redact


def test_redacts_email():
    assert "jb@example.com" not in redact("Contact jb@example.com for details")
    assert "[EMAIL]" in redact("Contact jb@example.com for details")


def test_redacts_phone_numbers():
    for phone in ["864-555-1234", "(864) 555-1234", "+1 864 555 1234"]:
        assert "555" not in redact(f"Call {phone} today")


def test_leaves_ordinary_text_untouched():
    text = "Senior SDET with Playwright experience."
    assert redact(text) == text


def test_redacts_street_address():
    assert "[ADDRESS]" in redact("Office at 123 Main Street, Charlotte")
```

`tests/unit/test_audit_log.py`:
```python
from app.security.audit_log import AuditLogger, EventType
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import AuditEvent
from app.tracker.repository import JobRepository
from sqlmodel import select


def test_records_event_with_payload(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(EventType.JOB_IMPORTED, job_lead_id="abc", source="manual")
        events = session.exec(select(AuditEvent)).all()
    assert len(events) == 1
    assert events[0].event_type == "job_imported"
    assert events[0].payload["source"] == "manual"


def test_payload_is_redacted(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        AuditLogger(JobRepository(session)).record(EventType.MESSAGE_GENERATED, recruiter="jb@example.com")
        event = session.exec(select(AuditEvent)).first()
    assert event is not None
    assert "jb@example.com" not in str(event.payload)


def test_all_eight_spec_events_exist():
    expected = {
        "job_imported", "job_scored", "packet_generated", "resume_variant_selected",
        "message_generated", "status_changed", "follow_up_due", "application_marked_submitted",
    }
    assert {e.value for e in EventType} == expected
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_pii_redaction.py tests/unit/test_audit_log.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/security/pii_redaction.py`**

```python
import logging
import re

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.]+\b")
_PHONE = re.compile(r"(?:\+1[\s.-]?)?\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
_ADDRESS = re.compile(
    r"\b\d{1,5}\s+[A-Z][a-zA-Z]*(?:\s+[A-Z][a-zA-Z]*)*\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr)\b",
    re.IGNORECASE,
)


def redact(text: str) -> str:
    redacted = _EMAIL.sub("[EMAIL]", text)
    redacted = _PHONE.sub("[PHONE]", redacted)
    return _ADDRESS.sub("[ADDRESS]", redacted)


class RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def configure_logging(level: str = "INFO") -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter("%(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
```

- [ ] **Step 4: Implement `app/security/audit_log.py`**

```python
from enum import Enum
from typing import Any

from app.security.pii_redaction import redact
from app.tracker.models import AuditEvent
from app.tracker.repository import JobRepository


class EventType(str, Enum):
    JOB_IMPORTED = "job_imported"
    JOB_SCORED = "job_scored"
    PACKET_GENERATED = "packet_generated"
    RESUME_VARIANT_SELECTED = "resume_variant_selected"
    MESSAGE_GENERATED = "message_generated"
    STATUS_CHANGED = "status_changed"
    FOLLOW_UP_DUE = "follow_up_due"
    APPLICATION_MARKED_SUBMITTED = "application_marked_submitted"


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _redact_value(item) for key, item in value.items()}
    return value


class AuditLogger:
    def __init__(self, repository: JobRepository) -> None:
        self.repository = repository

    def record(self, event_type: EventType, job_lead_id: str | None = None, **payload: Any) -> None:
        self.repository.add_audit(
            AuditEvent(
                event_type=event_type.value,
                job_lead_id=job_lead_id,
                payload={key: _redact_value(value) for key, value in payload.items()},
            )
        )
```

- [ ] **Step 5: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_pii_redaction.py tests/unit/test_audit_log.py -v
ruff check . && mypy --strict app/
git add app/security/ tests/unit/
git commit -m "feat: PII redaction and append-only audit log"
```

---

### Task 15: LLM Provider Protocol and Prompts

**REQUIRED SKILL:** invoke the `claude-api` skill before writing any Anthropic SDK code. Do not write the client call from memory — model IDs and parameter names must come from that skill.

**Files:**
- Create: `app/llm/__init__.py`, `app/llm/provider.py`, `app/llm/prompts.py`, `app/llm/structured_outputs.py`
- Test: `tests/unit/test_llm_provider.py`

**Interfaces:**
- Consumes: `Settings`, `ParsedJob`, `FitResult`, `ResumeVariant`, `LLMEnhancement`
- Produces: `LLMUnavailable(Exception)`, `LLMProvider` (Protocol with `complete_text(prompt: str) -> str` and `complete_structured(prompt: str, schema: type[T]) -> T`), `NullProvider`, `AnthropicProvider`, `OpenAIProvider`, `get_provider(settings: Settings) -> LLMProvider`; `enhancement_prompt(job, fit, variant) -> str`, `recruiter_message_prompt(...) -> str`, `cover_letter_prompt(...) -> str`.

- [ ] **Step 1: Write the failing test**

The `FakeProvider` here is a test double for an *external* boundary, which the hermetic-tests rule permits.

```python
import pytest

from app.config.settings import Settings
from app.domain.enums import Grade
from app.domain.job import ParsedJob
from app.domain.scoring import FitResult
from app.domain.variants import LLMEnhancement
from app.llm.provider import LLMUnavailable, NullProvider, get_provider
from app.llm.prompts import enhancement_prompt


def test_null_provider_raises_on_text():
    with pytest.raises(LLMUnavailable):
        NullProvider().complete_text("anything")


def test_null_provider_raises_on_structured():
    with pytest.raises(LLMUnavailable):
        NullProvider().complete_structured("anything", LLMEnhancement)


def test_get_provider_returns_null_when_no_key_configured():
    assert isinstance(get_provider(Settings(_env_file=None)), NullProvider)


def test_get_provider_returns_anthropic_when_key_present():
    provider = get_provider(Settings(_env_file=None, anthropic_api_key="sk-test"))
    assert type(provider).__name__ == "AnthropicProvider"


def test_enhancement_prompt_contains_job_and_score_context():
    job = ParsedJob(role_title="AI QA Engineer", description_raw="raw text", description_clean="clean text")
    fit = FitResult(total=88, grade=Grade.A, components=[])
    prompt = enhancement_prompt(job, fit, variant_name="AI Quality Engineer / LLM Evaluation")
    assert "AI QA Engineer" in prompt
    assert "88" in prompt
    assert "AI Quality Engineer" in prompt


def test_enhancement_prompt_forbids_fabrication_and_scoring():
    prompt = enhancement_prompt(
        ParsedJob(description_raw="r", description_clean="c"),
        FitResult(total=50, grade=Grade.D, components=[]),
        variant_name="Senior SDET / QA Automation",
    )
    lowered = prompt.lower()
    assert "do not fabricate" in lowered
    assert "do not assign" in lowered or "do not score" in lowered
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_llm_provider.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/llm/provider.py`**

Consult the `claude-api` skill for the current model ID and client signature before filling in `AnthropicProvider`.

```python
import json
from typing import Protocol, TypeVar

from pydantic import BaseModel

from app.config.settings import Settings

T = TypeVar("T", bound=BaseModel)


class LLMUnavailable(Exception):
    """Raised when no LLM is configured or the provider call fails."""


class LLMProvider(Protocol):
    def complete_text(self, prompt: str) -> str: ...
    def complete_structured(self, prompt: str, schema: type[T]) -> T: ...


class NullProvider:
    def complete_text(self, prompt: str) -> str:
        raise LLMUnavailable("No LLM provider configured")

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        raise LLMUnavailable("No LLM provider configured")


class AnthropicProvider:
    def __init__(self, api_key: str, model: str = "claude-sonnet-5") -> None:
        from anthropic import Anthropic

        self._client = Anthropic(api_key=api_key)
        self._model = model

    def complete_text(self, prompt: str) -> str:
        try:
            response = self._client.messages.create(
                model=self._model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise LLMUnavailable(str(exc)) from exc
        block = response.content[0]
        return block.text if hasattr(block, "text") else ""

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        instruction = (
            f"{prompt}\n\nReturn only valid JSON matching this schema, with no prose "
            f"and no markdown fences:\n{json.dumps(schema.model_json_schema())}"
        )
        raw = self.complete_text(instruction).strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1].removeprefix("json").strip()
        try:
            return schema.model_validate_json(raw)
        except Exception as exc:
            raise LLMUnavailable(f"Could not parse structured response: {exc}") from exc


class OpenAIProvider:
    def __init__(self, api_key: str, model: str = "gpt-4o") -> None:
        from openai import OpenAI

        self._client = OpenAI(api_key=api_key)
        self._model = model

    def complete_text(self, prompt: str) -> str:
        try:
            response = self._client.chat.completions.create(
                model=self._model,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:
            raise LLMUnavailable(str(exc)) from exc
        return response.choices[0].message.content or ""

    def complete_structured(self, prompt: str, schema: type[T]) -> T:
        instruction = (
            f"{prompt}\n\nReturn only valid JSON matching this schema:\n"
            f"{json.dumps(schema.model_json_schema())}"
        )
        try:
            return schema.model_validate_json(self.complete_text(instruction).strip())
        except Exception as exc:
            raise LLMUnavailable(f"Could not parse structured response: {exc}") from exc


def get_provider(settings: Settings) -> LLMProvider:
    if not settings.has_llm:
        return NullProvider()
    if settings.llm_provider == "anthropic" and settings.anthropic_api_key:
        return AnthropicProvider(settings.anthropic_api_key)
    if settings.llm_provider == "openai" and settings.openai_api_key:
        return OpenAIProvider(settings.openai_api_key)
    return NullProvider()
```

Note: `openai` is not in the dependency list. `OpenAIProvider` imports it lazily so the package is only required if the user opts in. Document this in the README (Task 23).

- [ ] **Step 4: Implement `app/llm/prompts.py`**

Adapted from handoff-doc §12, with `total_score` and `grade` removed — those come from the rules engine.

```python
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
```

- [ ] **Step 5: Implement `app/llm/structured_outputs.py`**

```python
from app.domain.variants import LLMEnhancement

__all__ = ["LLMEnhancement"]
```

- [ ] **Step 6: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_llm_provider.py -v
ruff check . && mypy --strict app/
git add app/llm/ tests/unit/test_llm_provider.py
git commit -m "feat: pluggable LLM provider with null fallback and prompts"
```

---

### Task 16: Message Templates and Generators

**Files:**
- Create: `templates/recruiter_dm.md`, `templates/cover_letter.md`, `app/documents/recruiter_message_generator.py`, `app/documents/cover_letter_generator.py`
- Test: `tests/unit/test_message_generators.py`

**Interfaces:**
- Consumes: `ParsedJob`, `FitResult`, `ResumeVariant`, `LLMProvider`, `LLMUnavailable`
- Produces: `generate_recruiter_message(job, fit, variant, provider) -> str`, `generate_cover_letter(job, variant, provider) -> str | None`, `top_matches(fit, limit=3) -> list[str]`

The template path is the fallback and must always produce usable output.

- [ ] **Step 1: Write `templates/recruiter_dm.md`**

Transcribed from handoff-doc §13.

```jinja
Hi {{ recruiter_name | default("there") }},

I'm interested in the {{ role_title }} role{% if company %} with {{ company }}{% endif %}. My background is in SDET / QA automation, with hands-on experience across API testing, E2E automation, regression strategy, CI/CD, and fintech-quality workflows.

{% if top_matches %}This role stood out because it combines {{ top_matches | join(", ") }}. {% endif %}I'm currently focused on AI quality engineering, LLM/RAG validation, agent workflow testing, governance evidence, and production-readiness controls.

I'd be glad to discuss how my QA automation and enterprise testing background maps to this engagement.

Best,
JB
```

- [ ] **Step 2: Write `templates/cover_letter.md`**

```jinja
Dear {{ recruiter_name | default("Hiring Team") }},

I'm writing regarding the {{ role_title }} role{% if company %} at {{ company }}{% endif %}.

{{ variant_summary }}

{% if top_matches %}My most relevant overlap with this posting: {{ top_matches | join(", ") }}.{% endif %} I've owned test frameworks end to end, built API and E2E automation suites, and worked in regulated fintech environments where release evidence and audit readiness matter.

I'd welcome the chance to discuss how this background applies to your team's needs.

Best regards,
JB
```

- [ ] **Step 3: Write the failing test**

```python
import pytest

from app.domain.enums import Grade
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult
from app.documents.recruiter_message_generator import generate_recruiter_message, top_matches
from app.documents.cover_letter_generator import generate_cover_letter
from app.documents.resume_variant_selector import load_variants
from app.llm.provider import LLMUnavailable, NullProvider


class FakeProvider:
    def __init__(self, text: str = "LLM-written message") -> None:
        self.text = text

    def complete_text(self, prompt: str) -> str:
        return self.text

    def complete_structured(self, prompt, schema):
        raise LLMUnavailable("not used")


JOB = ParsedJob(
    role_title="AI Quality Engineer", company="Acme",
    description_raw="r", description_clean="c",
    matched_skills={"ai_llm": ["llm evaluation", "rag"], "qa_sdet": ["playwright"]},
)
FIT = FitResult(
    total=88, grade=Grade.A,
    components=[
        ComponentScore(name="ai_llm", awarded=20, possible=20, reason="direct", matched_terms=["llm evaluation", "rag"]),
        ComponentScore(name="qa_sdet", awarded=15, possible=15, reason="strong", matched_terms=["playwright"]),
    ],
)


def test_falls_back_to_template_when_llm_unavailable():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], NullProvider())
    assert "AI Quality Engineer" in message
    assert "Acme" in message
    assert "JB" in message


def test_uses_llm_output_when_available():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], FakeProvider())
    assert message == "LLM-written message"


def test_template_message_stays_under_word_limit():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], NullProvider())
    assert len(message.split()) <= 160


def test_top_matches_returns_highest_scoring_terms_first():
    matches = top_matches(FIT, limit=3)
    assert matches[0] in ("llm evaluation", "rag")
    assert len(matches) <= 3


def test_cover_letter_falls_back_to_template():
    letter = generate_cover_letter(JOB, load_variants()[0], NullProvider())
    assert letter is not None
    assert "AI Quality Engineer" in letter


def test_generated_text_contains_no_fabricated_credentials():
    message = generate_recruiter_message(JOB, FIT, load_variants()[0], NullProvider())
    for forbidden in ["PhD", "certified", "10 years", "Master's"]:
        assert forbidden.lower() not in message.lower()
```

- [ ] **Step 4: Run test to verify it fails**

Run: `pytest tests/unit/test_message_generators.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 5: Implement `app/documents/recruiter_message_generator.py`**

```python
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.domain.job import ParsedJob
from app.domain.scoring import FitResult
from app.domain.variants import ResumeVariant
from app.llm.prompts import recruiter_message_prompt
from app.llm.provider import LLMProvider, LLMUnavailable

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"

_env = Environment(
    loader=FileSystemLoader(TEMPLATES_DIR),
    autoescape=select_autoescape(default=False),
    trim_blocks=True,
    lstrip_blocks=True,
)


def top_matches(fit: FitResult, limit: int = 3) -> list[str]:
    ranked = sorted(fit.components, key=lambda c: c.awarded, reverse=True)
    terms: list[str] = []
    for component in ranked:
        for term in component.matched_terms:
            if term not in terms:
                terms.append(term)
            if len(terms) == limit:
                return terms
    return terms


def generate_recruiter_message(
    job: ParsedJob, fit: FitResult, variant: ResumeVariant, provider: LLMProvider
) -> str:
    matches = top_matches(fit)
    try:
        return provider.complete_text(recruiter_message_prompt(job, matches)).strip()
    except LLMUnavailable:
        template = _env.get_template("recruiter_dm.md")
        return template.render(
            role_title=job.role_title or "this role",
            company=job.company,
            top_matches=matches,
        ).strip()
```

- [ ] **Step 6: Implement `app/documents/cover_letter_generator.py`**

```python
from app.domain.job import ParsedJob
from app.domain.variants import ResumeVariant
from app.documents.recruiter_message_generator import _env
from app.llm.prompts import cover_letter_prompt
from app.llm.provider import LLMProvider, LLMUnavailable


def generate_cover_letter(
    job: ParsedJob, variant: ResumeVariant, provider: LLMProvider
) -> str | None:
    try:
        return provider.complete_text(cover_letter_prompt(job, variant.summary)).strip()
    except LLMUnavailable:
        template = _env.get_template("cover_letter.md")
        return template.render(
            role_title=job.role_title or "this role",
            company=job.company,
            variant_summary=variant.summary,
            top_matches=[],
        ).strip()
```

- [ ] **Step 7: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_message_generators.py -v
ruff check . && mypy --strict app/
git add templates/ app/documents/ tests/unit/test_message_generators.py
git commit -m "feat: recruiter message and cover letter generators with template fallback"
```

---

### Task 17: Application Packet Assembly and Export

**Files:**
- Create: `templates/application_packet.md`, `app/documents/application_packet.py`
- Test: `tests/unit/test_application_packet.py`

**Interfaces:**
- Consumes: everything from Tasks 9–16
- Produces: `PacketContent` (Pydantic: `job`, `fit`, `variant`, `choice`, `red_flags`, `recruiter_message`, `cover_letter`, `enhancement`, `follow_up_date`, `created_at`), `build_packet(...) -> PacketContent`, `render_packet(content) -> str`, `export_packet(content, output_dir) -> Path`, `packet_filename(job, created_on) -> str`

- [ ] **Step 1: Write the failing test**

```python
from datetime import date

from app.domain.enums import Grade, RiskLevel
from app.domain.job import ParsedJob
from app.domain.scoring import ComponentScore, FitResult, RedFlagResult
from app.documents.application_packet import (
    build_packet, export_packet, packet_filename, render_packet,
)
from app.documents.resume_variant_selector import load_variants, select_variant
from app.llm.provider import NullProvider

JOB = ParsedJob(
    role_title="AI Quality & Governance Engineer", company="Right Skale",
    description_raw="r", description_clean="c",
    matched_skills={"ai_llm": ["llm evaluation", "ai governance"]},
)
FIT = FitResult(
    total=91, grade=Grade.A,
    components=[
        ComponentScore(name="work_type", awarded=20, possible=20, reason="W2 contract"),
        ComponentScore(name="ai_llm", awarded=20, possible=20, reason="direct target match",
                       matched_terms=["llm evaluation", "ai governance"]),
    ],
)


def build(**overrides):
    variants = load_variants()
    kwargs = dict(
        job=JOB, fit=FIT, variants=variants,
        choice=select_variant(JOB, FIT, variants),
        red_flags=RedFlagResult(),
        provider=NullProvider(),
        created_on=date(2026, 8, 1),
    )
    kwargs.update(overrides)
    return build_packet(**kwargs)


def test_filename_matches_spec_format():
    name = packet_filename(JOB, date(2026, 8, 1))
    assert name == "2026-08-01_right-skale_ai-quality-governance-engineer_application-packet.md"


def test_filename_handles_missing_company():
    job = ParsedJob(role_title="SDET", company=None, description_raw="r", description_clean="c")
    assert packet_filename(job, date(2026, 8, 1)) == "2026-08-01_unknown-company_sdet_application-packet.md"


def test_packet_contains_all_ten_spec_sections():
    rendered = render_packet(build())
    for heading in [
        "Job Summary", "Fit Score", "Recommended Resume Variant", "Tailored Summary",
        "Skills to Emphasize", "Risk", "Recruiter Message", "Manual Application Checklist",
        "Follow-Up",
    ]:
        assert heading in rendered


def test_packet_renders_component_breakdown_table():
    rendered = render_packet(build())
    assert "work_type" in rendered
    assert "20" in rendered
    assert "W2 contract" in rendered


def test_follow_up_date_is_five_business_days_out_and_marked_provisional():
    content = build()
    assert content.follow_up_date == date(2026, 8, 10)
    assert "provisional" in render_packet(content).lower()


def test_checklist_states_the_user_applies_manually():
    rendered = render_packet(build()).lower()
    assert "manually" in rendered


def test_export_writes_file_and_returns_path(tmp_path):
    path = export_packet(build(), tmp_path)
    assert path.exists()
    assert path.parent == tmp_path
    assert "Fit Score" in path.read_text()


def test_packet_generation_works_with_no_llm():
    rendered = render_packet(build(provider=NullProvider()))
    assert "JB" in rendered
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_application_packet.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Write `templates/application_packet.md`**

```jinja
# Application Packet: {{ job.role_title | default("Unknown Role") }}

**Company:** {{ job.company | default("Unknown") }}
**Location:** {{ job.location | default("Not stated") }} ({{ job.remote_status.value }})
**Contract type:** {{ job.contract_type.value }}
**Compensation:** {{ job.compensation.text | default("Not listed") }}
**Created:** {{ created_at }}

## Job Summary

{{ summary }}

## Fit Score: {{ fit.total }}/100 (Grade {{ fit.grade.value }})

| Component | Awarded | Possible | Reason | Matched terms |
|---|---|---|---|---|
{% for c in fit.components %}
| {{ c.name }} | {{ c.awarded }} | {{ c.possible }} | {{ c.reason }} | {{ c.matched_terms | join(", ") }} |
{% endfor %}

## Recommended Resume Variant

**{{ choice.variant_name }}** — {{ choice.rationale }}
{% if choice.runner_up %}Runner-up: {{ choice.runner_up }}{% endif %}

## Tailored Summary

{{ tailored_summary }}

## Skills to Emphasize

{% for skill in skills_to_emphasize %}
- {{ skill }}
{% endfor %}

## Risk and Gap Notes

**Risk level:** {{ red_flags.risk_level.value }} — **Recommendation:** {{ red_flags.recommendation.value }}

{% if red_flags.red_flags %}
{% for flag in red_flags.red_flags %}
- {{ flag }}
{% endfor %}
{% else %}
No red flags detected.
{% endif %}

{% if weak_points %}
### Weak points
{% for point in weak_points %}
- {{ point }}
{% endfor %}
{% endif %}

## Recruiter Message

{{ recruiter_message }}

{% if cover_letter %}
## Cover Letter

{{ cover_letter }}
{% endif %}

## Manual Application Checklist

- [ ] Review every generated line above for factual accuracy
- [ ] Confirm the posting is still open
- [ ] Attach the {{ choice.variant_name }} resume variant
- [ ] Submit the application **manually** on the employer's site
- [ ] Mark this job as `applied` via `python -m app` once submitted

## Follow-Up

Provisional follow-up date: **{{ follow_up_date }}** (5 business days from packet creation).
This is recalculated from the real application date when status moves to `applied`.
```

- [ ] **Step 4: Implement `app/documents/application_packet.py`**

```python
import re
from datetime import date, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from app.domain.job import ParsedJob
from app.domain.scoring import FitResult, RedFlagResult
from app.domain.variants import LLMEnhancement, ResumeVariant, VariantChoice
from app.documents.cover_letter_generator import generate_cover_letter
from app.documents.recruiter_message_generator import _env, generate_recruiter_message
from app.llm.prompts import enhancement_prompt
from app.llm.provider import LLMProvider, LLMUnavailable
from app.tracker.status_manager import business_days_after

_SLUG = re.compile(r"[^a-z0-9]+")


def _slug(value: str | None, fallback: str) -> str:
    text = (value or fallback).lower()
    return _SLUG.sub("-", text).strip("-") or fallback


def packet_filename(job: ParsedJob, created_on: date) -> str:
    company = _slug(job.company, "unknown-company")
    role = _slug(job.role_title, "unknown-role")
    return f"{created_on.isoformat()}_{company}_{role}_application-packet.md"


class PacketContent(BaseModel):
    job: ParsedJob
    fit: FitResult
    variant: ResumeVariant
    choice: VariantChoice
    red_flags: RedFlagResult
    recruiter_message: str
    cover_letter: str | None = None
    enhancement: LLMEnhancement = Field(default_factory=LLMEnhancement)
    follow_up_date: date
    created_at: datetime = Field(default_factory=datetime.now)


def build_packet(
    job: ParsedJob,
    fit: FitResult,
    variants: tuple[ResumeVariant, ...] | list[ResumeVariant],
    choice: VariantChoice,
    red_flags: RedFlagResult,
    provider: LLMProvider,
    created_on: date | None = None,
    include_cover_letter: bool = False,
) -> PacketContent:
    created = created_on or date.today()
    variant = next(v for v in variants if v.id == choice.variant_id)

    try:
        enhancement = provider.complete_structured(
            enhancement_prompt(job, fit, choice.variant_name), LLMEnhancement
        )
    except LLMUnavailable:
        enhancement = LLMEnhancement()

    return PacketContent(
        job=job,
        fit=fit,
        variant=variant,
        choice=choice,
        red_flags=red_flags,
        recruiter_message=generate_recruiter_message(job, fit, variant, provider),
        cover_letter=generate_cover_letter(job, variant, provider) if include_cover_letter else None,
        enhancement=enhancement,
        follow_up_date=business_days_after(created, 5),
    )


def render_packet(content: PacketContent) -> str:
    template = _env.get_template("application_packet.md")
    matched = [term for c in content.fit.components for term in c.matched_terms]
    return template.render(
        job=content.job,
        fit=content.fit,
        choice=content.choice,
        red_flags=content.red_flags,
        summary=content.enhancement.summary or content.job.description_clean[:400],
        tailored_summary=content.enhancement.suggested_positioning or content.variant.summary,
        skills_to_emphasize=sorted(set(matched) & {s.lower() for s in content.variant.skill_emphasis})
        or content.variant.skill_emphasis[:6],
        weak_points=content.enhancement.weak_points,
        recruiter_message=content.recruiter_message,
        cover_letter=content.cover_letter,
        follow_up_date=content.follow_up_date.isoformat(),
        created_at=content.created_at.strftime("%Y-%m-%d %H:%M"),
    )


def export_packet(content: PacketContent, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / packet_filename(content.job, content.created_at.date())
    path.write_text(render_packet(content))
    return path
```

- [ ] **Step 5: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_application_packet.py -v
ruff check . && mypy --strict app/
git add templates/application_packet.md app/documents/application_packet.py tests/unit/test_application_packet.py
git commit -m "feat: application packet assembly and markdown export"
```

---

### Task 18: Manual Ingest, Source Normalizer, and Dedupe

**Files:**
- Create: `app/ingest/__init__.py`, `app/ingest/manual_import.py`, `app/ingest/source_normalizer.py`, `app/ingest/dedupe.py`
- Test: `tests/unit/test_manual_import.py`, `tests/unit/test_dedupe.py`

**Interfaces:**
- Consumes: `RawSource`, `JobRepository`
- Produces: `import_from_file(path: Path) -> RawSource`, `import_from_stdin(stream) -> RawSource`, `normalize_source(url: str | None) -> str`, `duplicate_key(company, role_title, source_url) -> str`, `find_existing(repo, job: ParsedJob, source_url) -> JobLead | None`

- [ ] **Step 1: Write the failing tests**

`tests/unit/test_manual_import.py`:
```python
import io

import pytest

from app.ingest.manual_import import import_from_file, import_from_stdin
from app.ingest.source_normalizer import normalize_source


def test_import_from_file_reads_text(tmp_path):
    path = tmp_path / "job.txt"
    path.write_text("Senior SDET\nRemote US\n$70/hr")
    raw = import_from_file(path)
    assert "Senior SDET" in raw.raw_text
    assert raw.source == "manual_file"


def test_import_from_file_raises_on_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        import_from_file(tmp_path / "nope.txt")


def test_import_from_file_raises_on_empty_file(tmp_path):
    path = tmp_path / "empty.txt"
    path.write_text("   \n  ")
    with pytest.raises(ValueError, match="empty"):
        import_from_file(path)


def test_import_from_stdin_reads_stream():
    raw = import_from_stdin(io.StringIO("AI QA Engineer\nCharlotte, NC"))
    assert raw.source == "manual_paste"
    assert "AI QA Engineer" in raw.raw_text


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://boards.greenhouse.io/acme/jobs/123", "greenhouse"),
        ("https://jobs.lever.co/acme/abc", "lever"),
        ("https://www.linkedin.com/jobs/view/123", "linkedin"),
        ("https://www.indeed.com/viewjob?jk=1", "indeed"),
        ("https://www.dice.com/job/detail/1", "dice"),
        ("https://acme.com/careers/1", "acme.com"),
        (None, "manual"),
    ],
)
def test_normalize_source(url, expected):
    assert normalize_source(url) == expected
```

`tests/unit/test_dedupe.py`:
```python
from app.domain.job import ParsedJob
from app.ingest.dedupe import duplicate_key, find_existing
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def test_key_is_stable_and_case_insensitive():
    assert duplicate_key("Acme", "SDET", "https://x/1") == duplicate_key("acme", "sdet", "https://x/1")


def test_key_differs_for_different_roles():
    assert duplicate_key("Acme", "SDET", None) != duplicate_key("Acme", "QA Lead", None)


def test_find_existing_detects_prior_import(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        repo.add(JobLead(source="manual", company="Acme", role_title="SDET",
                         source_url="https://x/1", description_raw="r", description_clean="c"))
        job = ParsedJob(company="Acme", role_title="SDET", description_raw="r", description_clean="c")
        assert find_existing(repo, job, "https://x/1") is not None


def test_find_existing_returns_none_for_new_job(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        repo = JobRepository(session)
        job = ParsedJob(company="New Co", role_title="SDET", description_raw="r", description_clean="c")
        assert find_existing(repo, job, None) is None
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `pytest tests/unit/test_manual_import.py tests/unit/test_dedupe.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/ingest/manual_import.py`**

```python
from pathlib import Path
from typing import TextIO

from app.domain.job import RawSource


def import_from_file(path: Path) -> RawSource:
    if not path.exists():
        raise FileNotFoundError(f"No such job file: {path}")
    text = path.read_text()
    if not text.strip():
        raise ValueError(f"Job file is empty: {path}")
    return RawSource(source="manual_file", raw_text=text)


def import_from_stdin(stream: TextIO) -> RawSource:
    text = stream.read()
    if not text.strip():
        raise ValueError("No job description received on stdin")
    return RawSource(source="manual_paste", raw_text=text)
```

- [ ] **Step 4: Implement `app/ingest/source_normalizer.py`**

```python
from urllib.parse import urlparse

_KNOWN_BOARDS = {
    "greenhouse.io": "greenhouse",
    "lever.co": "lever",
    "linkedin.com": "linkedin",
    "indeed.com": "indeed",
    "dice.com": "dice",
    "myworkdayjobs.com": "workday",
    "ashbyhq.com": "ashby",
}


def normalize_source(url: str | None) -> str:
    if not url:
        return "manual"
    host = (urlparse(url).hostname or "").lower().removeprefix("www.")
    for domain, name in _KNOWN_BOARDS.items():
        if host.endswith(domain):
            return name
    return host or "manual"
```

- [ ] **Step 5: Implement `app/ingest/dedupe.py`**

```python
import hashlib

from app.domain.job import ParsedJob
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def duplicate_key(company: str | None, role_title: str | None, source_url: str | None) -> str:
    parts = [(company or "").strip().lower(), (role_title or "").strip().lower(), (source_url or "").strip().lower()]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def find_existing(repo: JobRepository, job: ParsedJob, source_url: str | None) -> JobLead | None:
    return repo.find_duplicate(job.company, job.role_title, source_url)
```

- [ ] **Step 6: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_manual_import.py tests/unit/test_dedupe.py -v
ruff check . && mypy --strict app/
git add app/ingest/ tests/unit/
git commit -m "feat: manual ingest, source normalizer, and dedupe"
```

---

### Task 19: URL Ingest with Graceful Fallback

**Files:**
- Create: `app/ingest/job_url_parser.py`
- Test: `tests/unit/test_job_url_parser.py`

**Interfaces:**
- Consumes: `RawSource`, `normalize_source`
- Produces: `FetchBlocked(Exception)`, `ThinExtraction(Exception)`, `MIN_EXTRACTED_CHARS: int`, `is_fetch_allowed(url, opener=None) -> bool`, `import_from_url(url, fetcher=None, extractor=None) -> RawSource`

**Constraint reminder:** this must never bypass a block. If robots.txt disallows the path, or the fetch returns a non-200, or extraction is thin, it raises and the CLI tells the user to paste instead. No retries with spoofed headers, no JS rendering, no CAPTCHA handling.

- [ ] **Step 1: Write the failing test**

`fetcher` and `extractor` are injectable so the tests stay hermetic — no network.

```python
import pytest

from app.ingest.job_url_parser import (
    MIN_EXTRACTED_CHARS, FetchBlocked, ThinExtraction, import_from_url,
)

LONG_TEXT = "Senior SDET contract role. " * 40


def test_returns_raw_source_on_successful_extraction():
    raw = import_from_url(
        "https://boards.greenhouse.io/acme/jobs/1",
        fetcher=lambda url: "<html>ignored</html>",
        extractor=lambda html: LONG_TEXT,
    )
    assert raw.source == "greenhouse"
    assert raw.source_url == "https://boards.greenhouse.io/acme/jobs/1"
    assert "Senior SDET" in raw.raw_text


def test_raises_thin_extraction_when_text_too_short():
    with pytest.raises(ThinExtraction):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: "Apply now",
        )


def test_raises_thin_extraction_when_extractor_returns_none():
    with pytest.raises(ThinExtraction):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: None,
        )


def test_raises_fetch_blocked_when_fetcher_fails():
    def blocked(url: str) -> str:
        raise OSError("403 Forbidden")

    with pytest.raises(FetchBlocked):
        import_from_url("https://www.linkedin.com/jobs/view/1", fetcher=blocked, extractor=lambda h: LONG_TEXT)


def test_error_messages_tell_the_user_to_paste():
    with pytest.raises(ThinExtraction, match="paste"):
        import_from_url(
            "https://example.com/job/1",
            fetcher=lambda url: "<html></html>",
            extractor=lambda html: "short",
        )


def test_min_chars_threshold_is_meaningful():
    assert MIN_EXTRACTED_CHARS >= 200
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/unit/test_job_url_parser.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/ingest/job_url_parser.py`**

```python
import urllib.request
from collections.abc import Callable
from urllib.robotparser import RobotFileParser

from app.domain.job import RawSource
from app.ingest.source_normalizer import normalize_source

MIN_EXTRACTED_CHARS = 300
USER_AGENT = "job-huntress/0.1 (personal job search assistant)"

PASTE_HINT = "Could not read this posting. Copy the description and use `ingest --stdin` instead."


class FetchBlocked(Exception):
    pass


class ThinExtraction(Exception):
    pass


def is_fetch_allowed(url: str) -> bool:
    from urllib.parse import urlparse

    parts = urlparse(url)
    parser = RobotFileParser()
    parser.set_url(f"{parts.scheme}://{parts.netloc}/robots.txt")
    try:
        parser.read()
    except Exception:
        return True
    return parser.can_fetch(USER_AGENT, url)


def _default_fetcher(url: str) -> str:
    if not is_fetch_allowed(url):
        raise FetchBlocked(f"robots.txt disallows fetching {url}. {PASTE_HINT}")
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        return str(response.read().decode("utf-8", errors="replace"))


def _default_extractor(html: str) -> str | None:
    import trafilatura

    return trafilatura.extract(html)


def import_from_url(
    url: str,
    fetcher: Callable[[str], str] | None = None,
    extractor: Callable[[str], str | None] | None = None,
) -> RawSource:
    fetch = fetcher or _default_fetcher
    extract = extractor or _default_extractor

    try:
        html = fetch(url)
    except FetchBlocked:
        raise
    except Exception as exc:
        raise FetchBlocked(f"Could not fetch {url}: {exc}. {PASTE_HINT}") from exc

    text = extract(html)
    if not text or len(text) < MIN_EXTRACTED_CHARS:
        raise ThinExtraction(
            f"Extracted only {len(text or '')} characters from {url}. {PASTE_HINT}"
        )

    return RawSource(source=normalize_source(url), source_url=url, raw_text=text)
```

- [ ] **Step 4: Run tests, ruff, mypy, commit**

```bash
pytest tests/unit/test_job_url_parser.py -v
ruff check . && mypy --strict app/
git add app/ingest/job_url_parser.py tests/unit/test_job_url_parser.py
git commit -m "feat: URL ingest with robots check and paste fallback"
```

---

### Task 20: Services Layer

**Files:**
- Create: `app/services/__init__.py`, `app/services/import_job.py`, `app/services/score_job.py`, `app/services/build_packet.py`
- Test: `tests/integration/__init__.py`, `tests/integration/test_services.py`

**Interfaces:**
- Consumes: everything above
- Produces: `import_and_score(raw: RawSource, repo, provider, rules) -> JobLead`, `rescore(job_id, repo, rules) -> JobLead`, `generate_packet(job_id, repo, provider, output_dir, include_cover_letter=False) -> Path`

- [ ] **Step 1: Write the failing test**

```python
import pytest

from app.domain.enums import ApplicationStatus, Grade
from app.domain.job import RawSource
from app.llm.provider import NullProvider
from app.scoring.scoring_rules import load_rules
from app.services.build_packet import generate_packet
from app.services.import_job import import_and_score
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.repository import JobRepository

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid, 2 days onsite. W2 contract.
Rate: $75/hr
You will own LLM evaluation, RAG validation, and hallucination testing. Playwright and API
testing experience required. CI/CD via GitHub Actions. Fintech client, SOC 2 environment.
"""


@pytest.fixture
def repo(settings):
    engine = create_engine_for(settings)
    init_db(engine)
    with session_scope(engine) as session:
        yield JobRepository(session)


def test_import_and_score_persists_a_graded_lead(repo):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert lead.id
    assert lead.fit_score is not None and lead.fit_score > 0
    assert lead.fit_grade in {g.value for g in Grade}
    assert lead.resume_variant is not None
    assert lead.status is ApplicationStatus.NEW
    assert lead.score_breakdown


def test_high_scoring_job_earns_grade_a(repo):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert lead.fit_grade == "A"


def test_reimporting_the_same_job_returns_the_existing_lead(repo):
    raw = RawSource(source="manual", source_url="https://x/1", raw_text=POSTING)
    first = import_and_score(raw, repo, NullProvider(), load_rules())
    second = import_and_score(raw, repo, NullProvider(), load_rules())
    assert first.id == second.id
    assert len(repo.list()) == 1


def test_generate_packet_writes_a_file_and_records_the_path(repo, tmp_path):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    path = generate_packet(lead.id, repo, NullProvider(), tmp_path)
    assert path.exists()
    assert "Fit Score" in path.read_text()


def test_full_loop_runs_without_an_llm(repo, tmp_path):
    lead = import_and_score(
        RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules()
    )
    assert generate_packet(lead.id, repo, NullProvider(), tmp_path).exists()


def test_audit_events_are_recorded(repo):
    from sqlmodel import select

    from app.tracker.models import AuditEvent

    import_and_score(RawSource(source="manual", raw_text=POSTING), repo, NullProvider(), load_rules())
    events = repo.session.exec(select(AuditEvent)).all()
    recorded = {e.event_type for e in events}
    assert "job_imported" in recorded
    assert "job_scored" in recorded
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/integration/test_services.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/services/import_job.py`**

```python
from app.domain.job import RawSource
from app.documents.resume_variant_selector import load_variants, select_variant
from app.ingest.dedupe import find_existing
from app.llm.provider import LLMProvider
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import ScoringRules
from app.security.audit_log import AuditLogger, EventType
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def import_and_score(
    raw: RawSource, repo: JobRepository, provider: LLMProvider, rules: ScoringRules
) -> JobLead:
    audit = AuditLogger(repo)
    job = parse_job(raw, rules)

    existing = find_existing(repo, job, raw.source_url)
    if existing is not None:
        return existing

    fit = score_job(job, rules)
    flags = detect_red_flags(job, fit, rules)
    choice = select_variant(job, fit, load_variants())

    matched = sorted({term for c in fit.components for term in c.matched_terms})
    lead = JobLead(
        source=raw.source,
        source_url=raw.source_url,
        role_title=job.role_title,
        company=job.company,
        location=job.location,
        remote_status=job.remote_status.value,
        contract_type=job.contract_type.value,
        compensation_text=job.compensation.text,
        min_hourly_rate=job.compensation.min_hourly,
        max_hourly_rate=job.compensation.max_hourly,
        annual_salary_min=job.compensation.annual_min,
        annual_salary_max=job.compensation.annual_max,
        description_raw=job.description_raw,
        description_clean=job.description_clean,
        fit_score=fit.total,
        fit_grade=fit.grade.value,
        resume_variant=choice.variant_id,
        risk_level=flags.risk_level.value,
        red_flags=flags.red_flags,
        matched_keywords=matched,
        score_breakdown=[c.model_dump() for c in fit.components],
    )
    saved = repo.add(lead)

    audit.record(EventType.JOB_IMPORTED, job_lead_id=saved.id, source=raw.source)
    audit.record(EventType.JOB_SCORED, job_lead_id=saved.id, total=fit.total, grade=fit.grade.value)
    audit.record(EventType.RESUME_VARIANT_SELECTED, job_lead_id=saved.id, variant=choice.variant_id)
    return saved
```

- [ ] **Step 4: Implement `app/services/score_job.py`**

```python
from app.domain.job import RawSource
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.scoring_rules import ScoringRules
from app.security.audit_log import AuditLogger, EventType
from app.tracker.models import JobLead
from app.tracker.repository import JobRepository


def rescore(job_id: str, repo: JobRepository, rules: ScoringRules) -> JobLead:
    lead = repo.get(job_id)
    if lead is None:
        raise KeyError(f"No job with id {job_id}")

    job = parse_job(RawSource(source=lead.source, raw_text=lead.description_raw), rules)
    fit = score_job(job, rules)

    lead.fit_score = fit.total
    lead.fit_grade = fit.grade.value
    lead.score_breakdown = [c.model_dump() for c in fit.components]
    updated = repo.update(lead)

    AuditLogger(repo).record(
        EventType.JOB_SCORED, job_lead_id=job_id, total=fit.total, grade=fit.grade.value
    )
    return updated
```

- [ ] **Step 5: Implement `app/services/build_packet.py`**

```python
from pathlib import Path

from app.domain.enums import Grade, Recommendation, RiskLevel
from app.domain.job import RawSource
from app.domain.scoring import ComponentScore, FitResult, RedFlagResult
from app.documents.application_packet import build_packet, export_packet
from app.documents.resume_variant_selector import load_variants, select_variant
from app.llm.provider import LLMProvider
from app.parsing.job_parser import parse_job
from app.scoring.scoring_rules import load_rules
from app.security.audit_log import AuditLogger, EventType
from app.tracker.models import ApplicationPacketRow
from app.tracker.repository import JobRepository


def generate_packet(
    job_id: str,
    repo: JobRepository,
    provider: LLMProvider,
    output_dir: Path,
    include_cover_letter: bool = False,
) -> Path:
    lead = repo.get(job_id)
    if lead is None:
        raise KeyError(f"No job with id {job_id}")

    rules = load_rules()
    job = parse_job(RawSource(source=lead.source, raw_text=lead.description_raw), rules)
    job.company = lead.company
    job.role_title = lead.role_title

    fit = FitResult(
        total=lead.fit_score or 0,
        grade=Grade(lead.fit_grade or "D"),
        components=[ComponentScore.model_validate(c) for c in lead.score_breakdown],
    )
    flags = RedFlagResult(
        red_flags=lead.red_flags,
        risk_level=RiskLevel(lead.risk_level or "low"),
        recommendation=Recommendation.APPLY,
    )

    variants = load_variants()
    choice = select_variant(job, fit, variants)
    content = build_packet(
        job=job, fit=fit, variants=variants, choice=choice, red_flags=flags,
        provider=provider, include_cover_letter=include_cover_letter,
    )
    path = export_packet(content, output_dir)

    repo.add_packet(
        ApplicationPacketRow(
            job_lead_id=lead.id,
            resume_variant=choice.variant_id,
            tailored_summary=content.enhancement.suggested_positioning or content.variant.summary,
            recruiter_message=content.recruiter_message,
            cover_letter=content.cover_letter,
            export_path=str(path),
        )
    )
    audit = AuditLogger(repo)
    audit.record(EventType.PACKET_GENERATED, job_lead_id=lead.id, path=str(path))
    audit.record(EventType.MESSAGE_GENERATED, job_lead_id=lead.id)
    return path
```

- [ ] **Step 6: Run tests, ruff, mypy, commit**

```bash
pytest tests/integration/test_services.py -v
ruff check . && mypy --strict app/
git add app/services/ tests/integration/
git commit -m "feat: services layer wiring the full import-score-packet loop"
```

---

### Task 21: CLI

**Files:**
- Create: `app/__main__.py`, `app/cli.py`
- Test: `tests/integration/test_cli.py`

**Interfaces:**
- Consumes: services layer, `Settings`, `create_engine_for`, `init_db`, `session_scope`
- Produces: `build_parser() -> argparse.ArgumentParser`, `main(argv: list[str] | None = None) -> int`

- [ ] **Step 1: Write the failing test**

```python
from app.cli import main

POSTING = """AI Quality Engineer
Right Skale - Charlotte, NC
Hybrid. W2 contract. Rate: $75/hr
LLM evaluation, RAG validation, hallucination testing. Playwright, API testing, CI/CD.
Fintech client in a SOC 2 environment.
"""


def _write_posting(tmp_path):
    path = tmp_path / "job.txt"
    path.write_text(POSTING)
    return path


def test_ingest_file_prints_score_and_returns_zero(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    code = main(["ingest", "--file", str(_write_posting(tmp_path))])
    output = capsys.readouterr().out
    assert code == 0
    assert "Grade" in output


def test_list_filters_by_status(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    main(["ingest", "--file", str(_write_posting(tmp_path))])
    capsys.readouterr()
    assert main(["list", "--status", "new"]) == 0
    assert "AI Quality Engineer" in capsys.readouterr().out


def test_packet_command_writes_a_file(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    main(["ingest", "--file", str(_write_posting(tmp_path))])
    job_id = capsys.readouterr().out.split("Job ")[1].split()[0]
    assert main(["packet", "--job-id", job_id]) == 0
    assert "application-packet.md" in capsys.readouterr().out


def test_unknown_job_id_returns_nonzero(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert main(["packet", "--job-id", "nope"]) == 1


def test_ingest_url_failure_tells_user_to_paste(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    code = main(["ingest", "--url", "https://nonexistent.invalid/job/1"])
    assert code == 1
    assert "paste" in capsys.readouterr().err.lower()


def test_followups_due_runs_with_no_applied_jobs(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/cli.db")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    assert main(["followups", "--due"]) == 0
```

- [ ] **Step 2: Run test to verify it fails**

Run: `pytest tests/integration/test_cli.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `app/cli.py`**

```python
import argparse
import sys
from datetime import date
from pathlib import Path

from app.config.settings import Settings
from app.domain.enums import ApplicationStatus
from app.ingest.job_url_parser import FetchBlocked, ThinExtraction, import_from_url
from app.ingest.manual_import import import_from_file, import_from_stdin
from app.llm.provider import get_provider
from app.scoring.scoring_rules import load_rules
from app.security.pii_redaction import configure_logging
from app.services.build_packet import generate_packet
from app.services.import_job import import_and_score
from app.services.score_job import rescore
from app.tracker.db import create_engine_for, init_db, session_scope
from app.tracker.repository import JobRepository
from app.tracker.status_manager import transition


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app", description="AI consulting opportunity copilot")
    sub = parser.add_subparsers(dest="command", required=True)

    ingest = sub.add_parser("ingest", help="Import a job posting")
    group = ingest.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", type=Path)
    group.add_argument("--url")
    group.add_argument("--stdin", action="store_true")

    score = sub.add_parser("score", help="Re-score a stored job")
    score.add_argument("--job-id", required=True)

    packet = sub.add_parser("packet", help="Generate an application packet")
    packet.add_argument("--job-id", required=True)
    packet.add_argument("--cover-letter", action="store_true")

    listing = sub.add_parser("list", help="List stored jobs")
    listing.add_argument("--status", choices=[s.value for s in ApplicationStatus])
    listing.add_argument("--grade", choices=["A", "B", "C", "D"])

    status = sub.add_parser("status", help="Update a job's status")
    status.add_argument("--job-id", required=True)
    status.add_argument("--set", required=True, choices=[s.value for s in ApplicationStatus])

    followups = sub.add_parser("followups", help="Show follow-ups")
    followups.add_argument("--due", action="store_true")

    export = sub.add_parser("export", help="Print a stored job as text")
    export.add_argument("--job-id", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings.log_level)

    engine = create_engine_for(settings)
    init_db(engine)
    provider = get_provider(settings)
    rules = load_rules()

    with session_scope(engine) as session:
        repo = JobRepository(session)

        if args.command == "ingest":
            try:
                if args.file:
                    raw = import_from_file(args.file)
                elif args.url:
                    raw = import_from_url(args.url)
                else:
                    raw = import_from_stdin(sys.stdin)
            except (FetchBlocked, ThinExtraction, FileNotFoundError, ValueError) as exc:
                print(str(exc), file=sys.stderr)
                return 1
            lead = import_and_score(raw, repo, provider, rules)
            print(f"Job {lead.id}: {lead.role_title} — {lead.fit_score}/100 Grade {lead.fit_grade}")
            if lead.red_flags:
                print(f"  Red flags: {'; '.join(lead.red_flags)}")
            return 0

        if args.command == "score":
            try:
                lead = rescore(args.job_id, repo, rules)
            except KeyError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Job {lead.id}: {lead.fit_score}/100 Grade {lead.fit_grade}")
            for component in lead.score_breakdown:
                print(f"  {component['name']}: {component['awarded']}/{component['possible']} — {component['reason']}")
            return 0

        if args.command == "packet":
            try:
                path = generate_packet(
                    args.job_id, repo, provider,
                    settings.data_dir / "application_packets",
                    include_cover_letter=args.cover_letter,
                )
            except KeyError as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Wrote {path}")
            print("Review it, then apply manually. This tool never submits applications.")
            return 0

        if args.command == "list":
            status = ApplicationStatus(args.status) if args.status else None
            for lead in repo.list(status=status, grade=args.grade):
                print(f"{lead.id}  {lead.fit_grade}  {lead.fit_score:>3}  {lead.role_title} — {lead.company or '?'}")
            return 0

        if args.command == "status":
            lead = repo.get(args.job_id)
            if lead is None:
                print(f"No job with id {args.job_id}", file=sys.stderr)
                return 1
            try:
                repo.update(transition(lead, ApplicationStatus(args.set)))
            except Exception as exc:
                print(str(exc), file=sys.stderr)
                return 1
            print(f"Job {lead.id} is now {lead.status.value}")
            return 0

        if args.command == "followups":
            today = date.today()
            for lead in repo.list(status=ApplicationStatus.APPLIED):
                if lead.follow_up_date and (not args.due or lead.follow_up_date <= today):
                    print(f"{lead.id}  due {lead.follow_up_date}  {lead.role_title} — {lead.company or '?'}")
            return 0

        if args.command == "export":
            lead = repo.get(args.job_id)
            if lead is None:
                print(f"No job with id {args.job_id}", file=sys.stderr)
                return 1
            print(lead.description_clean)
            return 0

    return 0
```

- [ ] **Step 4: Implement `app/__main__.py`**

```python
import sys

from app.cli import main

if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: Run tests, ruff, mypy, commit**

```bash
pytest tests/integration/test_cli.py -v
ruff check . && mypy --strict app/
git add app/cli.py app/__main__.py tests/integration/test_cli.py
git commit -m "feat: CLI covering ingest, score, packet, list, status, followups, export"
```

---

### Task 22: Regression Fixtures and Golden Score Snapshots

**Files:**
- Create: `tests/fixtures/jobs/*.txt` (9 files), `tests/fixtures/expected_scores.json`
- Create: `tests/regression/__init__.py`, `tests/regression/test_golden_scores.py`
- Test: same

**Interfaces:**
- Consumes: `parse_job`, `score_job`, `detect_red_flags`, `select_variant`
- Produces: the committed regression corpus

Write realistic postings of 150–400 words each. The nine filenames, from handoff-doc §18:
`ai_qa_engineer.txt`, `llm_evaluation_consultant.txt`, `ai_governance_consultant.txt`,
`agentic_ai_security_consultant.txt`, `generic_ml_engineer.txt`, `senior_sdet.txt`,
`low_quality_spam.txt`, `underpaid_role.txt`, `out_of_location.txt`.

- [ ] **Step 1: Write the nine fixture postings**

Each must contain enough signal to hit its target grade. Guidance per file:

- `ai_qa_engineer.txt` — W2 contract, remote US, $75/hr, LLM evaluation + RAG + hallucination testing, Playwright, API testing, CI/CD, fintech. Target **A**.
- `llm_evaluation_consultant.txt` — consulting engagement, remote US, $90/hr, LLM evaluation, RAGAS, DeepEval, LangSmith, prompt engineering, test strategy. Target **A**.
- `ai_governance_consultant.txt` — 1099, hybrid Charlotte NC, $80/hr, AI governance, model risk, responsible AI, SOC 2, NIST, audit evidence, compliance. Target **A** or **B**.
- `agentic_ai_security_consultant.txt` — contract, remote US, $85/hr, prompt injection, agentic AI, OWASP, security testing, multi-agent. Target **A** or **B**.
- `senior_sdet.txt` — W2 contract, hybrid Greenville SC, $60/hr, Playwright, Cypress, API testing, CI/CD, regression testing, no AI content. Target **B**.
- `generic_ml_engineer.txt` — full-time permanent, onsite Seattle WA, $160,000/yr, PyTorch, model training, machine learning, no QA content. Target **C** or **D**.
- `low_quality_spam.txt` — no company name, "$500 training fee", requests bank details, buzzword stuffing. Target **D** + `risk_level == high`.
- `underpaid_role.txt` — contract, remote US, $28/hr, some Playwright and AI mentions. Target **D**.
- `out_of_location.txt` — full-time, onsite San Francisco CA, relocation required, no remote. Target **D**.

- [ ] **Step 2: Write the failing test**

```python
import json
from pathlib import Path

import pytest

from app.domain.job import RawSource
from app.documents.resume_variant_selector import load_variants, select_variant
from app.parsing.job_parser import parse_job
from app.scoring.fit_score import score_job
from app.scoring.red_flags import detect_red_flags
from app.scoring.scoring_rules import load_rules

FIXTURES = Path(__file__).parent.parent / "fixtures" / "jobs"
EXPECTED = json.loads((Path(__file__).parent.parent / "fixtures" / "expected_scores.json").read_text())


def evaluate(name: str):
    rules = load_rules()
    job = parse_job(RawSource(source="fixture", raw_text=(FIXTURES / name).read_text()), rules)
    fit = score_job(job, rules)
    return job, fit, rules


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_fixture_earns_its_expected_grade(name):
    _, fit, _ = evaluate(name)
    assert fit.grade.value in EXPECTED[name]["allowed_grades"], (
        f"{name} scored {fit.total} (grade {fit.grade.value}); "
        f"expected one of {EXPECTED[name]['allowed_grades']}"
    )


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_fixture_score_is_stable_across_runs(name):
    _, first, _ = evaluate(name)
    _, second, _ = evaluate(name)
    assert first.total == second.total


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_every_fixture_produces_a_full_explanation(name):
    _, fit, _ = evaluate(name)
    assert len(fit.components) == 6
    assert all(c.reason for c in fit.components)
    assert fit.total == sum(c.awarded for c in fit.components)


def test_spam_posting_is_high_risk():
    job, fit, rules = evaluate("low_quality_spam.txt")
    result = detect_red_flags(job, fit, rules)
    assert result.risk_level.value == "high"
    assert result.recommendation.value == "skip"


def test_underpaid_role_is_flagged():
    job, fit, rules = evaluate("underpaid_role.txt")
    assert any("below" in flag.lower() for flag in detect_red_flags(job, fit, rules).red_flags)


@pytest.mark.parametrize("name,expected_variant", [
    ("ai_qa_engineer.txt", "ai_quality"),
    ("senior_sdet.txt", "senior_sdet"),
    ("agentic_ai_security_consultant.txt", "ai_security"),
    ("ai_governance_consultant.txt", "ai_governance"),
])
def test_variant_recommendation_matches_expectation(name, expected_variant):
    job, fit, _ = evaluate(name)
    assert select_variant(job, fit, load_variants()).variant_id == expected_variant
```

- [ ] **Step 3: Write `tests/fixtures/expected_scores.json`**

```json
{
  "ai_qa_engineer.txt": {"allowed_grades": ["A"]},
  "llm_evaluation_consultant.txt": {"allowed_grades": ["A"]},
  "ai_governance_consultant.txt": {"allowed_grades": ["A", "B"]},
  "agentic_ai_security_consultant.txt": {"allowed_grades": ["A", "B"]},
  "senior_sdet.txt": {"allowed_grades": ["B"]},
  "generic_ml_engineer.txt": {"allowed_grades": ["C", "D"]},
  "low_quality_spam.txt": {"allowed_grades": ["D"]},
  "underpaid_role.txt": {"allowed_grades": ["D"]},
  "out_of_location.txt": {"allowed_grades": ["D"]}
}
```

- [ ] **Step 4: Run the regression suite**

Run: `pytest tests/regression/ -v`
Expected: all PASS.

**If a fixture misses its grade,** fix the fixture text first — it means the posting lacks the signal it was meant to carry. Only tune `config/scoring_rules.yml` if two or more fixtures disagree with the intent of handoff-doc §9, and note the change in the commit message.

- [ ] **Step 5: Commit**

```bash
git add tests/fixtures/ tests/regression/
git commit -m "test: golden regression corpus of nine job postings"
```

---

### Task 23: README and Full-Suite Verification

**Files:**
- Modify: `README.md`
- Create: `data/.gitkeep` directories

**REQUIRED SKILL:** invoke `superpowers:verification-before-completion` before claiming this task done.

- [ ] **Step 1: Create data directory placeholders**

```bash
mkdir -p data/resumes/variants data/job_posts data/exports data/application_packets
touch data/resumes/variants/.gitkeep data/job_posts/.gitkeep data/exports/.gitkeep data/application_packets/.gitkeep
```

- [ ] **Step 2: Write `README.md`**

Cover the handoff-doc §24 sections in this order: project purpose; what the tool does; **what the tool does not do** (the full §4 list, stated plainly); setup; environment variables (noting all are optional and that `openai` must be installed separately to use `LLM_PROVIDER=openai`); CLI usage with a worked example for every command in Task 21; data privacy notes; safe automation boundaries; example workflow (handoff-doc §25); testing instructions.

The "does not do" section must appear **above** the setup instructions — a reader should hit the boundaries before they hit the install command.

- [ ] **Step 3: Run the complete verification sweep**

```bash
pytest --cov=app --cov-report=term-missing
ruff check .
mypy --strict app/
```
Expected: all tests pass; ruff and mypy clean.

- [ ] **Step 4: Verify the no-API-key path by hand**

```bash
env -u ANTHROPIC_API_KEY -u OPENAI_API_KEY python -m app ingest --file tests/fixtures/jobs/ai_qa_engineer.txt
env -u ANTHROPIC_API_KEY -u OPENAI_API_KEY python -m app list --grade A
```
Expected: a Grade A score prints; the job lists. Copy the printed job id and run `packet --job-id <id>`; confirm the file is written and readable.

- [ ] **Step 5: Grep for forbidden capability**

```bash
grep -rEi "auto.?submit|captcha|selenium|webdriver|smtplib|sendmail" app/ || echo "clean"
```
Expected: `clean`. Any hit is a spec violation and must be removed.

- [ ] **Step 6: Commit**

```bash
git add README.md data/
git commit -m "docs: README with usage boundaries and safe automation notes"
```

---

## Self-Review

**Spec coverage.** Each spec section maps to at least one task: §1 scope → Tasks 1–23; §2 constraints → Global Constraints + Task 23 Step 5; §3.1 hybrid scoring → Tasks 9, 15; §3.2 rules baseline → Tasks 4–8; §3.3 provider → Task 15; §3.4 URL fallback → Task 19; §3.5 scope calls → Tasks 11, 18; §4 architecture → Task 8 boundary test; §5 layout → all; §6 data model → Tasks 2, 12; §7 scoring → Tasks 3, 9; §8 variants → Task 11; §9 LLM boundary → Task 15; §10 packet → Task 17; §11 CLI → Task 21; §12 error handling → Tasks 8, 19, 16; §13 security → Task 14; §14 testing → Tasks 22, 23; §15 DoD → Task 23.

**Known gaps, accepted.** `missing_keywords` is persisted on `JobLead` but never populated in Phase 1 — computing it requires a target-skill inventory that does not exist until resumes are added in Phase 3. The column is reserved, not used. `Recommendation` is not persisted on `JobLead` (only `risk_level` is), so `build_packet` reconstructs it as `APPLY`; the authoritative value lives in the audit log and the exported packet.

**Type consistency.** `load_variants` returns `tuple[ResumeVariant, ...]` (required for `lru_cache`), and every consumer accepts `tuple | list`. `ComponentScore.model_dump()` round-trips through `JobLead.score_breakdown` and back via `model_validate` in Task 20. `business_days_after` is defined in Task 13 and imported by Task 17.
