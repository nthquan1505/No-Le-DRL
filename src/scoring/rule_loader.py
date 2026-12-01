"""Loader and normalizer for `configs/drl_scoring_rules.yaml`."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from src.scoring.models import CanonicalLevel, CanonicalRole, SourceReference

DEFAULT_RULES_CONFIG_PATH = Path(__file__).resolve().parents[2] / "configs" / "drl_scoring_rules.yaml"


def normalize_token(value: Optional[str]) -> str:
    """Lowercase, strip Vietnamese diacritics (`đ -> d`), and collapse punctuation/spaces."""
    if value is None:
        return ""
    raw = str(value).strip().lower().replace("đ", "d")
    decomposed = unicodedata.normalize("NFD", raw)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    cleaned = re.sub(r"[^a-z0-9]+", " ", stripped)
    return re.sub(r"\s+", " ", cleaned).strip()


# Controlled alias maps for structured metadata normalization (never guess unknown values)
_AWARD_TIER_5_1_ALIASES: Dict[str, str] = {
    "international medal": "INTERNATIONAL_MEDAL",
    "international olympic medal": "INTERNATIONAL_MEDAL",
    "huy chuong quoc te": "INTERNATIONAL_MEDAL",
    "quoc te": "INTERNATIONAL_MEDAL",
    "national medal": "NATIONAL_MEDAL",
    "national olympic medal": "NATIONAL_MEDAL",
    "huy chuong quoc gia": "NATIONAL_MEDAL",
    "quoc gia": "NATIONAL_MEDAL",
    "vnu or provincial merit": "VNU_OR_PROVINCIAL_MERIT",
    "vnu director merit": "VNU_OR_PROVINCIAL_MERIT",
    "provincial merit": "VNU_OR_PROVINCIAL_MERIT",
    "bang khen giam doc dhqg": "VNU_OR_PROVINCIAL_MERIT",
    "bang khen ubnd tinh": "VNU_OR_PROVINCIAL_MERIT",
    "bang khen ubnd thanh pho": "VNU_OR_PROVINCIAL_MERIT",
    "mass org merit": "MASS_ORG_MERIT",
    "bang khen doan the": "MASS_ORG_MERIT",
    "bang khen cac to chuc doan the": "MASS_ORG_MERIT",
    "rector commendation": "RECTOR_COMMENDATION",
    "rector certificate": "RECTOR_COMMENDATION",
    "giay khen hieu truong": "RECTOR_COMMENDATION",
    "truong": "RECTOR_COMMENDATION",
    "mass org or local commendation": "MASS_ORG_OR_LOCAL_COMMENDATION",
    "local commendation": "MASS_ORG_OR_LOCAL_COMMENDATION",
    "giay khen doan the": "MASS_ORG_OR_LOCAL_COMMENDATION",
    "giay khen dia phuong": "MASS_ORG_OR_LOCAL_COMMENDATION",
    "commune commendation": "MASS_ORG_OR_LOCAL_COMMENDATION",
}

_AWARD_TIER_5_2_ALIASES: Dict[str, str] = {
    "highest special first": "HIGHEST_SPECIAL_FIRST",
    "first": "HIGHEST_SPECIAL_FIRST",
    "first prize": "HIGHEST_SPECIAL_FIRST",
    "special": "HIGHEST_SPECIAL_FIRST",
    "special prize": "HIGHEST_SPECIAL_FIRST",
    "championship": "HIGHEST_SPECIAL_FIRST",
    "champion": "HIGHEST_SPECIAL_FIRST",
    "giai nhat": "HIGHEST_SPECIAL_FIRST",
    "giai dac biet": "HIGHEST_SPECIAL_FIRST",
    "giai vo dich": "HIGHEST_SPECIAL_FIRST",
    "quan quan": "HIGHEST_SPECIAL_FIRST",
    "second third encouragement other": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "second": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "second prize": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "third": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "third prize": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "encouragement": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "encouragement prize": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "other": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "other prize": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "giai nhi": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "giai ba": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "giai khuyen khich": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
    "giai phu": "SECOND_THIRD_ENCOURAGEMENT_OTHER",
}

_SELECTION_MODE_ALIASES: Dict[str, str] = {
    "official selected": "OFFICIAL_SELECTED",
    "official": "OFFICIAL_SELECTED",
    "selected by university": "OFFICIAL_SELECTED",
    "university selected": "OFFICIAL_SELECTED",
    "vnu selected": "OFFICIAL_SELECTED",
    "duoc tuyen chon": "OFFICIAL_SELECTED",
    "dai bieu chinh thuc": "OFFICIAL_SELECTED",
    "self applied": "SELF_APPLIED",
    "self application": "SELF_APPLIED",
    "personal application": "SELF_APPLIED",
    "tu ung tuyen": "SELF_APPLIED",
    "ca nhan tu ung tuyen": "SELF_APPLIED",
}

_PUBLICATION_LEVEL_ALIASES: Dict[str, str] = {
    "international": "INTERNATIONAL",
    "international journal": "INTERNATIONAL",
    "international conference": "INTERNATIONAL",
    "quoc te": "INTERNATIONAL",
    "domestic or national": "DOMESTIC_OR_NATIONAL",
    "domestic": "DOMESTIC_OR_NATIONAL",
    "domestic journal": "DOMESTIC_OR_NATIONAL",
    "national": "DOMESTIC_OR_NATIONAL",
    "national conference": "DOMESTIC_OR_NATIONAL",
    "trong nuoc": "DOMESTIC_OR_NATIONAL",
    "quoc gia": "DOMESTIC_OR_NATIONAL",
}

_DURATION_BUCKET_ALIASES: Dict[str, str] = {
    "below 24h": "BELOW_24H",
    "lt 24h": "BELOW_24H",
    "short": "BELOW_24H",
    "ngan han": "BELOW_24H",
    "duoi 24 gio": "BELOW_24H",
    "24h to below 1w": "24H_TO_BELOW_1W",
    "24h to lt 1w": "24H_TO_BELOW_1W",
    "medium": "24H_TO_BELOW_1W",
    "trung han": "24H_TO_BELOW_1W",
    "one week or more": "ONE_WEEK_OR_MORE",
    "ge 1w": "ONE_WEEK_OR_MORE",
    "long": "ONE_WEEK_OR_MORE",
    "dai han": "ONE_WEEK_OR_MORE",
}

_DEDUCTION_OUTCOME_ALIASES: Dict[str, str] = {
    "non compliant": "NON_COMPLIANT",
    "failed or inaccurate": "FAILED_OR_INACCURATE",
    "inaccurate": "FAILED_OR_INACCURATE",
    "missed": "NON_COMPLIANT",
    "compliant": "COMPLIANT",
    "completed": "COMPLIANT",
    "missed required sessions": "MISSED_REQUIRED_SESSIONS",
    "not attended": "MISSED_REQUIRED_SESSIONS",
    "absent": "MISSED_REQUIRED_SESSIONS",
    "attended failed or missing reflection": "ATTENDED_FAILED_OR_MISSING_REFLECTION",
    "failed reflection": "ATTENDED_FAILED_OR_MISSING_REFLECTION",
    "missing reflection": "ATTENDED_FAILED_OR_MISSING_REFLECTION",
    "completed all": "COMPLETED_ALL",
    "passed": "COMPLETED_ALL",
}


class ScoringRuleCatalog:
    """Validated, read-only rule catalog loaded from `configs/drl_scoring_rules.yaml`."""

    def __init__(self, raw_config: Dict[str, Any], config_path: Optional[Path] = None) -> None:
        self.raw = raw_config
        self.config_path = config_path
        self.rule_version: str = str(raw_config.get("rule_version") or "drl2025-mvp-v1")
        self.source_document: Dict[str, Any] = dict(raw_config.get("source_document") or {})
        self.defaults: Dict[str, Any] = dict(raw_config.get("defaults") or {})
        self.groups: Dict[str, Dict[str, Any]] = dict(raw_config.get("groups") or {})
        self.aggregation: Dict[str, Any] = dict(raw_config.get("aggregation") or {})
        self.criteria: Dict[str, Dict[str, Any]] = {
            str(k): dict(v) for k, v in (raw_config.get("criteria") or {}).items()
        }

        self.classification_status_policy: Dict[str, str] = {
            str(k).strip().upper(): str(v).strip().upper()
            for k, v in (raw_config.get("classification_status_policy") or {}).items()
        }

        # Build category_code -> criterion_id index (case-insensitive)
        self._category_index: Dict[str, str] = {}
        for cid, spec in self.criteria.items():
            self._category_index[cid.lower()] = cid
            for code in spec.get("category_codes") or []:
                norm_code = str(code).strip().lower()
                if norm_code:
                    self._category_index[norm_code] = cid

        # Build controlled role alias index
        self._role_index: Dict[str, CanonicalRole] = {}
        for canon_name, aliases in (raw_config.get("role_normalization") or {}).items():
            canon = CanonicalRole(str(canon_name).strip().upper())
            self._role_index[normalize_token(canon.value)] = canon
            for alias in aliases or []:
                tok = normalize_token(alias)
                if tok:
                    self._role_index[tok] = canon

        # Build controlled activity level alias index
        self._level_index: Dict[str, CanonicalLevel] = {}
        for canon_name, aliases in (raw_config.get("level_normalization") or {}).items():
            canon = CanonicalLevel(str(canon_name).strip().upper())
            self._level_index[normalize_token(canon.value)] = canon
            for alias in aliases or []:
                tok = normalize_token(alias)
                if tok:
                    self._level_index[tok] = canon

    @property
    def completion_default(self) -> str:
        return str(self.defaults.get("completion_default") or "COMPLETED")

    @property
    def non_double_counting_policy(self) -> str:
        return str(self.defaults.get("non_double_counting_policy") or "ROLE_OVERRIDES_BASE_ACTIVITY")

    @property
    def allow_event_timestamp_duration_fallback(self) -> bool:
        return bool(self.defaults.get("allow_event_timestamp_duration_fallback", True))

    def get_criterion(self, criterion_id: str) -> Optional[Dict[str, Any]]:
        return self.criteria.get(str(criterion_id).strip())

    def resolve_category_to_criterion(self, category: Optional[str]) -> Optional[str]:
        """Resolve any stored Classification category code (`ref` or `criterion_key`) to `criterion_id`."""
        if category is None:
            return None
        key = str(category).strip().lower()
        if not key:
            return None
        return self._category_index.get(key)

    def normalize_role(self, role: Optional[str]) -> Tuple[Optional[CanonicalRole], str]:
        """Normalize raw role using controlled alias table.

        Returns `(canonical_role, state)` where `state` is one of:
          - `'OK'`      : matched a canonical role
          - `'MISSING'` : `role` is None or blank
          - `'UNKNOWN'` : non-empty unrecognized role (must NOT be guessed!)
        """
        if role is None or not str(role).strip():
            return None, "MISSING"
        tok = normalize_token(str(role))
        if not tok:
            return None, "MISSING"
        matched = self._role_index.get(tok)
        if matched is None:
            return None, "UNKNOWN"
        return matched, "OK"

    def normalize_level(self, level: Optional[str]) -> Tuple[Optional[CanonicalLevel], str]:
        """Normalize an objective activity level value."""
        if level is None or not str(level).strip():
            return None, "MISSING"
        tok = normalize_token(str(level))
        if not tok:
            return None, "MISSING"
        matched = self._level_index.get(tok)
        if matched is None:
            return None, "UNKNOWN"
        return matched, "OK"

    @staticmethod
    def level_bucket_for_3_1_or_role(level: CanonicalLevel) -> str:
        """Map canonical level into regulation buckets used by 3.1, 3.14, 4.4."""
        if level in (CanonicalLevel.UNIVERSITY, CanonicalLevel.CITY_OR_ABOVE):
            return "UNIVERSITY_OR_ABOVE"
        if level == CanonicalLevel.FACULTY:
            return "FACULTY"
        return "CLASS"

    @staticmethod
    def level_satisfies(actual: CanonicalLevel, required: str) -> bool:
        """Check whether `actual` meets a threshold such as `UNIVERSITY_OR_ABOVE` or `CITY_OR_ABOVE`."""
        req = str(required).strip().upper()
        if req == "UNIVERSITY_OR_ABOVE":
            return actual in (CanonicalLevel.UNIVERSITY, CanonicalLevel.CITY_OR_ABOVE)
        if req == "CITY_OR_ABOVE":
            return actual == CanonicalLevel.CITY_OR_ABOVE
        if req == "FACULTY_OR_ABOVE":
            return actual in (
                CanonicalLevel.FACULTY,
                CanonicalLevel.UNIVERSITY,
                CanonicalLevel.CITY_OR_ABOVE,
            )
        return actual.value == req

    @staticmethod
    def normalize_award_tier(criterion_id: str, raw_tier: Optional[str]) -> Optional[str]:
        if raw_tier is None or not str(raw_tier).strip():
            return None
        tok = normalize_token(str(raw_tier))
        if criterion_id == "5.1":
            return _AWARD_TIER_5_1_ALIASES.get(tok)
        if criterion_id == "5.2":
            return _AWARD_TIER_5_2_ALIASES.get(tok)
        return None

    @staticmethod
    def normalize_selection_mode(raw_mode: Optional[str]) -> Optional[str]:
        if raw_mode is None or not str(raw_mode).strip():
            return None
        return _SELECTION_MODE_ALIASES.get(normalize_token(str(raw_mode)))

    @staticmethod
    def normalize_publication_level(raw_level: Optional[str]) -> Optional[str]:
        if raw_level is None or not str(raw_level).strip():
            return None
        return _PUBLICATION_LEVEL_ALIASES.get(normalize_token(str(raw_level)))

    @staticmethod
    def normalize_duration_bucket(raw_bucket: Optional[str]) -> Optional[str]:
        if raw_bucket is None or not str(raw_bucket).strip():
            return None
        return _DURATION_BUCKET_ALIASES.get(normalize_token(str(raw_bucket)))

    @staticmethod
    def normalize_deduction_outcome(raw_outcome: Optional[str]) -> Optional[str]:
        if raw_outcome is None or not str(raw_outcome).strip():
            return None
        return _DEDUCTION_OUTCOME_ALIASES.get(normalize_token(str(raw_outcome)))

    def get_source_reference(self, criterion_id: str) -> Optional[SourceReference]:
        spec = self.criteria.get(criterion_id)
        if not spec:
            return None
        src = spec.get("source") or {}
        if not src:
            return None
        return SourceReference(
            document=str(src.get("document") or self.source_document.get("document") or "res/drl2025.pdf"),
            section=str(src.get("section") or f"Appendix - Criterion {criterion_id}"),
            page=int(src.get("printed_page") or src.get("page") or 0),
            pdf_page=int(src["pdf_page"]) if src.get("pdf_page") is not None else None,
        )

    def group_caps(self) -> Dict[str, Optional[float]]:
        return {
            gid: (float(spec["max_points"]) if spec.get("max_points") is not None else None)
            for gid, spec in self.groups.items()
        }

    def list_criteria_by_scope(self) -> Dict[str, List[str]]:
        grouped: Dict[str, List[str]] = {}
        for cid, spec in self.criteria.items():
            scope = str(spec.get("scope") or "UNKNOWN")
            grouped.setdefault(scope, []).append(cid)
        return grouped


def load_scoring_rules(config_path: Optional[Path] = None) -> ScoringRuleCatalog:
    """Load and validate the DRL scoring rules YAML file."""
    path = Path(config_path) if config_path is not None else DEFAULT_RULES_CONFIG_PATH
    if not path.is_file():
        raise FileNotFoundError(f"DRL scoring rules config not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("criteria"), dict):
        raise ValueError(f"Invalid DRL scoring rules schema in {path}")
    return ScoringRuleCatalog(data, config_path=path)
