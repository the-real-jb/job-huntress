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
