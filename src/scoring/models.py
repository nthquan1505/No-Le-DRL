"""Typed schemas and enums for the deterministic HCMUS DRL rule-based scoring module."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional


class ScoringStatus(str, Enum):
    """Supported event-level scoring statuses."""

    SCORED = "SCORED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    NOT_EVENT_SCORABLE = "NOT_EVENT_SCORABLE"
    SKIPPED = "SKIPPED"
    ALREADY_COUNTED = "ALREADY_COUNTED"


class CanonicalRole(str, Enum):
    """Controlled canonical roles used by regulation scoring rules."""

    PARTICIPANT = "PARTICIPANT"
    ORGANIZER = "ORGANIZER"
    COLLABORATOR = "COLLABORATOR"


class CanonicalLevel(str, Enum):
    """Controlled organization/activity levels referenced in DRL 2025."""

    CLASS = "CLASS"
    FACULTY = "FACULTY"
    UNIVERSITY = "UNIVERSITY"
    CITY_OR_ABOVE = "CITY_OR_ABOVE"


class ScoringUnit(str, Enum):
    """Scoring units defined by the HCMUS DRL regulation."""

    PER_EVENT = "PER_EVENT"
    PER_CONTEST = "PER_CONTEST"
    PER_ACTIVITY = "PER_ACTIVITY"
    PER_PROJECT = "PER_PROJECT"
    PER_PAPER = "PER_PAPER"
    PER_AWARD = "PER_AWARD"
    PER_SURVEY = "PER_SURVEY"
    PER_CAMPAIGN = "PER_CAMPAIGN"
    PER_OCCASION = "PER_OCCASION"
    PER_SEMESTER = "PER_SEMESTER"


class ProgramType(str, Enum):
    """Official semester definition under Article 4.5."""

    REGULAR = "REGULAR"
    SPECIAL_SCHEME = "SPECIAL_SCHEME"


class DisciplineLevel(str, Enum):
    """Student disciplinary status under Article 8."""

    NONE = "NONE"
    REPRIMAND = "REPRIMAND"
    WARNING = "WARNING"
    SUSPENSION = "SUSPENSION"
    EXPULSION = "EXPULSION"


class EnrollmentStatus(str, Enum):
    """Student enrollment/evaluation status under Article 8."""

    ACTIVE = "ACTIVE"
    TEMPORARY_LEAVE = "TEMPORARY_LEAVE"
    NO_REGISTERED_COURSES = "NO_REGISTERED_COURSES"
    LATE_GRADUATION = "LATE_GRADUATION"
    COMPLETED_AWAITING_GRADUATION = "COMPLETED_AWAITING_GRADUATION"


class DRLRank(str, Enum):
    """DRL classification ranks under Article 7."""

    XUAT_SAC = "XUAT_SAC"
    TOT = "TOT"
    KHA = "KHA"
    TRUNG_BINH = "TRUNG_BINH"
    YEU = "YEU"
    KEM = "KEM"
    NOT_EVALUATED = "NOT_EVALUATED"


@dataclass(frozen=True)
class SourceReference:
    """Traceable source reference into `res/drl2025.pdf`."""

    document: str
    section: str
    page: int
    pdf_page: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "document": self.document,
            "section": self.section,
            "page": self.page,
        }
        if self.pdf_page is not None:
            payload["pdf_page"] = self.pdf_page
        return payload


@dataclass
class EventScoreResult:
    """Structured, explainable event-level scoring output."""

    event_id: str
    category: Optional[str]
    criterion_id: Optional[str]
    group: Optional[str]
    role: Optional[str]
    points: Optional[float]
    unit: Optional[str]
    status: str
    rule_version: str
    source_reference: Optional[SourceReference] = None
    assumptions_applied: List[str] = field(default_factory=list)
    missing_fields: List[str] = field(default_factory=list)
    reason: str = ""
    classification_status: Optional[str] = None
    raw_role: Optional[str] = None
    deduplication_key: Optional[str] = None
    repeatability: Optional[str] = None
    participation_context: Dict[str, Any] = field(default_factory=dict)
    metadata_used: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "category": self.category,
            "criterion_id": self.criterion_id,
            "group": self.group,
            "role": self.role,
            "raw_role": self.raw_role,
            "points": self.points,
            "unit": self.unit,
            "status": self.status,
            "classification_status": self.classification_status,
            "rule_version": self.rule_version,
            "source_reference": (
                self.source_reference.to_dict() if self.source_reference is not None else None
            ),
            "assumptions_applied": list(self.assumptions_applied),
            "missing_fields": list(self.missing_fields),
            "reason": self.reason,
            "deduplication_key": self.deduplication_key,
            "repeatability": self.repeatability,
            "participation_context": dict(self.participation_context),
            "metadata_used": dict(self.metadata_used),
        }


@dataclass
class SemesterCriterionRecord:
    """Evaluated non-event (semester/profile/disciplinary) criterion item for aggregation."""

    criterion_id: str
    group: str
    points: float
    unit: str
    status: str = ScoringStatus.SCORED.value
    deduplication_key: Optional[str] = None
    source_reference: Optional[SourceReference] = None
    reason: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "criterion_id": self.criterion_id,
            "group": self.group,
            "points": self.points,
            "unit": self.unit,
            "status": self.status,
            "deduplication_key": self.deduplication_key,
            "source_reference": (
                self.source_reference.to_dict() if self.source_reference is not None else None
            ),
            "reason": self.reason,
            "metadata": dict(self.metadata),
        }


@dataclass
class SemesterRecordInput:
    """Semester-level and student-profile inputs evaluated separately from `calculate_event_score`."""

    semester_id: str
    # Group C1 semester records
    no_academic_violation: Optional[bool] = None
    semester_gpa: Optional[float] = None
    maintained_excellent_classification: Optional[bool] = None
    gpa_delta: Optional[float] = None
    # Group C2 semester records
    no_university_rule_violation: Optional[bool] = None
    evaluated_courses_ratio: Optional[float] = None
    is_final_year: bool = False
    completed_program_evaluation: Optional[bool] = None
    # Group C3 semester record
    no_social_evils_violation: Optional[bool] = None
    # Group C4 semester records
    no_law_violation: Optional[bool] = None
    class_exec_duties_completed: Optional[bool] = None
    union_or_party_classification_met: Optional[bool] = None
    # Group C5 student-profile records
    has_hardship_scholarship_or_council_rec: Optional[bool] = None
    is_orphan_both_parents: Optional[bool] = None
    is_disabled_student: Optional[bool] = None
    is_poor_or_near_poor: Optional[bool] = None
    has_tuition_exemption: Optional[bool] = None
    # Group P semester / disciplinary deductions
    missing_residence_declaration: Optional[bool] = None
    failed_official_duty_occurrences: int = 0
    discipline_level: DisciplineLevel = DisciplineLevel.NONE


@dataclass
class SemesterScoreResult:
    """Result of deterministic semester-level aggregation (Article 4 & Appendix)."""

    semester_id: str
    raw_by_group: Dict[str, float]
    capped_by_group: Dict[str, float]
    group_caps: Dict[str, Optional[float]]
    total_positive: float
    total_deductions: float
    raw_total: float
    final_total: float
    rank: str
    rule_version: str
    lower_bound_floor_applied: bool
    lower_bound_floor: Optional[float]
    counted_items: List[Dict[str, Any]] = field(default_factory=list)
    excluded_items: List[Dict[str, Any]] = field(default_factory=list)
    assumptions_applied: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class SemesterSummaryEntry:
    """One official/summer semester score passed into year or whole-course averaging."""

    semester_id: str
    academic_year: str
    score: float
    is_summer_semester: bool = False
    is_evaluated: bool = True


@dataclass
class YearScoreResult:
    """Academic-year DRL arithmetic mean under Article 4.5 & Article 6.2."""

    academic_year: str
    program_type: str
    included_semesters: List[str]
    excluded_semesters: List[str]
    year_score: Optional[float]
    rank: str
    source_reference: SourceReference

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["source_reference"] = self.source_reference.to_dict()
        return data


@dataclass
class WholeCourseScoreResult:
    """Whole-course DRL arithmetic mean under Article 6.3 (+ optional Article 8.10-8.11 bonuses)."""

    program_type: str
    included_semesters: List[str]
    excluded_semesters: List[str]
    base_score: Optional[float]
    bonuses_applied: List[Dict[str, Any]]
    final_score: Optional[float]
    rank: str
    source_reference: SourceReference

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["source_reference"] = self.source_reference.to_dict()
        return data


@dataclass
class StudentPolicyInput:
    """Student-level status & disciplinary override context (Article 8)."""

    discipline_level: DisciplineLevel = DisciplineLevel.NONE
    enrollment_status: EnrollmentStatus = EnrollmentStatus.ACTIVE
    has_law_violation: bool = False
    council_decision_note: Optional[str] = None


@dataclass
class StudentPolicyResult:
    """Result after applying Article 7 & Article 8 student/disciplinary overrides."""

    evaluated: bool
    pre_policy_score: Optional[float]
    final_score: Optional[float]
    pre_policy_rank: str
    final_rank: str
    deductions_waived: bool
    overrides_applied: List[str]
    source_reference: SourceReference
    reason: str

    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data["source_reference"] = self.source_reference.to_dict()
        return data
