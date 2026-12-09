"""Credit Calculation & Evaluation Module (`src/credit_calculation`)."""

from src.credit_calculation.attribute_extractor import AttributeExtractor
from src.credit_calculation.credit_calculator import (
    CreditCalculator,
    CreditEstimate,
    DEFAULT_CREDIT_PRESETS,
    DEFAULT_MAX_CREDIT,
    MandatoryPenaltyInfo,
    SOURCE_RELIABILITY,
    TOTAL_MAX_SCORE,
    apply_subscription_penalty_for_status,
    complete_and_score_subscription,
    connect_classifier_to_credit,
    credit_calc,
    estimate_event_credit,
    finalize_completed_subscriptions,
    gain_calc,
    gain_calc_with_details,
    normalize_role,
    normalize_role_strict,
    sync_user_penalty_points,
    update_missing_min_credits,
)
from src.credit_calculation.credit_engine import RubricCreditEngine
from src.credit_calculation.interface import (
    CreditCalculatorProtocol,
    LedgerEntry,
    LedgerEvaluation,
    UserLedger,
)

__all__ = [
    "AttributeExtractor",
    "CreditCalculator",
    "CreditCalculatorProtocol",
    "CreditEstimate",
    "DEFAULT_MAX_CREDIT",
    "LedgerEntry",
    "LedgerEvaluation",
    "RubricCreditEngine",
    "SOURCE_RELIABILITY",
    "TOTAL_MAX_SCORE",
    "UserLedger",
    "apply_subscription_penalty_for_status",
    "connect_classifier_to_credit",
    "credit_calc",
    "estimate_event_credit",
    "finalize_completed_subscriptions",
    "gain_calc",
    "gain_calc_with_details",
    "normalize_role",
    "sync_user_penalty_points",
    "update_missing_min_credits",
]
