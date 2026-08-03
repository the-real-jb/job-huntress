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
