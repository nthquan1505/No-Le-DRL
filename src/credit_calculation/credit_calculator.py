"""[CRD] Credit Calculation Module (`src/credit_calculation/credit_calculator.py`).

Deterministic rule-based Module 6 implementation aligned with:
  1. `res/drl2025.pdf` (Decision 1028/QĐ-KHTN-CTSV) via `src.scoring` & `configs/drl_scoring_rules.yaml`.
  2. `SYSTEM_ARCHITECTURE.md` database workflows (`CRD(S)` & `CRD(U)`):
     - `credit_calc(event_id, role='participant') -> int`:
       Post-classification minimum credit (`events.min_credit`) and completion real credit.
     - `gain_calc(...) -> float`:
       Recommendation `gain` in `[0.0, 1.0]` computed from `events.min_credit` and
       Remaining-Rubric-Aware group/total caps.
     - `update_missing_min_credits()`: batch populates `events.min_credit` after `CLF` sets `events.category`.
     - `finalize_completed_subscriptions()` & `complete_and_score_subscription()`:
       Finalizes `event_subscription.credit` with the user's actual `role` and updates
       `users.credits[category - 1]` and total score safely.
  3. `CreditCalculatorProtocol` (`module6/interface.py`) so `CreditCalculator` plugs directly
     into Recommendation P5/P6 (`src/recommendation/filter.py`, `scoring.py`, `pipeline.py`, `app.py`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple, Union
import unicodedata

from database import DRLDatabaseManager, decode_json_list, encode_json_list, get_drl_db
from database.drl_db_manager import parse_event_category
from src.credit_calculation.interface import (
    CreditCalculatorProtocol,
    LedgerEntry,
    LedgerEvaluation,
    UserLedger,
)
from src.schemas import CreditEstimate as SchemaCreditEstimate, EventNormalized, GroupShortfall
from src.scoring import (
    CanonicalLevel,
    CanonicalRole,
    DefaultEventRepository,
    InMemoryEventRepository,
    RuleBasedEventScorer,
    ScoringRuleCatalog,
    ScoringStatus,
    load_scoring_rules,
)
from src.signals import (
    ClassificationCompletedSignal,
    CreditCompletedSignal,
    ExtractionCompletedSignal,
    SIGNAL_CLASSIFICATION_COMPLETED,
    SIGNAL_CREDIT_COMPLETED,
    SIGNAL_EXTRACTION_COMPLETED,
    SignalBus,
    signal_bus as default_signal_bus,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
POSITIVE_GROUPS: Tuple[str, ...] = ("C1", "C2", "C3", "C4", "C5")
GROUP_ID_TO_CATEGORY: Dict[str, int] = {"C1": 1, "C2": 2, "C3": 3, "C4": 4, "C5": 5}
CATEGORY_TO_GROUP_ID: Dict[int, str] = {v: k for k, v in GROUP_ID_TO_CATEGORY.items()}

# Singleton cached catalog loaded from configs/drl_scoring_rules.yaml
_RULES_CATALOG: Optional[ScoringRuleCatalog] = None


def _get_rules() -> ScoringRuleCatalog:
    global _RULES_CATALOG
    if _RULES_CATALOG is None:
        _RULES_CATALOG = load_scoring_rules()
    return _RULES_CATALOG


def _load_default_caps() -> Tuple[Tuple[int, int, int, int, int], int]:
    try:
        catalog = _get_rules()
        caps = catalog.group_caps()
        max_tuple = (
            int(caps.get("C1") or 30),
            int(caps.get("C2") or 20),
            int(caps.get("C3") or 25),
            int(caps.get("C4") or 25),
            int(caps.get("C5") or 30),
        )
        total = int(catalog.aggregation.get("total_max", 100))
        return max_tuple, total
    except Exception:
        return (30, 20, 25, 25, 30), 100


# Official HCMUS 5-category caps from configs/drl_scoring_rules.yaml: C1=30, C2=20, C3=25, C4=25, C5=30
DEFAULT_MAX_CREDIT: Tuple[int, int, int, int, int]
TOTAL_MAX_SCORE: int
DEFAULT_MAX_CREDIT, TOTAL_MAX_SCORE = _load_default_caps()

# Gain formula constants (aligned with P6 scoring config)
GAIN_P_REF: float = 10.0
GAIN_GAP_FLOOR: float = 0.5
GAIN_FALLBACK_MIN_WEIGHT: float = 0.7

SOURCE_RELIABILITY: Dict[str, float] = {
    "explicit": 1.00,
    "rule": 0.90,
    "rule_fallback": 0.80,
}

# Mapping between CanonicalRole (src.scoring) and SQLite event_subscription.role CHECK values
_CANON_TO_DB_ROLE: Dict[CanonicalRole, str] = {
    CanonicalRole.PARTICIPANT: "participant",
    CanonicalRole.ORGANIZER: "host",
    CanonicalRole.COLLABORATOR: "collaborator",
}

_DB_TO_CANON_ROLE: Dict[str, CanonicalRole] = {
    "participant": CanonicalRole.PARTICIPANT,
    "host": CanonicalRole.ORGANIZER,
    "organizer": CanonicalRole.ORGANIZER,
    "collaborator": CanonicalRole.COLLABORATOR,
}

# Presets available for interactive UI simulation & unit testing
DEFAULT_CREDIT_PRESETS: Dict[str, Dict[str, Any]] = {
    "mid_semester": {
        "id": "mid_semester",
        "label": "Giữa kỳ — còn thiếu C3/C4 (57/85đ)",
        "description": "C1 còn dư 8đ, C3 và C4 còn thiếu nhiều so với mục tiêu 85 điểm.",
        "current_by_group": {"C1": 22.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
        "target_total": 85.0,
        "target_by_group": {"C1": 25.0, "C2": 18.0, "C3": 22.0, "C4": 20.0, "C5": 0.0},
    },
    "c1_capped": {
        "id": "c1_capped",
        "label": "Chạm trần C1 (30/30đ) — cần C3/C4",
        "description": "C1 đã đạt trần tối đa 30/30đ; P5 sẽ lọc toàn bộ hoạt động thuộc nhóm C1.",
        "current_by_group": {"C1": 30.0, "C2": 15.0, "C3": 10.0, "C4": 10.0, "C5": 0.0},
        "target_total": 85.0,
        "target_by_group": {"C1": 30.0, "C2": 18.0, "C3": 22.0, "C4": 20.0, "C5": 0.0},
    },
    "near_target": {
        "id": "near_target",
        "label": "Gần đạt mục tiêu (83/85đ)",
        "description": "Tổng điểm đã gần đạt mục tiêu 85; phù hợp test chế độ ưu tiên sở thích.",
        "current_by_group": {"C1": 25.0, "C2": 18.0, "C3": 22.0, "C4": 18.0, "C5": 0.0},
        "target_total": 85.0,
        "target_by_group": {"C1": 26.0, "C2": 18.0, "C3": 23.0, "C4": 20.0, "C5": 0.0},
    },
}

# Symmetric exclusivity pairs derived from regulation Appendix (5.1 vs 5.2, 5.11 vs 5.8..5.10)
_EXCLUSIVE_CRITERIA_PAIRS: Dict[str, Tuple[str, ...]] = {
    "5.1": ("5.2",),
    "5.2": ("5.1",),
    "5.8": ("5.11",),
    "5.9": ("5.11",),
    "5.10": ("5.11",),
    "5.11": ("5.8", "5.9", "5.10"),
}

# Sub-items inside C1..C5 that can be mapped inside `events.category (1..5)` fallback
# NOTE: Pure semester/profile items (1.1-1.4, 2.1, 3.7, 4.1, 4.7-4.8, 5.7-5.11, 6.2-6.6)
# are NEVER fabricated by keyword guessing from an unannotated DB category.
DEFAULT_CATEGORY_SUBITEM: Dict[int, str] = {
    1: "1.9",
    2: "2.3",
    3: "3.5",
    4: "4.3",
    5: "5.2",
}


def normalize_vi(text: str) -> str:
    """Lowercase, strip Vietnamese diacritics (`đ -> d`), and collapse non-alphanumerics."""
    raw = (text or "").lower().replace("đ", "d")
    decomposed = unicodedata.normalize("NFD", raw)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    cleaned = re.sub(r"[^a-z0-9]+", " ", stripped)
    return re.sub(r"\s+", " ", cleaned).strip()


def _pad(norm_text: str) -> str:
    return f" {norm_text} " if norm_text else " "


def _has_phrase(padded_norm_text: str, phrase: str) -> bool:
    p = normalize_vi(phrase)
    return bool(p) and f" {p} " in padded_norm_text


def normalize_role_strict(role: Optional[str]) -> Tuple[str, str]:
    """Normalize raw role using the controlled table in `configs/drl_scoring_rules.yaml`.

    Returns `(canonical_db_role, state)` where:
      - `state == 'OK'`: matched controlled alias (`'participant' | 'host' | 'collaborator'`)
      - `state == 'MISSING'`: blank/None -> defaults to `'participant'`
      - `state == 'UNKNOWN'`: non-empty unrecognized string (`''`, `'UNKNOWN'`)
    """
    if role is None or not str(role).strip():
        return "participant", "MISSING"
    rules = _get_rules()
    canon, state = rules.normalize_role(role)
    if state == "OK" and canon is not None:
        return _CANON_TO_DB_ROLE[canon], "OK"
    return "", "UNKNOWN"


def normalize_role(role: Optional[str]) -> str:
    """Normalize role input into canonical DB role (`'participant'`, `'host'`, `'collaborator'`)."""
    db_role, state = normalize_role_strict(role)
    if state != "UNKNOWN":
        return db_role
    norm = normalize_vi(str(role or ""))
    if norm in ROLE_ALIASES:
        return ROLE_ALIASES[norm]
    if "ban to chuc" in norm or norm == "btc" or "host" in norm or "organizer" in norm:
        return "host"
    if "cong tac vien" in norm or norm == "ctv" or "collaborat" in norm or "volunteer" in norm or "tinh nguyen vien" in norm:
        return "collaborator"
    return "participant"


def _coerce_str_list(val: Any) -> List[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, tuple):
        return [str(x).strip() for x in val if str(x).strip()]
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        if s.startswith("["):
            decoded = decode_json_list(s, default=[])
            return [str(x).strip() for x in decoded if str(x).strip()]
        return [s]
    return [str(val).strip()]


def _coerce_5_floats(
    values: Optional[Sequence[Union[int, float]]],
    default: Sequence[Union[int, float]],
) -> List[float]:
    if values is None:
        return [float(x) for x in default]
    if isinstance(values, str):
        stripped = values.strip()
        if (stripped.startswith("'") and stripped.endswith("'")) or (
            stripped.startswith('"') and stripped.endswith('"')
        ):
            stripped = stripped[1:-1].strip()
        decoded = decode_json_list(stripped, default=[])
        values = decoded if len(decoded) >= 5 else list(default)
    items = list(values)
    if len(items) < 5:
        items.extend(default[len(items) : 5])
    return [float(items[i]) for i in range(5)]


@dataclass(frozen=True)
class MandatoryPenaltyInfo:
    """High-mandatory penalty-avoidance metadata resolved by Module 6."""

    is_mandatory: bool
    penalty_if_missed: Optional[float] = None  # negative points if missed (e.g. -20.0)
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "is_mandatory": self.is_mandatory,
            "penalty_if_missed": self.penalty_if_missed,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class CreditEstimate:
    """Structured credit evaluation result compatible with DB CRD and Recommendation P5/P6."""

    event_id: Optional[Union[int, str]]
    category: Optional[int]  # 1..5 (None if mandatory 6.4 or unmapped)
    rubric_item_id: Optional[str]  # e.g. "1.6", "1.7", "3.1", "3.14", "4.3", "4.4", "6.4"
    role: str  # 'participant' | 'host' | 'collaborator'
    is_credit_eligible: bool
    expected_points: float  # P_exp
    min_points: float  # P_min
    max_points: float  # P_max
    effective_points: float  # P_eff (remaining-rubric-aware)
    source: str  # 'explicit' | 'rule' | 'rule_fallback'
    capped_by: Optional[str] = None
    inferred_level: Optional[str] = None
    inferred_duration: Optional[str] = None
    warnings: Tuple[str, ...] = ()
    # Extended fields matching src.schemas.CreditEstimate & src.scoring traceability
    group_id: Optional[str] = None
    warning_flags: Tuple[str, ...] = ()
    rule_version: str = "drl2025-mvp-v1"
    scoring_status: Optional[str] = None
    source_reference: Optional[Dict[str, Any]] = None
    missing_fields: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # Synchronize group_id from category or rubric_item_id if omitted
        if self.group_id is None:
            resolved_grp: Optional[str] = None
            if self.category is not None and self.category in CATEGORY_TO_GROUP_ID:
                resolved_grp = CATEGORY_TO_GROUP_ID[self.category]
            elif self.rubric_item_id:
                spec = _get_rules().get_criterion(self.rubric_item_id)
                if spec is not None:
                    resolved_grp = str(spec["group"])
            if resolved_grp is not None:
                object.__setattr__(self, "group_id", resolved_grp)

        # Synchronize `warnings` and `warning_flags` so callers of either attribute see identical flags
        if self.warnings and not self.warning_flags:
            object.__setattr__(self, "warning_flags", tuple(self.warnings))
        elif self.warning_flags and not self.warnings:
            object.__setattr__(self, "warnings", tuple(self.warning_flags))

    @property
    def credit(self) -> int:
        """Integer credit granted for this event/role (conservative when `rule_fallback` for participant)."""
        if not self.is_credit_eligible or self.expected_points <= 0:
            return 0
        if self.source == "rule_fallback" and self.role == "participant":
            return max(0, int(round(self.min_points)))
        return max(0, int(round(self.expected_points)))

    def to_schema_estimate(self) -> SchemaCreditEstimate:
        """Convert to `src.schemas.CreditEstimate`."""
        return SchemaCreditEstimate(
            event_id=str(self.event_id if self.event_id is not None else ""),
            rubric_item_id=self.rubric_item_id,
            group_id=self.group_id,
            is_credit_eligible=self.is_credit_eligible,
            expected_points=self.expected_points,
            min_points=self.min_points,
            max_points=self.max_points,
            effective_points=self.effective_points,
            capped_by=self.capped_by,
            source=self.source,
            warning_flags=list(self.warnings),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "category": self.category,
            "group_id": self.group_id,
            "rubric_item_id": self.rubric_item_id,
            "role": self.role,
            "is_credit_eligible": self.is_credit_eligible,
            "expected_points": self.expected_points,
            "min_points": self.min_points,
            "max_points": self.max_points,
            "effective_points": self.effective_points,
            "credit": self.credit,
            "source": self.source,
            "capped_by": self.capped_by,
            "inferred_level": self.inferred_level,
            "inferred_duration": self.inferred_duration,
            "warnings": list(self.warnings),
            "warning_flags": list(self.warnings),
            "rule_version": self.rule_version,
            "scoring_status": self.scoring_status,
            "source_reference": self.source_reference,
            "missing_fields": list(self.missing_fields),
        }


# =====================================================================
# DETERMINISTIC ATTRIBUTE, EXPLICIT POINTS & DB FALLBACK INFERENCE HELPERS
# =====================================================================

_NEGATION_RE = re.compile(
    r"\bkhong\s+(?:duoc\s+)?(?:cong|tinh|co)\s+diem\s+(?:ren\s+luyen|rl|drl)\b"
    r"|\bkhong\s+(?:duoc\s+)?(?:cong|tinh)\s+drl\b"
)

_ROLE_POINT_PATTERNS: Dict[str, Tuple[re.Pattern[str], ...]] = {
    "host": (
        re.compile(
            r"\b(?:ban\s+to\s+chuc|btc)\s*[:\-–]?\s*\+?\s*(\d{1,2})\s*(?:diem\s*(?:ren\s+luyen|rl|drl)|drl|d\b)"
        ),
    ),
    "collaborator": (
        re.compile(
            r"\b(?:cong\s+tac\s+vien|ctv)\s*[:\-–]?\s*\+?\s*(\d{1,2})\s*(?:diem\s*(?:ren\s+luyen|rl|drl)|drl|d\b)"
        ),
    ),
    "participant": (
        re.compile(
            r"\b(?:tham\s+gia|nguoi\s+tham\s+du|thi\s+sinh|tinh\s+nguyen\s+vien|tnv)\s*[:\-–]?\s*\+?\s*(\d{1,2})\s*(?:diem\s*(?:ren\s+luyen|rl|drl)|drl|d\b)"
        ),
    ),
}

_GENERAL_EXPLICIT_PTS_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?:cong|nhan\s+duoc|nhan|duoc\s+cong|huong)\s*\+?\s*(\d{1,2})\s*(?:diem\s+(?:ren\s+luyen|rl|drl)|drl)\b"
    ),
    re.compile(r"\+\s*(\d{1,2})\s*(?:diem\s+(?:ren\s+luyen|rl|drl)|drl)\b"),
    re.compile(r"\b(\d{1,2})\s*(?:diem\s+ren\s+luyen|diem\s+rl|drl)\b"),
)

_LEVEL_PATTERNS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    (
        "truong_tro_len",
        (
            "quoc te",
            "international",
            "asean",
            "toan quoc",
            "cap quoc gia",
            "trung uong",
            "cap thanh pho",
            "cap thanh",
            "thanh doan",
            "hoi sinh vien thanh pho",
            "nha van hoa sinh vien",
            "nvhsv",
            "cap dhqg",
            "cap dai hoc quoc gia",
            "doan dhqg",
            "hoi sinh vien dhqg",
            "lien truong",
            "cap truong",
            "toan truong",
            "doan truong",
            "hoi sinh vien truong",
            "toan the sinh vien truong",
            "phong cong tac sinh vien",
            "phong ctsv",
            "trung tam ho tro sinh vien",
            "sacus",
        ),
    ),
    (
        "khoa",
        (
            "cap khoa",
            "toan khoa",
            "lien chi doan",
            "lien chi hoi",
            "lch khoa",
            "doan khoa",
            "khoa to chuc",
            "sinh vien khoa",
            "khoa cong nghe thong tin",
            "khoa toan tin",
            "khoa vat ly",
            "khoa hoa hoc",
            "khoa sinh hoc",
            "khoa moi truong",
            "khoa dia chat",
            "khoa dien tu vien thong",
            "clb sinh vien 5 tot",
            "cau lac bo",
        ),
    ),
    (
        "lop",
        (
            "cap lop",
            "chi doan",
            "chi hoi",
            "ban can su lop",
            "sinh hoat lop",
            "tap the lop",
        ),
    ),
)

_LEGACY_TO_CANON_LEVEL: Dict[str, str] = {
    "truong_tro_len": CanonicalLevel.UNIVERSITY.value,
    "khoa": CanonicalLevel.FACULTY.value,
    "lop": CanonicalLevel.CLASS.value,
}

_CANON_TO_LEGACY_LEVEL: Dict[str, str] = {
    CanonicalLevel.CITY_OR_ABOVE.value: "truong_tro_len",
    CanonicalLevel.UNIVERSITY.value: "truong_tro_len",
    CanonicalLevel.FACULTY.value: "khoa",
    CanonicalLevel.CLASS.value: "lop",
}

_DURATION_TEXT_RE = re.compile(r"\b(\d{1,2})\s*(tuan|thang|ngay|gio|tieng)\b")

_DURATION_LEGACY_TO_HOURS: Dict[str, float] = {
    "lt_24h": 4.0,
    "24h_to_lt_1w": 48.0,
    "ge_1w": 168.0,
}

_DURATION_LEGACY_TO_BUCKET: Dict[str, str] = {
    "lt_24h": "BELOW_24H",
    "24h_to_lt_1w": "24H_TO_BELOW_1W",
    "ge_1w": "ONE_WEEK_OR_MORE",
}


def extract_explicit_points(
    event: Mapping[str, Any],
    role: str = "participant",
) -> Tuple[bool, Optional[int]]:
    """Extract `(is_negated, explicit_points)` from `award`, `title`, and `description`."""
    canon_role, state = normalize_role_strict(role)
    if state == "UNKNOWN":
        canon_role = "participant"

    meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
    award_norm = normalize_vi(str(event.get("award") or meta.get("award") or ""))
    body_norm = normalize_vi(f"{event.get('title') or ''} {event.get('description') or ''}")
    combined = f"{award_norm} {body_norm}".strip()

    if not combined:
        return False, None

    if _NEGATION_RE.search(combined):
        return True, None

    for pat in _ROLE_POINT_PATTERNS.get(canon_role, ()):
        m = pat.search(combined)
        if m:
            pts = int(m.group(1))
            if 1 <= pts <= 30:
                return False, pts

    if canon_role == "participant":
        for target_text in (award_norm, body_norm):
            if not target_text:
                continue
            for pat in _GENERAL_EXPLICIT_PTS_PATTERNS:
                m = pat.search(target_text)
                if m:
                    pts = int(m.group(1))
                    if 1 <= pts <= 30:
                        return False, pts

    return False, None


def extract_event_level(event: Mapping[str, Any]) -> Optional[str]:
    """Infer legacy organization scope bucket (`'truong_tro_len'`, `'khoa'`, `'lop'`, or `None`)."""
    meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
    explicit_raw = (
        event.get("activity_level")
        or event.get("competition_level")
        or event.get("organization_level")
        or meta.get("activity_level")
        or meta.get("competition_level")
        or meta.get("organization_level")
    )
    if explicit_raw:
        norm_lvl, state = _get_rules().normalize_level(str(explicit_raw))
        if state == "OK" and norm_lvl is not None:
            return _CANON_TO_LEGACY_LEVEL.get(norm_lvl.value)

    title = str(event.get("title") or "")
    desc = str(event.get("description") or "")
    sources = str(event.get("sources") or "")
    organizer = str(event.get("organizer") or "")
    fanpage = str(event.get("fanpage_name") or "")

    org_padded = _pad(normalize_vi(f"{organizer} {fanpage} {sources}"))
    full_padded = _pad(normalize_vi(f"{title} {desc} {organizer} {fanpage} {sources}"))

    explicit_truong = (
        "quoc te",
        "cap quoc gia",
        "toan quoc",
        "trung uong",
        "cap thanh pho",
        "cap thanh",
        "thanh doan",
        "nha van hoa sinh vien",
        "cap dhqg",
        "lien truong",
        "cap truong",
        "toan truong",
    )
    if any(_has_phrase(full_padded, p) for p in explicit_truong):
        return "truong_tro_len"
    if any(_has_phrase(full_padded, p) for p in ("cap khoa", "toan khoa")):
        return "khoa"
    if any(_has_phrase(full_padded, p) for p in ("cap lop", "sinh hoat lop", "tap the lop")):
        return "lop"

    for bucket, phrases in _LEVEL_PATTERNS:
        if any(_has_phrase(org_padded, p) for p in phrases):
            return bucket

    for bucket, phrases in _LEVEL_PATTERNS:
        if any(_has_phrase(full_padded, p) for p in phrases):
            return bucket

    return None


def _extract_canonical_level_override(event: Mapping[str, Any], inferred_legacy_level: Optional[str]) -> Optional[str]:
    """Resolve most specific CanonicalLevel (distinguishing `CITY_OR_ABOVE` when explicitly stated)."""
    meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
    explicit_raw = (
        event.get("activity_level")
        or event.get("competition_level")
        or event.get("organization_level")
        or meta.get("activity_level")
        or meta.get("competition_level")
        or meta.get("organization_level")
    )
    if explicit_raw:
        norm_lvl, state = _get_rules().normalize_level(str(explicit_raw))
        if state == "OK" and norm_lvl is not None:
            return norm_lvl.value

    full_padded = _pad(
        normalize_vi(
            f"{event.get('title') or ''} {event.get('description') or ''} "
            f"{event.get('organizer') or ''} {event.get('sources') or ''}"
        )
    )
    if any(
        _has_phrase(full_padded, p)
        for p in ("quoc te", "international", "cap quoc gia", "toan quoc", "cap thanh pho", "cap thanh")
    ):
        return CanonicalLevel.CITY_OR_ABOVE.value

    if inferred_legacy_level:
        return _LEGACY_TO_CANON_LEVEL.get(inferred_legacy_level)
    return None


def _parse_iso_dt(value: Any) -> Optional[datetime]:
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None


def extract_duration_bucket(event: Mapping[str, Any]) -> Optional[str]:
    """Infer canonical volunteering duration bucket (`'lt_24h'`, `'24h_to_lt_1w'`, `'ge_1w'`)."""
    meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
    raw_hours = (
        event.get("volunteer_duration_hours")
        or event.get("actual_working_hours")
        or meta.get("volunteer_duration_hours")
        or meta.get("actual_working_hours")
    )
    if raw_hours is not None:
        try:
            h = float(raw_hours)
            if h >= 168.0:
                return "ge_1w"
            if h >= 24.0:
                return "24h_to_lt_1w"
            if h > 0.0:
                return "lt_24h"
        except (TypeError, ValueError):
            pass

    text_norm = normalize_vi(f"{event.get('title') or ''} {event.get('description') or ''}")
    padded = _pad(text_norm)

    if any(_has_phrase(padded, p) for p in ("mua he xanh", "xuan tinh nguyen", "tiep suc mua thi")):
        return "ge_1w"
    if any(_has_phrase(padded, p) for p in ("chu nhat xanh", "ngay chu nhat xanh")):
        return "lt_24h"

    for m in _DURATION_TEXT_RE.finditer(text_norm):
        num = int(m.group(1))
        unit = m.group(2)
        if unit in ("tuan", "thang"):
            return "ge_1w"
        if unit == "ngay":
            if num >= 7:
                return "ge_1w"
            if num >= 2:
                return "24h_to_lt_1w"
            return "lt_24h"
        if unit in ("gio", "tieng"):
            if num >= 24 * 7:
                return "ge_1w"
            if num >= 24:
                return "24h_to_lt_1w"
            return "lt_24h"

    start_dt = _parse_iso_dt(event.get("event_start_datetime") or event.get("start_datetime"))
    end_dt = _parse_iso_dt(event.get("event_end_datetime") or event.get("end_datetime"))
    if start_dt is not None and end_dt is not None and end_dt > start_dt:
        hours = (end_dt - start_dt).total_seconds() / 3600.0
        if hours >= 24.0 * 7:
            return "ge_1w"
        if hours >= 24.0:
            return "24h_to_lt_1w"
        return "lt_24h"

    return None


def _resolve_award_tier_hint(event: Mapping[str, Any], item_id: str) -> Optional[str]:
    meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
    explicit_tier = event.get("award_tier") or meta.get("award_tier")
    if explicit_tier:
        norm = _get_rules().normalize_award_tier(item_id, str(explicit_tier))
        if norm:
            return norm

    text = _pad(
        normalize_vi(
            f"{event.get('title') or ''} {event.get('description') or ''} {event.get('award') or meta.get('award') or ''}"
        )
    )
    if item_id == "5.1":
        if _has_phrase(text, "quoc te"):
            return "INTERNATIONAL_MEDAL"
        if _has_phrase(text, "quoc gia") or _has_phrase(text, "giam doc dai hoc quoc gia"):
            return "VNU_OR_PROVINCIAL_MERIT" if "giam doc dai hoc quoc gia" in text else "NATIONAL_MEDAL"
        if _has_phrase(text, "hieu truong"):
            return "RECTOR_COMMENDATION"
        if _has_phrase(text, "bang khen"):
            return "MASS_ORG_MERIT"
        if _has_phrase(text, "giay khen"):
            return "MASS_ORG_OR_LOCAL_COMMENDATION"
        return None
    if item_id == "5.2":
        if any(_has_phrase(text, p) for p in ("giai nhat", "giai dac biet", "vo dich", "quan quan")):
            return "HIGHEST_SPECIAL_FIRST"
        if any(_has_phrase(text, p) for p in ("giai nhi", "giai ba", "khuyen khich", "giai phu", "a quan")):
            return "SECOND_THIRD_ENCOURAGEMENT_OTHER"
        return None
    return None


def infer_rubric_item(event: Mapping[str, Any]) -> Tuple[Optional[str], Optional[int]]:
    """Infer `(rubric_item_id, category)` from CLF output or DB `events.category`.

    Sync contracts:
      1. Stored fine-grained Classification payload (`event["classification"]`):
         resolves `predicted_criterion_ref` / `predicted_criterion_key` via `configs/drl_scoring_rules.yaml`,
         never overriding CLF predictions.
      2. Explicit `rubric_item_id` / `sub_code` / `predicted_criterion_ref` on event/metadata.
      3. Database major group (`events.category` in `1..5`): maps deterministically to an
         event-scorable sub-criterion inside that group (never fabricating semester-only
         items such as `1.2`, `1.4`, `5.8`).
      4. Standalone fallback when unclassified & passed inline dictionary (6.4 SHCD & explicit event cues).
    """
    rules = _get_rules()
    cls_obj = event.get("classification")
    if isinstance(cls_obj, Mapping):
        cls_status = str(cls_obj.get("status") or "").strip().upper()
        policy_action = rules.classification_status_policy.get(cls_status)
        if policy_action in ("SKIPPED", "NEEDS_REVIEW"):
            ref_hint = cls_obj.get("predicted_criterion_ref") or cls_obj.get("predicted_criterion_key")
            resolved_hint = rules.resolve_category_to_criterion(ref_hint)
            if policy_action == "SKIPPED":
                return None, None
            # NEEDS_REVIEW without explicit rubric override: do not confirm a criterion
            return resolved_hint, None
        cls_ref = (
            cls_obj.get("predicted_criterion_ref")
            or cls_obj.get("rubric_item_id")
            or cls_obj.get("predicted_criterion_key")
        )
        resolved = rules.resolve_category_to_criterion(str(cls_ref) if cls_ref else None)
        if resolved is not None:
            spec = rules.get_criterion(resolved) or {}
            cat = GROUP_ID_TO_CATEGORY.get(str(spec.get("group") or ""))
            return resolved, cat

    meta = event.get("metadata") if isinstance(event.get("metadata"), Mapping) else {}
    raw_db_cat_scalar = event.get("category") if not isinstance(event.get("category"), (list, tuple, dict)) else None
    _, db_sub_cat = parse_event_category(raw_db_cat_scalar if raw_db_cat_scalar is not None else meta.get("db_category"))
    explicit_sub = (
        event.get("rubric_item_id")
        or event.get("sub_code")
        or event.get("predicted_criterion_ref")
        or meta.get("rubric_item_id")
        or db_sub_cat
    )
    if explicit_sub:
        resolved = rules.resolve_category_to_criterion(str(explicit_sub))
        if resolved is not None:
            spec = rules.get_criterion(resolved) or {}
            cat = GROUP_ID_TO_CATEGORY.get(str(spec.get("group") or ""))
            return resolved, cat

    title_norm = normalize_vi(str(event.get("title") or ""))
    desc_norm = normalize_vi(str(event.get("description") or ""))
    award_norm = normalize_vi(str(event.get("award") or meta.get("award") or ""))

    topics = _coerce_str_list(event.get("topic") or meta.get("topic"))
    if not topics and isinstance(event.get("category"), (list, tuple)):
        topics = _coerce_str_list(event.get("category"))
    formats = _coerce_str_list(event.get("format") or meta.get("format"))
    keywords = _coerce_str_list(event.get("keywords") or meta.get("keywords"))

    title_clean = re.sub(r"\bkhoa hoc tu nhien\b", "hcmus", title_norm)
    desc_clean = re.sub(r"\bkhoa hoc tu nhien\b", "hcmus", desc_norm)

    tags_norm = normalize_vi(" ".join(topics + formats + keywords))
    full_padded = _pad(f"{title_clean} {desc_clean} {tags_norm} {award_norm}".strip())
    title_padded = _pad(title_clean)
    tags_padded = _pad(tags_norm)

    # 0. Mandatory penalty-avoidance event (6.4: Tuần sinh hoạt công dân)
    _is_elective_shcd_credit = (
        not any(_has_phrase(title_padded, p) for p in ("tuan sinh hoat cong dan", "sinh hoat cong dan", "shcd"))
        and bool(
            re.search(
                r"\b(?:tich\s+luy|chuyen\s+de\b|xac\s+nhan\s+hoan\s+thanh|hoan\s+thanh\s+mot\s+hoat\s+dong)\b",
                full_padded,
            )
        )
    )
    if (
        not _is_elective_shcd_credit
        and any(
            _has_phrase(full_padded, p)
            for p in ("tuan sinh hoat cong dan", "sinh hoat cong dan dau khoa", "sinh hoat cong dan", "shcd")
        )
    ):
        return "6.4", None

    # Check DB category (TEXT `'1.6'` / `'1'..'5'` or legacy int `1..5`) stored by CLF(S)
    raw_cat = (
        event.get("category")
        if not isinstance(event.get("category"), (list, tuple, dict)) and event.get("category") is not None
        else meta.get("db_category")
    )
    assigned_cat, _ = parse_event_category(raw_cat)

    is_contest = any(
        _has_phrase(full_padded, p)
        for p in (
            "cuoc thi",
            "hoi thi",
            "olympic",
            "hackathon",
            "datathon",
            "icpc",
            "ctf",
            "giai dau",
            "tournament",
            "contest",
            "competition",
            "tranh tai",
        )
    ) or any(_has_phrase(tags_padded, p) for p in ("cuoc thi", "thi", "competition", "contest"))

    if assigned_cat == 1:
        if any(
            _has_phrase(full_padded, p)
            for p in ("eureka", "de tai nghien cuu khoa hoc", "de tai nckh", "sinh vien nghien cuu khoa hoc", "khoa luan tot nghiep")
        ):
            return "1.5", 1
        if is_contest:
            return "1.6", 1
        if any(_has_phrase(full_padded, p) for p in ("sinh hoat thuong xuyen", "cau lac bo hoc thuat", "clb hoc thuat")):
            return "1.8", 1
        return "1.9", 1

    if assigned_cat == 2:
        if any(
            _has_phrase(full_padded, p)
            for p in (
                "danh gia mon hoc",
                "khao sat mon hoc",
                "khao sat hoat dong giang day",
                "danh gia hoat dong giang day",
                "danh gia chat luong giang day",
                "danh gia giang day",
            )
        ):
            return "2.2", 2
        return "2.3", 2

    if assigned_cat == 3:
        if any(_has_phrase(full_padded, p) for p in ("doi tuyen cap truong", "tuyen chon doi tuyen")):
            return "3.6", 3
        if any(_has_phrase(full_padded, p) for p in ("dai bieu chinh thuc", "tuyen chon dai bieu")):
            return "3.12", 3
        if any(_has_phrase(full_padded, p) for p in ("giao luu quoc te", "trao doi van hoa quoc te")):
            return "3.13", 3
        if any(_has_phrase(full_padded, p) for p in ("san pham truyen thong", "du an truyen thong")):
            return "3.11", 3
        if any(_has_phrase(full_padded, p) for p in ("chay bo", "viet da", "uprace", "marathon", "thanh nien khoe", "thu thach suc khoe")):
            return "3.2", 3
        if is_contest:
            return "3.1", 3
        if any(_has_phrase(full_padded, p) for p in ("ngay hoi viec lam", "career fair", "job fair", "tu van tuyen sinh")):
            return "3.8", 3
        if any(_has_phrase(full_padded, p) for p in ("lich su phat trien nha truong", "truyen thong nha truong")):
            return "3.9", 3
        if any(_has_phrase(full_padded, p) for p in ("doi thoai voi lanh dao", "gop y van ban")):
            return "3.10", 3
        if any(_has_phrase(full_padded, p) for p in ("huy dong luc luong", "kham suc khoe")):
            return "3.3", 3
        return "3.5", 3

    if assigned_cat == 4:
        if any(_has_phrase(full_padded, p) for p in ("hien mau", "giot hong", "giot mau")):
            return "4.2", 4
        if any(
            _has_phrase(full_padded, p)
            for p in ("hien phap", "phap luat", "luat cu tru", "phong chong ma tuy", "phong chong te nan", "lua dao mang", "an toan giao thong")
        ):
            return "4.6", 4
        if any(_has_phrase(full_padded, p) for p in ("quyen gop", "gay quy", "ung ho dong bao")) and not any(
            _has_phrase(full_padded, p) for p in ("tinh nguyen vien", "chien dich tinh nguyen", "mua he xanh", "xuan tinh nguyen")
        ):
            return "4.5", 4
        return "4.3", 4

    if assigned_cat == 5:
        if any(_has_phrase(full_padded, p) for p in ("bai bao khoa hoc quoc te", "tap chi quoc te")):
            return "5.4", 5
        if any(_has_phrase(full_padded, p) for p in ("bai bao khoa hoc", "tap chi trong nuoc", "hoi thao khoa hoc cap quoc gia")):
            return "5.5", 5
        if any(_has_phrase(full_padded, p) for p in ("huy chuong", "bang khen", "giay khen hieu truong")):
            return "5.1", 5
        return "5.2", 5

    # Unclassified standalone dict fallback (event-scorable cues only)
    if any(_has_phrase(full_padded, p) for p in ("hien mau", "giot hong", "giot mau")):
        return "4.2", 4

    if any(
        _has_phrase(full_padded, p)
        for p in ("hien phap", "tuyen truyen phap luat", "ngay phap luat", "luat cu tru", "lua dao mang", "buon ban nguoi", "an toan giao thong")
    ):
        return "4.6", 4

    if any(
        _has_phrase(full_padded, p)
        for p in (
            "danh gia mon hoc",
            "khao sat mon hoc",
            "khao sat hoat dong giang day",
            "danh gia hoat dong giang day",
            "danh gia chat luong giang day",
            "danh gia giang day",
        )
    ) and not is_contest:
        return "2.2", 2

    if any(_has_phrase(full_padded, p) for p in ("khao sat", "dieu tra xa hoi", "lay y kien sinh vien")) and not is_contest:
        return "2.3", 2

    if any(
        _has_phrase(full_padded, p)
        for p in ("mua he xanh", "xuan tinh nguyen", "tinh nguyen", "thien nguyen", "volunteering", "volunteer")
    ):
        return "4.3", 4

    if any(_has_phrase(full_padded, p) for p in ("quyen gop", "gay quy", "fundraising")):
        return "4.5", 4

    if any(
        _has_phrase(full_padded, p)
        for p in ("mac lenin", "tu tuong ho chi minh", "ly luan chinh tri", "tam nhin xuyen the ky", "theo dau chan nguoi")
    ):
        return "3.1", 3

    if any(
        _has_phrase(full_padded, p)
        for p in ("viet da", "chay bo", "uprace", "marathon", "thanh nien khoe", "thu thach suc khoe")
    ):
        return "3.2", 3

    if any(_has_phrase(full_padded, p) for p in ("eureka", "de tai nghien cuu khoa hoc", "sinh vien nghien cuu khoa hoc")):
        return "1.5", 1

    if is_contest:
        if any(
            _has_phrase(full_padded, p)
            for p in (
                "hoc thuat",
                "academic",
                "lap trinh",
                "coding",
                "hackathon",
                "datathon",
                "icpc",
                "ctf",
                "ai",
                "data",
                "toan",
                "vat ly",
                "hoa hoc",
                "sinh hoc",
                "tin hoc",
                "khoi nghiep",
                "khoa hoc",
            )
        ):
            return "1.6", 1
        return "3.1", 3

    if any(_has_phrase(full_padded, p) for p in ("ngay hoi viec lam", "career fair", "job fair", "tu van tuyen sinh")):
        return "3.8", 3

    if any(
        _has_phrase(full_padded, p)
        for p in (
            "hoi thao",
            "workshop",
            "seminar",
            "chuyen de",
            "hoc thuat",
            "academic",
            "huong nghiep",
            "viet va cham diem cv",
            "cv",
            "phong van",
            "thi thu toeic",
            "mini course",
            "summer school",
            "khoa hoc",
        )
    ):
        if any(_has_phrase(title_padded, p) for p in ("truyen thong", "ngay van hoa", "co phuc", "thu cong")) and not any(
            _has_phrase(full_padded, p) for p in ("hoc thuat", "khoa hoc", "ai", "lap trinh", "huong nghiep", "cv", "toeic")
        ):
            return "3.5", 3
        return "1.9", 1

    if any(_has_phrase(full_padded, p) for p in ("kham suc khoe", "huy dong luc luong")):
        return "3.3", 3

    if any(_has_phrase(full_padded, p) for p in ("lich su phat trien nha truong", "truyen thong nha truong", "ngay nha giao", "tri an thay co", "le ky niem")):
        return "3.9", 3

    if any(
        _has_phrase(full_padded, p)
        for p in ("ngay hoi", "festival", "van hoa", "van nghe", "ca nhac", "the thao", "trien lam", "cong dong", "tan sinh vien", "sinh hoat")
    ):
        return "3.5", 3

    return None, None


# =====================================================================
# CORE CRD CALCULATOR CLASS (`CreditCalculatorProtocol` + DB Workflows)
# =====================================================================


class CreditCalculator(CreditCalculatorProtocol):
    """Deterministic CRD engine powered by `configs/drl_scoring_rules.yaml` (`src.scoring`)
    and `drl_database.db` (`CRD(S)` & `CRD(U)`).
    """

    def __init__(
        self,
        db: Optional[DRLDatabaseManager] = None,
        *,
        db_path: Optional[Union[str, Path]] = None,
        rules: Optional[ScoringRuleCatalog] = None,
        classification_by_event_id: Optional[Dict[int, Dict[str, Any]]] = None,
        classification_json_path: Optional[Path] = None,
        enable_item_2_2_penalty_link: bool = True,
    ) -> None:
        self._db = db
        self._db_path = Path(db_path) if db_path is not None else None
        self.rules: ScoringRuleCatalog = rules if rules is not None else _get_rules()
        self.enable_item_2_2_penalty_link = bool(enable_item_2_2_penalty_link)
        self._classification_override = dict(classification_by_event_id) if classification_by_event_id else None
        self._cls_repo: Optional[DefaultEventRepository] = DefaultEventRepository(
            classification_json_path=classification_json_path,
            db=self._db,
            db_path=(
                self._db_path
                if self._db_path is not None
                else (None if self._db is not None else PROJECT_ROOT / "drl_database.db")
            ),
        )
        # Baseline compliance defaults matching regulation 1.1(+15), 2.1(+15), 3.7(+10), 4.1(+10)
        self._baseline_items: Dict[str, Tuple[str, float]] = {
            "1.1": ("C1", 15.0),
            "2.1": ("C2", 15.0),
            "3.7": ("C3", 10.0),
            "4.1": ("C4", 10.0),
        }

    @property
    def rule_version(self) -> str:
        return self.rules.rule_version

    @property
    def db(self) -> DRLDatabaseManager:
        if self._db is None:
            self._db = get_drl_db(db_path=self._db_path)
        return self._db

    @property
    def group_caps(self) -> Dict[str, float]:
        caps = self.rules.group_caps()
        return {g: float(caps[g]) for g in POSITIVE_GROUPS if caps.get(g) is not None}

    @property
    def total_max(self) -> float:
        return float(self.rules.aggregation.get("total_max", TOTAL_MAX_SCORE))

    @staticmethod
    def available_presets() -> List[Dict[str, Any]]:
        return [dict(v) for v in DEFAULT_CREDIT_PRESETS.values()]

    # ------------------------------------------------------------------
    # Ledger & Shortfall Protocol Methods (for Recommendation P5/P6)
    # ------------------------------------------------------------------

    def build_ledger_from_group_totals(
        self,
        current_by_group: Dict[str, float],
        *,
        target_total: float = 85.0,
        target_by_group: Optional[Dict[str, float]] = None,
    ) -> UserLedger:
        """Build a `UserLedger` from C1..C5 group totals."""
        synth_ref = {"C1": "1.1", "C2": "2.1", "C3": "3.7", "C4": "4.1", "C5": "5.7"}
        entries: List[LedgerEntry] = []
        caps = self.group_caps
        for grp in POSITIVE_GROUPS:
            pts = max(0.0, float(current_by_group.get(grp, 0.0)))
            if pts > 0.0:
                entries.append(
                    LedgerEntry(
                        rubric_item_id=synth_ref[grp],
                        points=pts,
                        source="credit_calculator_group_total",
                    )
                )

        resolved_targets: Dict[str, float] = {}
        if target_by_group:
            for grp in POSITIVE_GROUPS:
                if grp in target_by_group and target_by_group[grp] is not None:
                    resolved_targets[grp] = min(
                        caps[grp],
                        max(0.0, float(target_by_group[grp])),
                    )

        return UserLedger(
            entries=entries,
            use_default_compliance_baseline=False,
            target_total=max(0.0, min(self.total_max, float(target_total))),
            target_by_group=resolved_targets,
        )

    def evaluate_ledger(self, ledger: UserLedger) -> LedgerEvaluation:
        """Evaluate current semester DRL totals using `configs/drl_scoring_rules.yaml` caps."""
        raw_by_group: Dict[str, float] = {grp: 0.0 for grp in POSITIVE_GROUPS}
        total_penalties = 0.0

        disabled_baseline = set(ledger.disabled_baseline_items)
        present_item_ids = {e.rubric_item_id for e in ledger.entries}

        if ledger.use_default_compliance_baseline:
            for ref, (grp, pts) in self._baseline_items.items():
                if ref not in disabled_baseline and ref not in present_item_ids:
                    raw_by_group[grp] += pts

        for entry in ledger.entries:
            spec = self.rules.get_criterion(entry.rubric_item_id)
            if spec is None:
                continue
            grp = str(spec["group"])
            if grp == "P" or entry.points < 0:
                total_penalties += float(entry.points)
            elif grp in raw_by_group:
                raw_by_group[grp] += float(entry.points)

        caps = self.group_caps
        capped_by_group: Dict[str, float] = {}
        remaining_cap_by_group: Dict[str, float] = {}
        for grp in POSITIVE_GROUPS:
            cap = caps[grp]
            capped = min(raw_by_group[grp], cap)
            capped_by_group[grp] = capped
            remaining_cap_by_group[grp] = max(0.0, cap - capped)

        total_before_clamp = sum(capped_by_group.values()) + total_penalties
        total_score = min(self.total_max, max(0.0, total_before_clamp))

        return LedgerEvaluation(
            raw_by_group=raw_by_group,
            capped_by_group=capped_by_group,
            total_penalties=total_penalties,
            total_before_clamp=total_before_clamp,
            total_score=total_score,
            remaining_cap_by_group=remaining_cap_by_group,
        )

    def compute_group_shortfall(self, ledger: UserLedger) -> GroupShortfall:
        """Compute per-group remaining cap and shortfall toward user's targets."""
        eval_res = self.evaluate_ledger(ledger)
        caps = self.group_caps
        target_gap: Dict[str, float] = {}
        for grp in POSITIVE_GROUPS:
            target = float(ledger.target_by_group.get(grp, caps[grp]))
            target = min(target, caps[grp])
            target_gap[grp] = max(0.0, target - eval_res.capped_by_group[grp])

        return GroupShortfall(
            current_by_group=dict(eval_res.capped_by_group),
            remaining_cap_by_group=dict(eval_res.remaining_cap_by_group),
            target_gap_by_group=target_gap,
            current_total=eval_res.total_score,
            target_total=float(ledger.target_total),
        )

    def get_mandatory_penalty_info(
        self,
        event: Union[EventNormalized, Mapping[str, Any]],
        credit: Optional[Union[CreditEstimate, SchemaCreditEstimate]] = None,
    ) -> MandatoryPenaltyInfo:
        """Identify high-mandatory events where skipping incurs DRL penalty (from `6.4`/`2.2`/DB rules)."""
        meta = (event.metadata or {}) if isinstance(event, EventNormalized) else (event.get("metadata") or {})
        raw_mandatory = False if isinstance(event, EventNormalized) else bool(event.get("is_mandatory", False))
        raw_penalty_col = None if isinstance(event, EventNormalized) else event.get("penalty_credit")
        explicit_db_penalty: Optional[float] = None
        if raw_penalty_col is not None and not isinstance(raw_penalty_col, bool):
            try:
                p_num = float(raw_penalty_col)
                if p_num < 0:
                    explicit_db_penalty = -abs(p_num)
            except (TypeError, ValueError):
                pass

        meta_mandatory = bool(meta.get("is_mandatory", False)) or raw_mandatory
        meta_penalty = meta.get("penalty_if_missed_points")
        resolved_explicit_penalty = explicit_db_penalty
        if resolved_explicit_penalty is None and meta_penalty is not None:
            try:
                mp = float(meta_penalty)
                if mp < 0:
                    resolved_explicit_penalty = mp
                elif mp > 0:
                    resolved_explicit_penalty = -abs(mp)
            except (TypeError, ValueError):
                pass

        ref = (credit.rubric_item_id if credit is not None else None) or str(
            meta.get("rubric_item_id") or ""
        ).strip()
        warnings = list(credit.warning_flags) if credit is not None else []

        if "mandatory_event_avoid_penalty" in warnings or ref == "6.4":
            spec_64 = self.rules.get_criterion(ref or "6.4") or {}
            outcomes = spec_64.get("outcomes") or {}
            neg_vals = [float(v) for v in outcomes.values() if float(v) < 0]
            deduct = min(neg_vals) if neg_vals else -20.0
            if resolved_explicit_penalty is not None:
                deduct = resolved_explicit_penalty
            return MandatoryPenaltyInfo(
                is_mandatory=True,
                penalty_if_missed=deduct,
                reason=f"Hoạt động bắt buộc theo quy chế (mục {ref or '6.4'}: bỏ lỡ bị trừ {abs(deduct):.0f}đ)",
            )

        if self.enable_item_2_2_penalty_link and ref == "2.2":
            deduct_22 = resolved_explicit_penalty if resolved_explicit_penalty is not None else -5.0
            return MandatoryPenaltyInfo(
                is_mandatory=True,
                penalty_if_missed=deduct_22,
                reason=f"Đánh giá môn học bắt buộc (mục 2.2 / 6.1: bỏ lỡ bị trừ {abs(deduct_22):.0f}đ)",
            )

        if meta_mandatory or resolved_explicit_penalty is not None:
            deduct_val = resolved_explicit_penalty
            msg = (
                f"Hoạt động bắt buộc (bỏ lỡ bị trừ {abs(deduct_val):.0f}đ)"
                if deduct_val is not None
                else "Hoạt động được đánh dấu bắt buộc cao"
            )
            return MandatoryPenaltyInfo(
                is_mandatory=True,
                penalty_if_missed=deduct_val,
                reason=msg,
            )

        return MandatoryPenaltyInfo(is_mandatory=False, penalty_if_missed=None, reason="")

    # ------------------------------------------------------------------
    # Internal Event / Classification / User Loaders
    # ------------------------------------------------------------------

    @staticmethod
    def _parse_numeric_id(value: Any) -> Optional[int]:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, str):
            s = value.strip()
            if s.isdigit():
                return int(s)
            if s.lower().startswith("db_") and s[3:].isdigit():
                return int(s[3:])
        return None

    def _is_default_production_db(self) -> bool:
        try:
            if getattr(self.db, "is_postgres", False):
                return True
            resolved = Path(self.db.db_path).resolve()
            prod = (PROJECT_ROOT / "drl_database.db").resolve()
            return resolved == prod
        except Exception:
            return False

    def _lookup_stored_classification(
        self,
        numeric_eid: Optional[int],
        event_title: Optional[str],
    ) -> Optional[Dict[str, Any]]:
        if numeric_eid is None:
            return None
        if self._classification_override is not None and numeric_eid in self._classification_override:
            return dict(self._classification_override[numeric_eid])
        if not self._is_default_production_db() or self._cls_repo is None:
            return None
        if hasattr(self._cls_repo, "get_cached_classification"):
            cached_rec = self._cls_repo.get_cached_classification(numeric_eid)
            if not cached_rec:
                return None
            cls_obj = cached_rec.get("classification")
            if not isinstance(cls_obj, Mapping):
                return None
            if event_title and cached_rec.get("title"):
                if normalize_vi(str(event_title)) != normalize_vi(str(cached_rec.get("title"))):
                    return None
            return dict(cls_obj)
        rec = self._cls_repo.get_event_record(numeric_eid)
        if rec is None or not rec.classification:
            return None
        # Guard against mismatched titles if DB was partially altered
        if event_title and rec.event.get("title"):
            if normalize_vi(str(event_title)) != normalize_vi(str(rec.event.get("title"))):
                return None
        return dict(rec.classification)

    def _event_normalized_to_dict(self, ev: EventNormalized) -> Dict[str, Any]:
        meta = dict(ev.metadata or {})
        d: Dict[str, Any] = {
            "event_id": ev.event_id,
            "title": ev.title,
            "description": ev.description,
            "organizer": ev.organizer,
            "start_datetime": ev.start_datetime,
            "end_datetime": ev.end_datetime,
            "reg_end_datetime": ev.reg_end_datetime,
            "online_mode": ev.online_mode,
            "is_online": ev.is_online,
            "location": ev.location,
            "fee_vnd": ev.fee_vnd,
            "fee_raw": ev.fee_raw,
            "topic": list(meta.get("topic") or ev.categories or []),
            "format": list(meta.get("format") or []),
            "keywords": list(meta.get("keywords") or []),
            "award": meta.get("award") or "",
            "is_cancelled": bool(meta.get("is_cancelled", False)),
            "metadata": meta,
        }
        if meta.get("db_category") is not None:
            d["db_category"] = meta["db_category"]
        if meta.get("db_min_credit") is not None:
            d["min_credit"] = meta["db_min_credit"]
        if meta.get("rubric_item_id") is not None:
            d["rubric_item_id"] = meta["rubric_item_id"]
        return d

    def _load_event(
        self,
        event_or_id: Union[int, str, Mapping[str, Any], EventNormalized],
    ) -> Optional[Dict[str, Any]]:
        if isinstance(event_or_id, EventNormalized):
            ev = self._event_normalized_to_dict(event_or_id)
            num_eid = self._parse_numeric_id(ev.get("metadata", {}).get("db_event_id") or ev.get("event_id"))
            if "classification" not in ev and num_eid is not None:
                cls_found = self._lookup_stored_classification(num_eid, ev.get("title"))
                if cls_found:
                    ev["classification"] = cls_found
            return ev

        if isinstance(event_or_id, Mapping):
            ev = dict(event_or_id)
            num_eid = self._parse_numeric_id(ev.get("event_id") or ev.get("post_id"))
            if "classification" not in ev and not ev.get("_cls_checked") and num_eid is not None:
                cls_found = self._lookup_stored_classification(num_eid, ev.get("title"))
                if cls_found:
                    ev["classification"] = cls_found
                ev["_cls_checked"] = True
            return ev

        num_id = self._parse_numeric_id(event_or_id)
        if num_id is not None:
            row = self.db.fetch_one(
                "SELECT * FROM events WHERE event_id = ?;",
                (int(num_id),),
                table="events",
            )
            if row is not None:
                cls_found = self._lookup_stored_classification(int(num_id), row.get("title"))
                if cls_found:
                    row["classification"] = cls_found
            return row

        raise TypeError(
            f"Expected event_id (int/str), EventNormalized, or event mapping, got {type(event_or_id).__name__}"
        )

    def _load_user_and_rubric(
        self,
        user_or_id: Optional[Union[str, Mapping[str, Any]]],
    ) -> Tuple[Optional[List[float]], List[float]]:
        """Load `(user_credits_5, max_credit_5)` from user object/ID and `rubric` table."""
        if user_or_id is None:
            return None, [float(x) for x in DEFAULT_MAX_CREDIT]

        if isinstance(user_or_id, Mapping):
            user_row = dict(user_or_id)
        else:
            user_row = self.db.fetch_one(
                "SELECT * FROM users WHERE user_id = ?;",
                (str(user_or_id),),
                table="users",
            )

        if not user_row:
            return [0.0] * 5, [float(x) for x in DEFAULT_MAX_CREDIT]

        user_credits = _coerce_5_floats(user_row.get("credits"), (0, 0, 0, 0, 0))
        school_id = user_row.get("school_id")
        max_credits = [float(x) for x in DEFAULT_MAX_CREDIT]
        if school_id is not None:
            rubric_row = self.db.fetch_one(
                "SELECT * FROM rubric WHERE school_id = ?;",
                (int(school_id),),
                table="rubric",
            )
            if rubric_row and rubric_row.get("max_credit"):
                raw_mc = rubric_row["max_credit"]
                parsed_mc = decode_json_list(raw_mc, default=[]) if isinstance(raw_mc, str) else list(raw_mc)
                if len(parsed_mc) == 5 and all(float(v) > 0 for v in parsed_mc):
                    max_credits = [float(parsed_mc[i]) for i in range(5)]

        return user_credits, max_credits

    # ------------------------------------------------------------------
    # Rule Evaluation Core (backed by src.scoring.RuleBasedEventScorer)
    # ------------------------------------------------------------------

    def _fallback_bounds_for_missing_metadata(
        self,
        criterion_id: str,
        canon_role: str,
        spec: Dict[str, Any],
        missing_fields: Sequence[str],
        inferred_legacy_level: Optional[str],
    ) -> Tuple[bool, float, float, float, str, Optional[str], Tuple[str, ...]]:
        """Compute conservative fallback points when multi-band objective metadata is absent."""
        point_rule = str(spec.get("point_rule") or "")
        canon_role_enum = _DB_TO_CANON_ROLE.get(canon_role, CanonicalRole.PARTICIPANT)
        warn_list: List[str] = []

        if point_rule == "level_variant":
            variants = spec.get("level_variants") or {}
            vals = [float(v) for v in variants.values() if float(v) > 0]
            min_p, max_p = (min(vals), max(vals)) if vals else (0.0, 0.0)
            warn_list.append("level_missing_conservative_fallback")
            return min_p > 0, min_p, min_p, max_p, "rule_fallback", None, tuple(warn_list)

        if point_rule == "duration_variant":
            bands = spec.get("duration_bands") or {}
            vals = [float(b["points"]) for b in bands.values() if isinstance(b, Mapping)]
            min_p, max_p = (min(vals), max(vals)) if vals else (0.0, 0.0)
            warn_list.append("duration_missing_conservative_fallback")
            return min_p > 0, min_p, min_p, max_p, "rule_fallback", None, tuple(warn_list)

        if point_rule == "role_level_variant":
            role_table = (spec.get("role_level_variants") or {}).get(canon_role_enum.value, {})
            if not role_table:
                warn_list.append("role_not_defined_for_criterion")
                return False, 0.0, 0.0, 0.0, "rule", "role_undefined", tuple(warn_list)

            # Explicit CLASS level + COLLABORATOR is omitted in regulation 3.14/4.4 -> 0 pts
            if canon_role_enum == CanonicalRole.COLLABORATOR and inferred_legacy_level == "lop":
                warn_list.append("role_level_not_defined_in_regulation")
                return False, 0.0, 0.0, 0.0, "rule", "role_level_undefined", tuple(warn_list)

            vals = [float(v) for v in role_table.values() if float(v) > 0]
            min_p, max_p = (min(vals), max(vals)) if vals else (0.0, 0.0)
            warn_list.append("level_missing_conservative_fallback")
            return min_p > 0, min_p, min_p, max_p, "rule_fallback", None, tuple(warn_list)

        if point_rule == "role_variant":
            # Passing PARTICIPANT into role-specific criterion (1.7) has no participant tier
            warn_list.append("role_not_defined_for_criterion")
            return False, 0.0, 0.0, 0.0, "rule", "role_undefined", tuple(warn_list)

        if point_rule == "award_tier_variant":
            tiers = spec.get("award_tiers") or {}
            vals = [float(v) for v in tiers.values() if float(v) > 0]
            min_p, max_p = (min(vals), max(vals)) if vals else (0.0, 0.0)
            exp_p = 10.0 if criterion_id == "5.1" else max_p
            warn_list.append("award_tier_missing_conservative_fallback")
            return min_p > 0, exp_p, min_p, max_p, "rule_fallback", None, tuple(warn_list)

        if point_rule in (
            "team_threshold_and_level",
            "selection_mode_match",
            "level_threshold",
            "publication_level_match",
            "licensed_org_award",
        ):
            base_pts = float(spec.get("points") or 0.0)
            # If objective field is present yet conflicted/wrong, do NOT award fallback points
            if not missing_fields:
                warn_list.append("objective_condition_mismatch")
                return False, 0.0, 0.0, 0.0, "rule", "condition_mismatch", tuple(warn_list)
            # Missing metadata on an already-classified fixed-value criterion: conservative rule_fallback
            warn_list.append(f"{'_'.join(missing_fields)}_missing_fallback")
            return base_pts > 0, base_pts, base_pts, base_pts, "rule_fallback", None, tuple(warn_list)

        return False, 0.0, 0.0, 0.0, "rule", "unclassified", ("needs_review_missing_metadata",)

    def estimate_event_credit(
        self,
        event_or_id: Optional[Union[int, str, Mapping[str, Any], EventNormalized]] = None,
        rubric_item_id_or_role: Optional[str] = None,
        ledger: Optional[UserLedger] = None,
        role: Optional[str] = "participant",
        inferred_level: Optional[str] = None,
        inferred_duration: Optional[str] = None,
        explicit_points: Optional[float] = None,
        *,
        event: Optional[Union[int, str, Mapping[str, Any], EventNormalized]] = None,
        rubric_item_id: Optional[str] = None,
        user_credits: Optional[Sequence[Union[int, float]]] = None,
        max_credit: Optional[Sequence[Union[int, float]]] = None,
        use_cached_min_credit: Optional[bool] = None,
    ) -> CreditEstimate:
        """Evaluate eligibility, `(P_exp, P_min, P_max)`, `P_eff`, `source`, and `rule_version`.

        Supports BOTH:
          - Legacy DB / dict callers: `estimate_event_credit(event_or_id, role='participant', user_credits=...)`
          - Protocol callers (`P5`/`P6`): `estimate_event_credit(event=ev, rubric_item_id=ref, ledger=ledger, role='participant')`
        """
        target = event if event is not None else event_or_id
        if target is None:
            raise TypeError("estimate_event_credit() missing required event or event_id")

        # Resolve ambiguous 2nd positional arg (`rubric_item_id_or_role`) cleanly
        eff_role_input = role
        eff_rubric_param = rubric_item_id
        if rubric_item_id_or_role is not None:
            candidate_str = str(rubric_item_id_or_role).strip()
            if eff_rubric_param is None and self.rules.resolve_category_to_criterion(candidate_str) is not None:
                eff_rubric_param = candidate_str
            else:
                eff_role_input = candidate_str

        # Default use_cached_min_credit to True for Recommendation Protocol callers (`ledger is not None`)
        should_use_cached_min = (
            bool(use_cached_min_credit)
            if use_cached_min_credit is not None
            else (ledger is not None)
        )

        # Normalize role strictly
        canon_role, role_state = normalize_role_strict(eff_role_input)
        resolved_role_label = canon_role if role_state != "UNKNOWN" else str(eff_role_input or "").strip()

        ev = self._load_event(target)
        if not ev:
            eid_val = self._parse_numeric_id(target) if isinstance(target, (int, str)) else None
            if eid_val is None and isinstance(target, str):
                eid_val = target
            return CreditEstimate(
                event_id=eid_val,
                category=None,
                rubric_item_id=None,
                role=resolved_role_label or "participant",
                is_credit_eligible=False,
                expected_points=0.0,
                min_points=0.0,
                max_points=0.0,
                effective_points=0.0,
                source="rule",
                capped_by="unclassified",
                warnings=("event_not_found",),
                rule_version=self.rule_version,
                scoring_status=ScoringStatus.SKIPPED.value,
            )

        raw_eid = ev.get("event_id")
        if isinstance(raw_eid, int) and not isinstance(raw_eid, bool):
            out_eid: Optional[Union[int, str]] = int(raw_eid)
        elif raw_eid is not None and str(raw_eid).strip():
            s_eid = str(raw_eid).strip()
            out_eid = int(s_eid) if s_eid.isdigit() else s_eid
        else:
            out_eid = None

        if bool(ev.get("is_cancelled", False)):
            raw_c, raw_sub_c = parse_event_category(
                ev.get("category") if not isinstance(ev.get("category"), (list, tuple, dict)) else None
            )
            return CreditEstimate(
                event_id=out_eid,
                category=raw_c,
                rubric_item_id=raw_sub_c,
                role=resolved_role_label or "participant",
                is_credit_eligible=False,
                expected_points=0.0,
                min_points=0.0,
                max_points=0.0,
                effective_points=0.0,
                source="rule",
                capped_by="cancelled",
                warnings=("event_cancelled",),
                rule_version=self.rule_version,
                scoring_status=ScoringStatus.SKIPPED.value,
            )

        meta = ev.get("metadata") if isinstance(ev.get("metadata"), Mapping) else {}
        warnings: List[str] = []

        # Fast-path DB group-level min_credit contract (`db_category` + `db_min_credit` with no rubric_item_id)
        db_cat_raw = meta.get("db_category")
        if db_cat_raw is None and not isinstance(ev.get("category"), (list, tuple, dict)):
            db_cat_raw = ev.get("category")
        db_cat_int, db_sub_ref = parse_event_category(db_cat_raw)
        if db_sub_ref and not eff_rubric_param:
            eff_rubric_param = db_sub_ref
        raw_db_min = ev.get("min_credit") if ev.get("min_credit") is not None else meta.get("db_min_credit")
        if (
            isinstance(target, EventNormalized)
            and not eff_rubric_param
            and not (isinstance(ev.get("classification"), Mapping) and ev["classification"].get("predicted_criterion_ref"))
            and db_cat_int is not None
            and raw_db_min is not None
        ):
            cat_int = db_cat_int
            grp = CATEGORY_TO_GROUP_ID.get(cat_int)
            raw_pts = max(0.0, float(raw_db_min))
            eff_pts, capped_by = self._apply_caps(
                raw_pts=raw_pts,
                cat_int=cat_int,
                user_credits=user_credits,
                max_credit=max_credit,
                ledger=ledger,
            )
            return CreditEstimate(
                event_id=out_eid,
                category=cat_int if grp else None,
                group_id=grp,
                rubric_item_id=None,
                role=resolved_role_label or "participant",
                is_credit_eligible=raw_pts > 0.0 and (eff_pts > 0.0 or (ledger is None and user_credits is None)),
                expected_points=raw_pts,
                min_points=raw_pts,
                max_points=raw_pts,
                effective_points=eff_pts,
                source="explicit",
                capped_by=capped_by,
                warnings=("db_min_credit_group_level",),
                rule_version=self.rule_version,
                scoring_status=ScoringStatus.SCORED.value if raw_pts > 0.0 else ScoringStatus.NEEDS_REVIEW.value,
            )

        # Reject unknown non-empty roles strictly
        if role_state == "UNKNOWN":
            return CreditEstimate(
                event_id=out_eid,
                category=db_cat_int,
                rubric_item_id=eff_rubric_param,
                role=resolved_role_label,
                is_credit_eligible=False,
                expected_points=0.0,
                min_points=0.0,
                max_points=0.0,
                effective_points=0.0,
                source="rule",
                capped_by="unknown_role",
                warnings=("unknown_role",),
                rule_version=self.rule_version,
                scoring_status=ScoringStatus.NEEDS_REVIEW.value,
                missing_fields=("role",),
            )

        # 1. Resolve rubric item ID & category
        if eff_rubric_param:
            base_item_id = self.rules.resolve_category_to_criterion(str(eff_rubric_param))
            if base_item_id is not None:
                spec_b = self.rules.get_criterion(base_item_id) or {}
                category = GROUP_ID_TO_CATEGORY.get(str(spec_b.get("group") or ""))
            else:
                category = None
        else:
            base_item_id, category = infer_rubric_item(ev)

        # Respect upstream CLF NO_MATCH / SKIPPED / NEEDS_REVIEW when no explicit override was provided
        cls_obj = ev.get("classification") if isinstance(ev.get("classification"), Mapping) else None
        if not eff_rubric_param and cls_obj is not None:
            cls_st = str(cls_obj.get("status") or "").strip().upper()
            pol = self.rules.classification_status_policy.get(cls_st)
            if pol == "SKIPPED":
                return CreditEstimate(
                    event_id=out_eid,
                    category=None,
                    rubric_item_id=None,
                    role=canon_role,
                    is_credit_eligible=False,
                    expected_points=0.0,
                    min_points=0.0,
                    max_points=0.0,
                    effective_points=0.0,
                    source="rule",
                    capped_by="unclassified",
                    warnings=(f"classification_{cls_st.lower()}",),
                    rule_version=self.rule_version,
                    scoring_status=ScoringStatus.SKIPPED.value,
                )
            if pol == "NEEDS_REVIEW":
                return CreditEstimate(
                    event_id=out_eid,
                    category=category,
                    rubric_item_id=base_item_id,
                    role=canon_role,
                    is_credit_eligible=False,
                    expected_points=0.0,
                    min_points=0.0,
                    max_points=0.0,
                    effective_points=0.0,
                    source="rule",
                    capped_by="needs_review",
                    warnings=("classification_needs_review",),
                    rule_version=self.rule_version,
                    scoring_status=ScoringStatus.NEEDS_REVIEW.value,
                )

        # Mandatory 6.4 event -> 0 bonus credit + mandatory penalty flag
        if base_item_id == "6.4":
            src_64 = self.rules.get_source_reference("6.4")
            return CreditEstimate(
                event_id=out_eid,
                category=None,
                group_id="P",
                rubric_item_id="6.4",
                role=canon_role,
                is_credit_eligible=False,
                expected_points=0.0,
                min_points=0.0,
                max_points=0.0,
                effective_points=0.0,
                source="rule",
                capped_by="penalty_group",
                warnings=("mandatory_event_avoid_penalty",),
                rule_version=self.rule_version,
                scoring_status=ScoringStatus.NEEDS_REVIEW.value,
                source_reference=src_64.to_dict() if src_64 else None,
            )

        # 2. Check explicit negation or explicit announced DRL points
        is_negated, parsed_explicit_pts = extract_explicit_points(ev, role=canon_role)
        if is_negated:
            return CreditEstimate(
                event_id=out_eid,
                category=category,
                rubric_item_id=base_item_id,
                role=canon_role,
                is_credit_eligible=False,
                expected_points=0.0,
                min_points=0.0,
                max_points=0.0,
                effective_points=0.0,
                source="explicit",
                capped_by="explicit_negation",
                warnings=("explicit_non_drl_negation",),
                rule_version=self.rule_version,
                scoring_status=ScoringStatus.SKIPPED.value,
            )

        resolved_explicit_pts: Optional[float] = (
            float(explicit_points)
            if explicit_points is not None
            else (float(parsed_explicit_pts) if parsed_explicit_pts is not None else None)
        )

        # Handle unmapped event
        if base_item_id is None or self.rules.get_criterion(base_item_id) is None:
            if resolved_explicit_pts is not None:
                fallback_cat = category if category is not None else 3
                expected_pts = max(0.0, resolved_explicit_pts)
                min_pts = max_pts = expected_pts
                source = "explicit"
                eff_item_id = None
                inferred_lv = None
                inferred_dur = None
                sc_status = ScoringStatus.SCORED.value
                sc_src_ref = None
                sc_missing: Tuple[str, ...] = ()
                is_eligible_rule = expected_pts > 0.0
                rule_capped_by = None
            else:
                return CreditEstimate(
                    event_id=out_eid,
                    category=category,
                    rubric_item_id=None,
                    role=canon_role,
                    is_credit_eligible=False,
                    expected_points=0.0,
                    min_points=0.0,
                    max_points=0.0,
                    effective_points=0.0,
                    source="rule",
                    capped_by="unclassified",
                    warnings=("unmapped_event",),
                    rule_version=self.rule_version,
                    scoring_status=ScoringStatus.NEEDS_REVIEW.value,
                )
        else:
            # 3. Evaluate through the new deterministic src.scoring.RuleBasedEventScorer
            if inferred_level is not None:
                norm_lv, lv_st = self.rules.normalize_level(inferred_level)
                inferred_lv = _CANON_TO_LEGACY_LEVEL.get(norm_lv.value) if (lv_st == "OK" and norm_lv) else inferred_level
            else:
                inferred_lv = extract_event_level(ev)

            if inferred_duration is not None:
                inferred_dur = inferred_duration
            else:
                inferred_dur = extract_duration_bucket(ev)

            meta_override: Dict[str, Any] = dict(meta)
            canon_lvl_override = (
                self.rules.normalize_level(inferred_level)[0].value
                if (inferred_level and self.rules.normalize_level(inferred_level)[1] == "OK")
                else _extract_canonical_level_override(ev, inferred_lv)
            )
            if canon_lvl_override:
                meta_override["activity_level"] = canon_lvl_override

            if inferred_dur and "volunteer_duration_hours" not in meta_override and "duration_bucket" not in meta_override:
                if inferred_dur in _DURATION_LEGACY_TO_HOURS:
                    meta_override["volunteer_duration_hours"] = _DURATION_LEGACY_TO_HOURS[inferred_dur]
                elif inferred_dur in _DURATION_LEGACY_TO_BUCKET:
                    meta_override["duration_bucket"] = _DURATION_LEGACY_TO_BUCKET[inferred_dur]

            if base_item_id in ("5.1", "5.2") and "award_tier" not in meta_override:
                tier_hint = _resolve_award_tier_hint(ev, base_item_id)
                if tier_hint:
                    meta_override["award_tier"] = tier_hint

            synthetic_cls = {
                "status": "PREDICTED",
                "predicted_criterion_ref": base_item_id,
                "predicted_group_id": str(self.rules.get_criterion(base_item_id)["group"]),
            }
            synthetic_event = {
                "event_id": "eval_tmp",
                "title": ev.get("title") or "",
                "description": ev.get("description") or "",
                "start_datetime": ev.get("start_datetime") or ev.get("event_start_datetime"),
                "end_datetime": ev.get("end_datetime") or ev.get("event_end_datetime"),
                "classification": synthetic_cls,
                "metadata": meta_override,
            }
            scorer = RuleBasedEventScorer(
                rules=self.rules,
                repository=InMemoryEventRepository([synthetic_event]),
            )
            score_res = scorer.calculate_event_score(
                "eval_tmp",
                canon_role,
                metadata_override=meta_override,
            )

            eff_item_id = score_res.criterion_id or base_item_id
            resolved_spec = self.rules.get_criterion(eff_item_id) or {}
            resolved_grp = str(score_res.group or resolved_spec.get("group") or "")
            fallback_cat = GROUP_ID_TO_CATEGORY.get(resolved_grp)
            sc_status = score_res.status
            sc_src_ref = score_res.source_reference.to_dict() if score_res.source_reference else None
            sc_missing = tuple(score_res.missing_fields)

            if eff_item_id != base_item_id:
                warnings.append(f"role_redirected_to:{eff_item_id}")

            # Symmetric exclusive_with against existing ledger entries
            if ledger is not None:
                conflict = self._find_exclusive_conflict(eff_item_id, ledger)
                if conflict:
                    warnings.append(f"exclusive_with_existing:{','.join(sorted(conflict))}")
                    return CreditEstimate(
                        event_id=out_eid,
                        category=fallback_cat,
                        group_id=resolved_grp or None,
                        rubric_item_id=eff_item_id,
                        role=canon_role,
                        is_credit_eligible=False,
                        expected_points=0.0,
                        min_points=0.0,
                        max_points=0.0,
                        effective_points=0.0,
                        source="rule",
                        capped_by="exclusive_with",
                        inferred_level=inferred_lv,
                        inferred_duration=inferred_dur,
                        warnings=tuple(warnings),
                        rule_version=self.rule_version,
                        scoring_status=ScoringStatus.SKIPPED.value,
                        source_reference=sc_src_ref,
                    )

            if resolved_explicit_pts is not None:
                expected_pts = max(0.0, resolved_explicit_pts)
                min_pts = max_pts = expected_pts
                source = "explicit"
                is_eligible_rule = expected_pts > 0.0
                rule_capped_by = None
            elif score_res.status == ScoringStatus.SCORED.value and score_res.points is not None:
                pts_val = float(score_res.points)
                if pts_val <= 0.0 or resolved_grp == "P":
                    expected_pts = min_pts = max_pts = 0.0
                    source = "rule"
                    is_eligible_rule = False
                    rule_capped_by = "penalty_group"
                else:
                    expected_pts = min_pts = max_pts = pts_val
                    source = "rule"
                    is_eligible_rule = True
                    rule_capped_by = None
            elif score_res.status in (ScoringStatus.NOT_EVENT_SCORABLE.value, ScoringStatus.SKIPPED.value):
                expected_pts = min_pts = max_pts = 0.0
                source = "rule"
                is_eligible_rule = False
                rule_capped_by = "not_event_scorable" if score_res.status == ScoringStatus.NOT_EVENT_SCORABLE.value else "skipped"
                warnings.append(score_res.status.lower())
            else:
                # NEEDS_REVIEW due to missing objective metadata or undefined role-level
                (
                    is_eligible_rule,
                    expected_pts,
                    min_pts,
                    max_pts,
                    source,
                    rule_capped_by,
                    fb_warnings,
                ) = self._fallback_bounds_for_missing_metadata(
                    criterion_id=eff_item_id,
                    canon_role=canon_role,
                    spec=resolved_spec,
                    missing_fields=score_res.missing_fields,
                    inferred_legacy_level=inferred_lv,
                )
                warnings.extend(fb_warnings)

        # 4. Workflow Step 2: When Recommendation / gain_calc runs, incorporate cached `events.min_credit`
        if (
            should_use_cached_min
            and canon_role == "participant"
            and isinstance(raw_db_min, (int, float))
            and not isinstance(raw_db_min, bool)
            and int(raw_db_min) >= 0
            and eff_item_id != "6.4"
            and not is_negated
            and resolved_explicit_pts is None
        ):
            cached = float(int(raw_db_min))
            min_pts = min(min_pts, cached) if min_pts > 0 else cached
            expected_pts = cached
            is_eligible_rule = cached > 0.0
            if "used_cached_min_credit" not in warnings:
                warnings.append("used_cached_min_credit")

        final_cat = fallback_cat if "fallback_cat" in locals() and fallback_cat is not None else category
        final_grp = CATEGORY_TO_GROUP_ID.get(final_cat) if final_cat is not None else None

        # 5. Apply Remaining-Rubric-Aware caps (`user_credits` or `ledger`)
        effective_pts, cap_reason = self._apply_caps(
            raw_pts=expected_pts if is_eligible_rule else 0.0,
            cat_int=final_cat,
            user_credits=user_credits,
            max_credit=max_credit,
            ledger=ledger,
        )
        capped_by = cap_reason if cap_reason is not None else rule_capped_by

        has_ledger_or_credits = (ledger is not None) or (user_credits is not None)
        is_eligible = is_eligible_rule and expected_pts > 0.0 and (effective_pts > 0.0 or not has_ledger_or_credits)

        return CreditEstimate(
            event_id=out_eid,
            category=final_cat,
            group_id=final_grp,
            rubric_item_id=eff_item_id,
            role=canon_role,
            is_credit_eligible=is_eligible,
            expected_points=expected_pts,
            min_points=min_pts,
            max_points=max_pts,
            effective_points=effective_pts,
            source=source,
            capped_by=capped_by,
            inferred_level=locals().get("inferred_lv"),
            inferred_duration=locals().get("inferred_dur"),
            warnings=tuple(warnings),
            rule_version=self.rule_version,
            scoring_status=locals().get("sc_status"),
            source_reference=locals().get("sc_src_ref"),
            missing_fields=locals().get("sc_missing", ()),
        )

    def _find_exclusive_conflict(self, target_item_id: str, ledger: UserLedger) -> set[str]:
        direct_excl = set(_EXCLUSIVE_CRITERIA_PAIRS.get(target_item_id, ()))
        conflict: set[str] = set()
        for entry in ledger.entries:
            eid = str(entry.rubric_item_id).strip()
            existing_excl = set(_EXCLUSIVE_CRITERIA_PAIRS.get(eid, ()))
            if eid in direct_excl or target_item_id in existing_excl:
                conflict.add(eid)
        return conflict

    def _apply_caps(
        self,
        *,
        raw_pts: float,
        cat_int: Optional[int],
        user_credits: Optional[Sequence[Union[int, float]]],
        max_credit: Optional[Sequence[Union[int, float]]],
        ledger: Optional[UserLedger],
    ) -> Tuple[float, Optional[str]]:
        """Clamp `raw_pts` to remaining group cap and remaining total 100 cap."""
        effective_pts = max(0.0, float(raw_pts))
        if cat_int is None or not (1 <= cat_int <= 5):
            return effective_pts, None

        if ledger is not None:
            eval_res = self.evaluate_ledger(ledger)
            grp = CATEGORY_TO_GROUP_ID[cat_int]
            rem_cat = eval_res.remaining_cap_by_group.get(grp, 0.0)
            rem_total = max(0.0, self.total_max - eval_res.total_score)
        elif user_credits is not None:
            u_creds = _coerce_5_floats(user_credits, (0, 0, 0, 0, 0))
            m_creds = _coerce_5_floats(max_credit, DEFAULT_MAX_CREDIT)
            cat_idx = cat_int - 1
            rem_cat = max(0.0, m_creds[cat_idx] - max(0.0, u_creds[cat_idx]))
            current_total = sum(min(m_creds[i], max(0.0, u_creds[i])) for i in range(5))
            rem_total = max(0.0, float(self.total_max) - current_total)
        else:
            return effective_pts, None

        capped_by: Optional[str] = None
        if effective_pts > 0.0:
            if rem_cat <= 0.0:
                effective_pts = 0.0
                capped_by = "group"
            elif rem_total <= 0.0:
                effective_pts = 0.0
                capped_by = "total"
            else:
                if effective_pts > rem_cat:
                    effective_pts = rem_cat
                    capped_by = "group"
                if effective_pts > rem_total:
                    effective_pts = rem_total
                    capped_by = "total"
        return effective_pts, capped_by

    def credit_calc(
        self,
        event_or_id: Union[int, str, Mapping[str, Any], EventNormalized],
        role: Optional[str] = "participant",
    ) -> int:
        """Compute integer DRL credit for `(event_or_id, role)` using drl2025 rules."""
        est = self.estimate_event_credit(
            event_or_id,
            role=role,
            use_cached_min_credit=False,
        )
        return est.credit

    @staticmethod
    def _is_probable_event_identifier(val: Any) -> bool:
        if isinstance(val, (int, Mapping, CreditEstimate, SchemaCreditEstimate, EventNormalized)):
            return True
        if isinstance(val, str):
            s = val.strip()
            return s.isdigit() or s.lower().startswith("db_")
        return False

    def _resolve_gain_arguments(
        self,
        first_arg: Any,
        second_arg: Any,
        *,
        event_id: Any = None,
        user_id: Any = None,
    ) -> Tuple[Any, Any]:
        """Support BOTH `(event_or_estimate, user_or_id)` and `(user_id, event_id)` signatures."""
        if event_id is not None or user_id is not None:
            ev_target = event_id if event_id is not None else first_arg
            u_target = user_id if user_id is not None else second_arg
            return ev_target, u_target

        # Auto-detect swapped `(user_id, event_id)` positional invocation
        if (
            isinstance(first_arg, str)
            and not self._is_probable_event_identifier(first_arg)
            and self._is_probable_event_identifier(second_arg)
        ):
            return second_arg, first_arg
        return first_arg, second_arg

    def gain_calc_with_details(
        self,
        event_or_estimate: Optional[Union[int, str, Mapping[str, Any], CreditEstimate, SchemaCreditEstimate, EventNormalized]] = None,
        user_or_id: Optional[Union[str, Mapping[str, Any]]] = None,
        *,
        event_id: Optional[Union[int, str]] = None,
        user_id: Optional[str] = None,
        role: Optional[str] = "participant",
        user_credits: Optional[Sequence[Union[int, float]]] = None,
        max_credit: Optional[Sequence[Union[int, float]]] = None,
        target_credits: Optional[Sequence[Union[int, float]]] = None,
        p_ref: float = GAIN_P_REF,
        gap_floor: float = GAIN_GAP_FLOOR,
        fallback_min_weight: float = GAIN_FALLBACK_MIN_WEIGHT,
        source_reliability: Optional[Mapping[str, float]] = None,
        db_min_credit: Optional[int] = None,
    ) -> Tuple[float, Dict[str, Any]]:
        """Compute normalized `Gain` in `[0.0, 1.0]` using DB `min_credit` & `CreditCalculator` rules.

        Formula:
          - If `not credit.is_credit_eligible` or `credit.effective_points <= 0`: Gain = 0.0
          - Else:
              P_use = min(P_eff, w_min * P_min + (1 - w_min) * P_exp)  if source == "rule_fallback"
                    = P_eff                                             otherwise
              Gain  = clip_[0, 1]( min(1.0, P_use / p_ref) * (gap_floor + (1 - gap_floor) * target_gap_c / M_c) * r_src )
        """
        ev_arg, u_arg = self._resolve_gain_arguments(
            event_or_estimate,
            user_or_id,
            event_id=event_id,
            user_id=user_id,
        )
        if ev_arg is None:
            raise TypeError("gain_calc_with_details() missing required event or CreditEstimate")

        loaded_u_creds, loaded_m_creds = self._load_user_and_rubric(u_arg)
        u_creds = _coerce_5_floats(user_credits, loaded_u_creds or (0, 0, 0, 0, 0))
        m_creds = _coerce_5_floats(max_credit, loaded_m_creds)
        t_creds = _coerce_5_floats(target_credits, m_creds)
        rel_map = dict(SOURCE_RELIABILITY)
        if source_reliability:
            rel_map.update({str(k): float(v) for k, v in source_reliability.items()})

        used_db_min_credit: Optional[int] = int(db_min_credit) if db_min_credit is not None else None
        family_capped_zero = False

        if isinstance(ev_arg, (CreditEstimate, SchemaCreditEstimate)):
            credit_obj = ev_arg
            cat_int = (
                ev_arg.category
                if isinstance(ev_arg, CreditEstimate)
                else GROUP_ID_TO_CATEGORY.get(str(ev_arg.group_id or ""))
            )
            if (user_credits is not None or u_arg is not None) and cat_int and 1 <= cat_int <= 5:
                c_idx = cat_int - 1
                rem_cat = max(0.0, m_creds[c_idx] - max(0.0, u_creds[c_idx]))
                cur_tot = sum(min(m_creds[i], max(0.0, u_creds[i])) for i in range(5))
                rem_tot = max(0.0, float(self.total_max) - cur_tot)
                p_eff = max(0.0, min(float(credit_obj.effective_points), rem_cat, rem_tot))
                is_elig = bool(credit_obj.is_credit_eligible) and p_eff > 0.0
            else:
                p_eff = float(credit_obj.effective_points)
                is_elig = bool(credit_obj.is_credit_eligible)
        else:
            ev_loaded = self._load_event(ev_arg)
            if ev_loaded is not None and used_db_min_credit is None:
                raw_mc = ev_loaded.get("min_credit")
                if raw_mc is None and isinstance(ev_loaded.get("metadata"), Mapping):
                    raw_mc = ev_loaded["metadata"].get("db_min_credit")
                if isinstance(raw_mc, (int, float)) and not isinstance(raw_mc, bool):
                    used_db_min_credit = int(raw_mc)

            credit_obj = self.estimate_event_credit(
                ev_loaded if ev_loaded is not None else ev_arg,
                role=role,
                user_credits=u_creds,
                max_credit=m_creds,
                use_cached_min_credit=True,
            )
            cat_int = credit_obj.category
            p_eff = credit_obj.effective_points
            is_elig = credit_obj.is_credit_eligible
            if ev_loaded is not None and p_eff > 0.0:
                uid_str = (
                    str(u_arg.get("user_id") or "").strip()
                    if isinstance(u_arg, Mapping)
                    else (str(u_arg).strip() if isinstance(u_arg, str) else "")
                )
                ev_num_id = self._parse_numeric_id(ev_loaded.get("event_id"))
                parent_num_id = self._parse_numeric_id(ev_loaded.get("parent_event_id"))
                if uid_str and ev_num_id is not None:
                    already_family = self._get_family_credited_points_readonly(uid_str, ev_num_id, parent_num_id)
                    if already_family > 0:
                        rem_family = max(0.0, float(credit_obj.credit) - float(already_family))
                        p_eff = min(p_eff, rem_family)
                        if p_eff <= 0.0:
                            is_elig = False
                            family_capped_zero = True

        if (not is_elig) or p_eff <= 0.0 or cat_int is None or not (1 <= cat_int <= 5):
            return 0.0, {
                "is_credit_eligible": False,
                "p_eff": 0.0,
                "p_use": 0.0,
                "g_pts": 0.0,
                "target_gap_c": 0.0,
                "group_gap_points": 0.0,
                "m_c": 0.0,
                "group_cap": 0.0,
                "gap_ratio": 0.0,
                "m_gap": 0.0,
                "r_src": 0.0,
                "source": credit_obj.source,
                "category": cat_int,
                "group_id": CATEGORY_TO_GROUP_ID.get(cat_int) if cat_int else None,
                "rubric_item_id": credit_obj.rubric_item_id,
                "db_min_credit": used_db_min_credit,
                "rule_version": self.rule_version,
                "engine": "src.credit_calculation.credit_calculator.CreditCalculator",
                "reason": "already_credited_in_parent_event_group" if family_capped_zero else "no_positive_credit_points",
            }

        if credit_obj.source == "rule_fallback":
            w_min = max(0.0, min(1.0, float(fallback_min_weight)))
            blended = w_min * float(credit_obj.min_points) + (1.0 - w_min) * float(credit_obj.expected_points)
            p_use = min(p_eff, blended)
        else:
            p_use = p_eff

        g_pts = min(1.0, max(0.0, p_use / max(1e-6, float(p_ref))))

        cat_idx = cat_int - 1
        m_c = max(1.0, float(m_creds[cat_idx]))
        current_c = min(m_c, max(0.0, float(u_creds[cat_idx])))
        target_c = min(m_c, max(0.0, float(t_creds[cat_idx])))
        target_gap_c = max(0.0, target_c - current_c)

        gap_ratio = max(0.0, min(1.0, target_gap_c / m_c))
        g_floor = max(0.0, min(1.0, float(gap_floor)))
        m_gap = g_floor + (1.0 - g_floor) * gap_ratio

        r_src = float(rel_map.get(credit_obj.source, 0.90))
        gain = round(max(0.0, min(1.0, g_pts * m_gap * r_src)), 6)

        return gain, {
            "is_credit_eligible": True,
            "p_min": round(float(credit_obj.min_points), 4),
            "p_exp": round(float(credit_obj.expected_points), 4),
            "p_eff": round(p_eff, 4),
            "p_use": round(p_use, 4),
            "g_pts": round(g_pts, 6),
            "target_gap_c": round(target_gap_c, 4),
            "group_gap_points": round(target_gap_c, 4),
            "m_c": round(m_c, 4),
            "group_cap": round(m_c, 4),
            "gap_ratio": round(gap_ratio, 6),
            "m_gap": round(m_gap, 6),
            "r_src": round(r_src, 6),
            "source": credit_obj.source,
            "category": cat_int,
            "group_id": CATEGORY_TO_GROUP_ID[cat_int],
            "rubric_item_id": credit_obj.rubric_item_id,
            "db_min_credit": used_db_min_credit,
            "rule_version": self.rule_version,
            "engine": "src.credit_calculation.credit_calculator.CreditCalculator",
        }

    def gain_calc(
        self,
        event_or_estimate: Optional[Union[int, str, Mapping[str, Any], CreditEstimate, SchemaCreditEstimate, EventNormalized]] = None,
        user_or_id: Optional[Union[str, Mapping[str, Any]]] = None,
        *,
        event_id: Optional[Union[int, str]] = None,
        user_id: Optional[str] = None,
        role: Optional[str] = "participant",
        user_credits: Optional[Sequence[Union[int, float]]] = None,
        max_credit: Optional[Sequence[Union[int, float]]] = None,
        target_credits: Optional[Sequence[Union[int, float]]] = None,
    ) -> float:
        """Return normalized `gain` in `[0.0, 1.0]` for recommendation scoring."""
        gain, _ = self.gain_calc_with_details(
            event_or_estimate,
            user_or_id=user_or_id,
            event_id=event_id,
            user_id=user_id,
            role=role,
            user_credits=user_credits,
            max_credit=max_credit,
            target_credits=target_credits,
        )
        return gain

    # ------------------------------------------------------------------
    # SYSTEM_ARCHITECTURE.md Database Workflows (`CRD(S)` & `CRD(U)`)
    # ------------------------------------------------------------------

    def update_missing_min_credits(
        self,
        *,
        backfill_null_category: bool = False,
        classification_by_event_id: Optional[Dict[int, Dict[str, Any]]] = None,
        recompute_existing: bool = False,
        signal_bus: Optional[SignalBus] = None,
    ) -> int:
        """CRD(S) workflow: populate `events.min_credit` using `credit_calc(event_id, 'participant')`."""
        cls_map = (
            classification_by_event_id
            if classification_by_event_id is not None
            else self._classification_override
        )
        where_min = "" if recompute_existing else " AND min_credit IS NULL"
        rows = self.db.fetch_all(
            f"SELECT * FROM events WHERE is_cancelled = FALSE{where_min} ORDER BY event_id ASC;",
            table="events",
        )
        updated = 0
        for ev in rows:
            eid = int(ev["event_id"])
            stored_cls = cls_map.get(eid) if cls_map else None
            if stored_cls is None:
                stored_cls = self._lookup_stored_classification(eid, ev.get("title"))
            if stored_cls is not None:
                ev["classification"] = stored_cls

            # Wait for CLF to populate `events.category` unless backfilling, explicitly NO_MATCH/6.4,
            # or already flagged mandatory/penalty-bearing
            ev_maj_cat, ev_sub_cat = parse_event_category(ev.get("category"))
            has_cat = (ev_maj_cat is not None) or (ev_sub_cat is not None)
            cls_ref = (stored_cls or {}).get("predicted_criterion_ref") if stored_cls else None
            cls_st = str((stored_cls or {}).get("status") or "").upper()
            ev_is_mand_row = bool(ev.get("is_mandatory", False)) or int(ev.get("penalty_credit") or 0) < 0
            if not has_cat and not backfill_null_category and not ev_is_mand_row:
                inferred_null_ref, _ = infer_rubric_item(ev)
                if inferred_null_ref != "6.4" and cls_ref != "6.4" and cls_st not in ("NO_MATCH", "SKIPPED_NOT_EVENT"):
                    continue

            est = self.estimate_event_credit(ev, role="participant", use_cached_min_credit=False)
            mandatory_info = self.get_mandatory_penalty_info(ev, credit=est)
            resolved_mandatory = bool(ev.get("is_mandatory", False)) or bool(mandatory_info.is_mandatory)
            resolved_penalty = min(0, int(ev.get("penalty_credit") or 0))
            if resolved_penalty == 0 and mandatory_info.penalty_if_missed is not None:
                resolved_penalty = min(0, int(round(mandatory_info.penalty_if_missed)))
            if resolved_penalty < 0:
                resolved_mandatory = True

            updates: Dict[str, Any] = {
                "min_credit": est.credit,
                "is_mandatory": resolved_mandatory,
                "penalty_credit": resolved_penalty,
            }
            if backfill_null_category and ev.get("category") is None:
                if est.rubric_item_id:
                    updates["category"] = str(est.rubric_item_id)
                elif est.category is not None:
                    updates["category"] = str(est.category)
            changed = self.db.update_records("events", updates, {"event_id": eid})
            if changed > 0:
                updated += 1
        active_bus = signal_bus if signal_bus is not None else default_signal_bus
        if updated > 0:
            active_bus.emit(
                SIGNAL_CREDIT_COMPLETED,
                CreditCompletedSignal(db=self.db, min_credits_updated=updated),
            )
        return updated

    def _compute_total_score_from_credits(
        self,
        u_credits: Sequence[Union[int, float]],
        max_caps: Sequence[Union[int, float]],
        penalty_points: int = 0,
    ) -> int:
        capped_sum = sum(
            min(float(max_caps[i]), max(0.0, float(u_credits[i])))
            for i in range(5)
        )
        pen = min(0, int(penalty_points or 0))
        return int(max(0, min(float(self.total_max), capped_sum) + pen))

    def _sync_user_penalty_points_in_tx(self, conn: Any, user_id: str) -> Dict[str, int]:
        """Recompute `users.penalty_points = event_penalty + manual_penalty` inside an open transaction."""
        ph = "%s" if self.db.is_postgres else "?"
        uid = str(user_id)
        sum_row = conn.execute(
            f"SELECT COALESCE(SUM(ev_pen), 0) AS ev_pen "
            f"FROM ("
            f"    SELECT MIN(COALESCE(penalty_credit, 0)) AS ev_pen "
            f"    FROM event_subscription "
            f"    WHERE user_id = {ph} AND status = 'missed' AND penalty_credit < 0 "
            f"    GROUP BY event_id"
            f") sub;",
            (uid,),
        ).fetchone()
        event_penalty = min(0, int((sum_row["ev_pen"] if sum_row is not None else 0) or 0))
        u_row = conn.execute(
            f"SELECT manual_penalty FROM users WHERE user_id = {ph};",
            (uid,),
        ).fetchone()
        manual_penalty = min(0, int((u_row["manual_penalty"] if u_row is not None else 0) or 0))
        penalty_points = max(-100, min(0, event_penalty + manual_penalty))
        if u_row is not None:
            conn.execute(
                f"UPDATE users SET penalty_points = {ph} WHERE user_id = {ph};",
                (penalty_points, uid),
            )
        return {
            "event_penalty": event_penalty,
            "manual_penalty": manual_penalty,
            "penalty_points": penalty_points,
        }

    def sync_user_penalty_points(self, user_id: str) -> Dict[str, int]:
        """Recompute and persist `users.penalty_points = SUM(missed penalty_credit) + manual_penalty`."""
        if not hasattr(self.db, "transaction"):
            return {"event_penalty": 0, "manual_penalty": 0, "penalty_points": 0}
        with self.db.transaction() as conn:
            return self._sync_user_penalty_points_in_tx(conn, str(user_id))

    def apply_subscription_penalty_for_status(
        self,
        user_id: str,
        event_id: int,
        new_status: str,
    ) -> Dict[str, int]:
        """Set `event_subscription.penalty_credit` for `new_status` and sync `users.penalty_points`."""
        uid = str(user_id)
        eid = int(event_id)
        st = str(new_status or "").strip()
        ph = "%s" if self.db.is_postgres else "?"
        with self.db.transaction() as conn:
            ev_pen = 0
            if st == "missed":
                ev_row = conn.execute(
                    f"SELECT penalty_credit FROM events WHERE event_id = {ph};",
                    (eid,),
                ).fetchone()
                if ev_row is not None:
                    raw_pen = min(0, int(ev_row["penalty_credit"] or 0))
                    if raw_pen < 0:
                        ev_pen = raw_pen
            conn.execute(
                f"UPDATE event_subscription SET penalty_credit = {ph} WHERE user_id = {ph} AND event_id = {ph};",
                (ev_pen, uid, eid),
            )
            res = self._sync_user_penalty_points_in_tx(conn, uid)
            return {"subscription_penalty": ev_pen, **res}

    def _resolve_family_credited_points_in_tx(
        self,
        conn: Any,
        user_id: str,
        event_id: int,
        parent_event_id: Optional[int],
        *,
        exclude_role: Optional[str] = None,
    ) -> int:
        """Sum already-awarded credits across parent, sibling sub-events, and other roles of `event_id`."""
        root_id = int(parent_event_id) if parent_event_id is not None else int(event_id)
        ph = "%s" if self.db.is_postgres else "?"
        if exclude_role:
            excl_clause = f"AND NOT (e.event_id = {ph} AND COALESCE(es.role, 'participant') = {ph})"
            params: Tuple[Any, ...] = (str(user_id), root_id, root_id, int(event_id), str(exclude_role))
        else:
            excl_clause = f"AND e.event_id != {ph}"
            params = (str(user_id), root_id, root_id, int(event_id))
        row = conn.execute(
            f"SELECT COALESCE(SUM(COALESCE(es.credit, 0)), 0) AS family_sum "
            f"FROM event_subscription es "
            f"JOIN events e ON e.event_id = es.event_id "
            f"WHERE es.user_id = {ph} "
            f"AND es.status = 'done' "
            f"AND es.credit IS NOT NULL "
            f"AND (e.event_id = {ph} OR e.parent_event_id = {ph}) "
            f"{excl_clause};",
            params,
        ).fetchone()
        if row is None:
            return 0
        return max(0, int(row["family_sum"] or 0))

    def _get_family_credited_points_readonly(
        self,
        user_id: str,
        event_id: int,
        parent_event_id: Optional[int],
        *,
        exclude_role: Optional[str] = None,
    ) -> int:
        root_id = int(parent_event_id) if parent_event_id is not None else int(event_id)
        if exclude_role:
            excl_clause = "AND NOT (e.event_id = ? AND COALESCE(es.role, 'participant') = ?)"
            params: Tuple[Any, ...] = (str(user_id), root_id, root_id, int(event_id), str(exclude_role))
        else:
            excl_clause = "AND e.event_id != ?"
            params = (str(user_id), root_id, root_id, int(event_id))
        row = self.db.fetch_one(
            "SELECT COALESCE(SUM(COALESCE(es.credit, 0)), 0) AS family_sum "
            "FROM event_subscription es "
            "JOIN events e ON e.event_id = es.event_id "
            "WHERE es.user_id = ? "
            "AND es.status = 'done' "
            "AND es.credit IS NOT NULL "
            "AND (e.event_id = ? OR e.parent_event_id = ?) "
            f"{excl_clause};",
            params,
        )
        if row is None:
            return 0
        return max(0, int(row.get("family_sum") or 0))

    def complete_and_score_subscription(
        self,
        user_id: str,
        event_id: int,
        role: Optional[str] = "participant",
        *,
        other_awards: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Workflow Step 3: record actual completed `role`, compute `real_credit = credit_calc(event_id, role)`,
        save `event_subscription.credit`, and update `users.credits[category - 1]` and total score.

        Caps total awarded credit across a `parent_event_id` family so attending multiple sub-events
        of the same parent event does not accumulate duplicate credits, while still allowing role upgrades.
        """
        canon_role, role_state = normalize_role_strict(role)
        if role_state == "UNKNOWN":
            raise ValueError(f"Invalid participation role: {role!r}")

        ev = self._load_event(int(event_id))
        if not ev:
            raise ValueError(f"Event not found: event_id={event_id}")

        est = self.estimate_event_credit(ev, role=canon_role, use_cached_min_credit=False)
        real_credit = est.credit
        ev_maj_cat, _ = parse_event_category(ev.get("category"))
        cat = ev_maj_cat if ev_maj_cat is not None else est.category
        parent_ev_id = self._parse_numeric_id(ev.get("parent_event_id"))

        with self.db.transaction() as conn:
            ph = "%s" if self.db.is_postgres else "?"
            existing_sub = conn.execute(
                f"SELECT credit FROM event_subscription WHERE user_id = {ph} AND event_id = {ph} AND role = {ph};",
                (str(user_id), int(event_id), canon_role),
            ).fetchone()
            prev_credit = (
                int(existing_sub["credit"])
                if existing_sub is not None and existing_sub["credit"] is not None
                else 0
            )
            other_family_credited = self._resolve_family_credited_points_in_tx(
                conn,
                str(user_id),
                int(event_id),
                parent_ev_id,
                exclude_role=canon_role,
            )
            if real_credit >= prev_credit:
                awarded_credit = max(prev_credit, real_credit - other_family_credited)
            else:
                awarded_credit = max(0, real_credit - other_family_credited)

            if existing_sub is None:
                u_prog_row = conn.execute(
                    f"SELECT program FROM users WHERE user_id = {ph};",
                    (str(user_id),),
                ).fetchone()
                from database.drl_db_manager import infer_event_semester, normalize_program

                u_prog = normalize_program(u_prog_row["program"] if u_prog_row is not None else None)
                sub_sem = infer_event_semester(ev, program=u_prog)
                cols = "user_id, event_id, role, status, credit, penalty_credit, semester"
                vals: Tuple[Any, ...] = (str(user_id), int(event_id), canon_role, "done", awarded_credit, 0, sub_sem)
                phs = ", ".join([ph] * 7)
                if other_awards is not None:
                    cols += ", other_awards"
                    vals = (*vals, other_awards)
                    phs += f", {ph}"
                conn.execute(f"INSERT INTO event_subscription ({cols}) VALUES ({phs});", vals)
            else:
                if other_awards is not None:
                    conn.execute(
                        f"UPDATE event_subscription SET status = 'done', credit = {ph}, penalty_credit = 0, other_awards = {ph} "
                        f"WHERE user_id = {ph} AND event_id = {ph} AND role = {ph};",
                        (awarded_credit, other_awards, str(user_id), int(event_id), canon_role),
                    )
                else:
                    conn.execute(
                        f"UPDATE event_subscription SET status = 'done', credit = {ph}, penalty_credit = 0 "
                        f"WHERE user_id = {ph} AND event_id = {ph} AND role = {ph};",
                        (awarded_credit, str(user_id), int(event_id), canon_role),
                    )

            pen_sync = self._sync_user_penalty_points_in_tx(conn, str(user_id))
            penalty_points = pen_sync["penalty_points"]
            delta_applied: int = 0
            updated_credits: Optional[List[int]] = None
            updated_total: Optional[int] = None
            if cat is not None and 1 <= cat <= 5:
                u_row = conn.execute(
                    f"SELECT credits, school_id FROM users WHERE user_id = {ph};",
                    (str(user_id),),
                ).fetchone()
                if u_row is not None:
                    raw_u = decode_json_list(u_row["credits"], default=[0, 0, 0, 0, 0])
                    u_ints = [int(raw_u[i]) if i < len(raw_u) else 0 for i in range(5)]
                    max_caps = self._resolve_db_max_caps(conn, u_row["school_id"])

                    idx = cat - 1
                    before_cat = u_ints[idx]
                    delta = awarded_credit - prev_credit
                    u_ints[idx] = max(0, min(max_caps[idx], u_ints[idx] + delta))
                    delta_applied = u_ints[idx] - before_cat
                    updated_credits = u_ints
                    updated_total = self._compute_total_score_from_credits(u_ints, max_caps, penalty_points=penalty_points)
                    conn.execute(
                        f"UPDATE users SET credits = {ph} WHERE user_id = {ph};",
                        (encode_json_list(u_ints), str(user_id)),
                    )
            else:
                u_row = conn.execute(
                    f"SELECT credits, school_id FROM users WHERE user_id = {ph};",
                    (str(user_id),),
                ).fetchone()
                if u_row is not None:
                    raw_u = decode_json_list(u_row["credits"], default=[0, 0, 0, 0, 0])
                    u_ints = [int(raw_u[i]) if i < len(raw_u) else 0 for i in range(5)]
                    max_caps = self._resolve_db_max_caps(conn, u_row["school_id"])
                    updated_credits = u_ints
                    updated_total = self._compute_total_score_from_credits(u_ints, max_caps, penalty_points=penalty_points)

        return {
            "user_id": str(user_id),
            "event_id": int(event_id),
            "parent_event_id": parent_ev_id,
            "role": canon_role,
            "category": cat,
            "rubric_item_id": est.rubric_item_id,
            "previous_credit": prev_credit,
            "family_credited_before": other_family_credited,
            "credit": awarded_credit,
            "real_credit": real_credit,
            "delta_applied": delta_applied,
            "updated_credits": updated_credits,
            "updated_user_credits": updated_credits,
            "updated_total_score": updated_total,
            "rule_version": self.rule_version,
            "source_reference": est.source_reference,
        }

    def _resolve_db_max_caps(self, conn: Any, school_id: Any) -> List[int]:
        max_caps = list(DEFAULT_MAX_CREDIT)
        if school_id is not None:
            ph = "%s" if self.db.is_postgres else "?"
            r_row = conn.execute(
                f"SELECT max_credit FROM rubric WHERE school_id = {ph};",
                (int(school_id),),
            ).fetchone()
            if r_row is not None and r_row["max_credit"]:
                raw_mc = r_row["max_credit"]
                decoded = decode_json_list(raw_mc, default=[]) if isinstance(raw_mc, str) else list(raw_mc)
                if len(decoded) == 5 and all(int(v) > 0 for v in decoded):
                    max_caps = [int(decoded[i]) for i in range(5)]
        return max_caps

    def finalize_completed_subscriptions(self, user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """CRD(U) workflow step 7: finalize `event_subscription` rows where `status = 'done' AND credit IS NULL`.

        Atomically sets `event_subscription.credit = credit_calc(event_id, role)` and updates
        `users.credits[category - 1] = min(rubric.max_credit[category - 1], users.credits[category - 1] + credit)`
        so each completed event is counted at most once while preserving manual baseline credits.
        """
        if user_id is not None:
            pending = self.db.fetch_all(
                "SELECT * FROM event_subscription WHERE status = 'done' AND credit IS NULL AND user_id = ?;",
                (str(user_id),),
                table="event_subscription",
            )
        else:
            pending = self.db.fetch_all(
                "SELECT * FROM event_subscription WHERE status = 'done' AND credit IS NULL;",
                table="event_subscription",
            )

        finalized: List[Dict[str, Any]] = []
        ph = "%s" if self.db.is_postgres else "?"
        for sub in pending:
            uid = str(sub["user_id"])
            eid = int(sub["event_id"])
            sub_role, role_state = normalize_role_strict(sub.get("role"))
            if role_state == "UNKNOWN":
                sub_role = "participant"

            ev = self._load_event(eid)
            if not ev:
                continue

            # Defense-in-depth (#12): do not award credit before event_end_datetime
            try:
                from datetime import datetime as _dt, timedelta as _td
                from database.drl_db_manager import UTC7_TIMEZONE as _UTC7

                def _parse_dt(raw: Any) -> Optional[_dt]:
                    if not raw or not isinstance(raw, str) or not raw.strip():
                        return None
                    s = raw.strip()
                    if s.endswith("Z"):
                        s = s[:-1] + "+00:00"
                    d = _dt.fromisoformat(s)
                    return d.replace(tzinfo=_UTC7) if d.tzinfo is None else d.astimezone(_UTC7)

                ev_end_dt = _parse_dt(ev.get("event_end_datetime"))
                if ev_end_dt is None:
                    ev_start_dt = _parse_dt(ev.get("event_start_datetime"))
                    if ev_start_dt is not None:
                        ev_end_dt = ev_start_dt + _td(hours=3)
                if ev_end_dt is not None and _dt.now(_UTC7) < ev_end_dt:
                    continue
            except Exception:
                pass

            est = self.estimate_event_credit(ev, role=sub_role, use_cached_min_credit=False)
            raw_credit = est.credit
            ev_maj_cat, _ = parse_event_category(ev.get("category"))
            cat = ev_maj_cat if ev_maj_cat is not None else est.category
            parent_ev_id = self._parse_numeric_id(ev.get("parent_event_id"))

            with self.db.transaction() as conn:
                other_family_credited = self._resolve_family_credited_points_in_tx(
                    conn,
                    uid,
                    eid,
                    parent_ev_id,
                    exclude_role=sub_role,
                )
                awarded_credit = max(0, raw_credit - other_family_credited)
                cur = conn.execute(
                    f"UPDATE event_subscription SET credit = {ph}, penalty_credit = 0 "
                    f"WHERE user_id = {ph} AND event_id = {ph} AND role = {ph} AND status = 'done' AND credit IS NULL;",
                    (awarded_credit, uid, eid, sub_role),
                )
                if cur.rowcount == 0:
                    continue

                pen_sync = self._sync_user_penalty_points_in_tx(conn, uid)
                penalty_points = pen_sync["penalty_points"]
                new_user_credits: Optional[List[int]] = None
                updated_total: Optional[int] = None
                u_row = conn.execute(
                    f"SELECT credits, school_id FROM users WHERE user_id = {ph};",
                    (uid,),
                ).fetchone()
                if u_row is not None:
                    raw_u_credits = decode_json_list(u_row["credits"], default=[0, 0, 0, 0, 0])
                    u_ints = [int(raw_u_credits[i]) if i < len(raw_u_credits) else 0 for i in range(5)]
                    max_caps = self._resolve_db_max_caps(conn, u_row["school_id"])

                    if awarded_credit > 0 and cat is not None and 1 <= cat <= 5:
                        idx = cat - 1
                        u_ints[idx] = min(max_caps[idx], max(0, u_ints[idx]) + awarded_credit)
                        conn.execute(
                            f"UPDATE users SET credits = {ph} WHERE user_id = {ph};",
                            (encode_json_list(u_ints), uid),
                        )
                    if awarded_credit > 0:
                        new_user_credits = u_ints
                    updated_total = self._compute_total_score_from_credits(u_ints, max_caps, penalty_points=penalty_points)

                finalized.append(
                    {
                        "user_id": uid,
                        "event_id": eid,
                        "role": sub_role,
                        "category": cat,
                        "rubric_item_id": est.rubric_item_id,
                        "credit": awarded_credit,
                        "updated_user_credits": new_user_credits,
                        "updated_total_score": updated_total,
                        "rule_version": self.rule_version,
                    }
                )

        return finalized


# =====================================================================
# CONVENIENCE MODULE-LEVEL API (per SYSTEM_ARCHITECTURE.md)
# =====================================================================


def estimate_event_credit(
    event_or_id: Union[int, str, Mapping[str, Any], EventNormalized],
    role: Optional[str] = "participant",
    *,
    user_credits: Optional[Sequence[Union[int, float]]] = None,
    max_credit: Optional[Sequence[Union[int, float]]] = None,
    use_cached_min_credit: bool = False,
    db: Optional[DRLDatabaseManager] = None,
) -> CreditEstimate:
    """Module-level wrapper returning a detailed `CreditEstimate`."""
    return CreditCalculator(db=db).estimate_event_credit(
        event_or_id,
        role=role,
        user_credits=user_credits,
        max_credit=max_credit,
        use_cached_min_credit=use_cached_min_credit,
    )


def credit_calc(
    event_or_id: Union[int, str, Mapping[str, Any], EventNormalized],
    role: Optional[str] = "participant",
    *,
    db: Optional[DRLDatabaseManager] = None,
) -> int:
    """Calculate integer DRL credit for `event_or_id` and `role` (`'participant'`, `'host'`, `'collaborator'`)."""
    return CreditCalculator(db=db).credit_calc(event_or_id, role=role)


def gain_calc(
    event_or_estimate: Optional[Union[int, str, Mapping[str, Any], CreditEstimate, SchemaCreditEstimate, EventNormalized]] = None,
    user_or_id: Optional[Union[str, Mapping[str, Any]]] = None,
    *,
    event_id: Optional[Union[int, str]] = None,
    user_id: Optional[str] = None,
    role: Optional[str] = "participant",
    user_credits: Optional[Sequence[Union[int, float]]] = None,
    max_credit: Optional[Sequence[Union[int, float]]] = None,
    target_credits: Optional[Sequence[Union[int, float]]] = None,
    db: Optional[DRLDatabaseManager] = None,
) -> float:
    """Calculate normalized `gain` in `[0.0, 1.0]` for event recommendation (from DB `min_credit`)."""
    return CreditCalculator(db=db).gain_calc(
        event_or_estimate,
        user_or_id=user_or_id,
        event_id=event_id,
        user_id=user_id,
        role=role,
        user_credits=user_credits,
        max_credit=max_credit,
        target_credits=target_credits,
    )


def gain_calc_with_details(
    event_or_estimate: Optional[Union[int, str, Mapping[str, Any], CreditEstimate, SchemaCreditEstimate, EventNormalized]] = None,
    user_or_id: Optional[Union[str, Mapping[str, Any]]] = None,
    *,
    event_id: Optional[Union[int, str]] = None,
    user_id: Optional[str] = None,
    role: Optional[str] = "participant",
    user_credits: Optional[Sequence[Union[int, float]]] = None,
    max_credit: Optional[Sequence[Union[int, float]]] = None,
    target_credits: Optional[Sequence[Union[int, float]]] = None,
    db: Optional[DRLDatabaseManager] = None,
) -> Tuple[float, Dict[str, Any]]:
    """Calculate `(gain, details_dict)` with full formula trace."""
    return CreditCalculator(db=db).gain_calc_with_details(
        event_or_estimate,
        user_or_id=user_or_id,
        event_id=event_id,
        user_id=user_id,
        role=role,
        user_credits=user_credits,
        max_credit=max_credit,
        target_credits=target_credits,
    )


def update_missing_min_credits(
    *,
    backfill_null_category: bool = False,
    classification_by_event_id: Optional[Dict[int, Dict[str, Any]]] = None,
    recompute_existing: bool = False,
    db: Optional[DRLDatabaseManager] = None,
    signal_bus: Optional[SignalBus] = None,
) -> int:
    """CRD(S): Populate `events.min_credit` where `min_credit IS NULL` using `credit_calc(event_id, 'participant')`."""
    return CreditCalculator(db=db).update_missing_min_credits(
        backfill_null_category=backfill_null_category,
        classification_by_event_id=classification_by_event_id,
        recompute_existing=recompute_existing,
        signal_bus=signal_bus,
    )


def connect_classifier_to_credit(
    *,
    db: Optional[DRLDatabaseManager] = None,
    bus: Optional[SignalBus] = None,
    also_listen_extraction: bool = True,
) -> Callable[[], None]:
    """Subscribe `[CRD]` to `SIGNAL_CLASSIFICATION_COMPLETED` (and post-CLF `SIGNAL_EXTRACTION_COMPLETED`).

    Once `[CLF]` finishes assigning `events.category` (`1..5`), `[CRD]` queries active events
    where `category IS NOT NULL AND category > 0 AND min_credit IS NULL` and populates `min_credit`.
    """
    active_bus = bus if bus is not None else default_signal_bus

    def _on_classification_completed(sig: ClassificationCompletedSignal) -> int:
        if db is not None and sig.db is not None and sig.db is not db:
            return 0
        target_db = sig.db or db
        return CreditCalculator(db=target_db).update_missing_min_credits(signal_bus=active_bus)

    def _on_extraction_completed(sig: ExtractionCompletedSignal) -> int:
        if db is not None and sig.db is not None and sig.db is not db:
            return 0
        target_db = sig.db or db
        return CreditCalculator(db=target_db).update_missing_min_credits(signal_bus=active_bus)

    unsub_cls = active_bus.subscribe(SIGNAL_CLASSIFICATION_COMPLETED, _on_classification_completed)
    unsub_ext = (
        active_bus.subscribe(SIGNAL_EXTRACTION_COMPLETED, _on_extraction_completed)
        if also_listen_extraction
        else None
    )

    def _unsubscribe_all() -> None:
        unsub_cls()
        if unsub_ext is not None:
            unsub_ext()

    return _unsubscribe_all


def finalize_completed_subscriptions(
    user_id: Optional[str] = None,
    *,
    db: Optional[DRLDatabaseManager] = None,
) -> List[Dict[str, Any]]:
    """CRD(U): Finalize `event_subscription.credit` where `status = 'done' AND credit IS NULL`."""
    return CreditCalculator(db=db).finalize_completed_subscriptions(user_id=user_id)


def complete_and_score_subscription(
    user_id: str,
    event_id: int,
    role: Optional[str] = "participant",
    *,
    other_awards: Optional[str] = None,
    db: Optional[DRLDatabaseManager] = None,
) -> Dict[str, Any]:
    """CRD(U) Step 3: Record completed `role`, calculate `real_credit`, and update `users.credits` + total."""
    return CreditCalculator(db=db).complete_and_score_subscription(
        user_id=user_id,
        event_id=event_id,
        role=role,
        other_awards=other_awards,
    )


def sync_user_penalty_points(
    user_id: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
) -> Dict[str, int]:
    """CRD(U): Recompute and persist `users.penalty_points` from missed mandatory events + manual penalty."""
    return CreditCalculator(db=db).sync_user_penalty_points(user_id=user_id)


def apply_subscription_penalty_for_status(
    user_id: str,
    event_id: int,
    new_status: str,
    *,
    db: Optional[DRLDatabaseManager] = None,
) -> Dict[str, int]:
    """CRD(U): Sync `event_subscription.penalty_credit` for `new_status` and recompute `users.penalty_points`."""
    return CreditCalculator(db=db).apply_subscription_penalty_for_status(
        user_id=user_id,
        event_id=event_id,
        new_status=new_status,
    )
