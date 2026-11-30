"""Deterministic Rule-Based Student Conduct (DRL) Scoring Module (`src.scoring`).

Derived from HCMUS DRL Regulation (`res/drl2025.pdf`, Decision 1028/QĐ-KHTN-CTSV).
"""

from src.scoring.data_resolver import (
    DefaultEventRepository,
    EventRepository,
    InMemoryEventRepository,
    ResolvedEventRecord,
)
from src.scoring.event_scorer import (
    RuleBasedEventScorer,
    calculate_event_score,
    calculateEventScore,
)
from src.scoring.models import (
    CanonicalLevel,
    CanonicalRole,
    DisciplineLevel,
    DRLRank,
    EnrollmentStatus,
    EventScoreResult,
    ProgramType,
    ScoringStatus,
    ScoringUnit,
    SemesterCriterionRecord,
    SemesterRecordInput,
    SemesterScoreResult,
    SemesterSummaryEntry,
    SourceReference,
    StudentPolicyInput,
    StudentPolicyResult,
    WholeCourseScoreResult,
    YearScoreResult,
)
from src.scoring.rule_loader import (
    DEFAULT_RULES_CONFIG_PATH,
    ScoringRuleCatalog,
    load_scoring_rules,
    normalize_token,
)
from src.scoring.semester_aggregator import POSITIVE_GROUPS, SemesterAggregator
from src.scoring.student_policy import StudentEvaluationPolicy, classify_drl_rank

__all__ = [
    "DEFAULT_RULES_CONFIG_PATH",
    "POSITIVE_GROUPS",
    "CanonicalLevel",
    "CanonicalRole",
    "DRLRank",
    "DefaultEventRepository",
    "DisciplineLevel",
    "EnrollmentStatus",
    "EventRepository",
    "EventScoreResult",
    "InMemoryEventRepository",
    "ProgramType",
    "ResolvedEventRecord",
    "RuleBasedEventScorer",
    "ScoringRuleCatalog",
    "ScoringStatus",
    "ScoringUnit",
    "SemesterAggregator",
    "SemesterCriterionRecord",
    "SemesterRecordInput",
    "SemesterScoreResult",
    "SemesterSummaryEntry",
    "SourceReference",
    "StudentEvaluationPolicy",
    "StudentPolicyInput",
    "StudentPolicyResult",
    "WholeCourseScoreResult",
    "YearScoreResult",
    "calculateEventScore",
    "calculate_event_score",
    "classify_drl_rank",
    "load_scoring_rules",
    "normalize_token",
]
