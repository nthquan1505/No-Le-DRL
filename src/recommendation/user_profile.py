"""P4 User Profile, Cold-Start Onboarding & Behavior-Driven Adaptation.

Uses the unified `intfloat/multilingual-e5-small` (`384d` L2-normalized) embedder
for cold-start interest modeling, Rocchio-style vector adaptation (`u_declared` +
`u_learned`), and behavior-driven updates to the 4 scoring weights `w1..w4` (D-5).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from configs.model_config import EMBEDDING_DIMENSION
from src.contract_validator import validate_scoring_weights
from src.embedder import BaseEmbedder, create_embedder
from src.recommendation.config import load_recommendation_config
from src.schemas import ScoringWeights, UserProfile
from src.vector_ops import l2_norm, l2_normalize

VALID_BEHAVIOR_ACTIONS: Tuple[str, ...] = ("click", "save", "joined", "dismiss")
WEIGHT_KEYS: Tuple[str, ...] = ("w1_gain", "w2_interest", "w3_fit", "w4_urgency")


def _build_chip_lookup(
    chips_cfg: Dict[str, Any],
    aliases_cfg: Dict[str, Any],
) -> Dict[str, str]:
    """Build case-insensitive map of canonical IDs, labels, and aliases -> canonical ID."""
    lookup: Dict[str, str] = {}
    for cid, meta in (chips_cfg or {}).items():
        canon = str(cid).strip()
        if not canon:
            continue
        lookup[canon] = canon
        lookup[canon.lower()] = canon
        if isinstance(meta, dict) and meta.get("label"):
            lbl = str(meta["label"]).strip()
            if lbl:
                lookup[lbl] = canon
                lookup[lbl.lower()] = canon
    for alias, target in (aliases_cfg or {}).items():
        a_str = str(alias).strip()
        t_str = str(target).strip()
        if a_str and t_str in chips_cfg:
            lookup[a_str] = t_str
            lookup[a_str.lower()] = t_str
    return lookup


def resolve_interest_chip_id(
    raw: str,
    config: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Resolve canonical ID, legacy alias, or Vietnamese label to a configured `interest_chips` key."""
    clean = str(raw or "").strip()
    if not clean:
        return None
    cfg = config if config is not None else load_recommendation_config()
    lookup = _build_chip_lookup(
        cfg.get("interest_chips") or {},
        cfg.get("interest_chip_aliases") or {},
    )
    return lookup.get(clean) or lookup.get(clean.lower())


def resolve_format_chip_id(
    raw: str,
    config: Optional[Dict[str, Any]] = None,
) -> Optional[str]:
    """Resolve canonical format chip ID, alias, or label to a configured `format_chips` key."""
    clean = str(raw or "").strip()
    if not clean:
        return None
    cfg = config if config is not None else load_recommendation_config()
    lookup = _build_chip_lookup(
        cfg.get("format_chips") or {},
        cfg.get("format_chip_aliases") or {},
    )
    return lookup.get(clean) or lookup.get(clean.lower())


@dataclass(frozen=True)
class OnboardingInput:
    """Cold-start onboarding selections provided by a student."""

    user_id: str
    interest_chips: Sequence[str] = ()
    format_chips: Sequence[str] = ()
    free_text: Optional[str] = None
    weight_preset: str = "balanced"
    custom_weights: Optional[ScoringWeights] = None
    target_total: float = 80.0
    target_by_group: Dict[str, float] = field(default_factory=dict)
    cohort: Optional[str] = None
    faculty: Optional[str] = None
    class_id: Optional[str] = None
    home_campus: Optional[str] = None
    max_budget_vnd: Optional[int] = None
    max_travel_min: Optional[int] = None


@dataclass(frozen=True)
class BehaviorSignal:
    """One user interaction event driving P4 vector & weight adaptation."""

    event_id: str
    action: str  # "click" | "save" | "joined" | "dismiss"
    event_vector: Optional[List[float]] = None
    score_components: Optional[Dict[str, float]] = None
    dismiss_reason: Optional[str] = None
    event_title: Optional[str] = None


@dataclass
class AttributionEntry:
    """Accumulated 4-dim weight attribution for one behavior source bucket."""

    acc: List[float] = field(default_factory=lambda: [0.0, 0.0, 0.0, 0.0])  # [gain, interest, fit, urgency]
    count: int = 0
    last_example_event_id: Optional[str] = None
    last_example_title: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "acc": [float(x) for x in self.acc],
            "count": int(self.count),
            "last_example_event_id": self.last_example_event_id,
            "last_example_title": self.last_example_title,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AttributionEntry":
        raw_acc = data.get("acc")
        if raw_acc is None or len(raw_acc) != 4:
            acc = [0.0, 0.0, 0.0, 0.0]
        else:
            acc = [float(x) for x in raw_acc]
        return cls(
            acc=acc,
            count=int(data.get("count", 0)),
            last_example_event_id=data.get("last_example_event_id"),
            last_example_title=data.get("last_example_title"),
        )


@dataclass
class UserProfileState:
    """Complete mutable/serializable state for a student's P4 profile."""

    profile: UserProfile
    home_campus: Optional[str] = None
    u_declared: Optional[List[float]] = None
    u_learned: Optional[List[float]] = None
    u_learned_accum: Optional[List[float]] = None
    weight_preset: str = "balanced"
    declared_weights: ScoringWeights = field(default_factory=ScoringWeights)
    behavior_count: int = 0
    weight_update_count: int = 0
    weight_attribution: Dict[str, AttributionEntry] = field(default_factory=dict)
    free_text: Optional[str] = None
    u_free_text: Optional[List[float]] = None
    format_chips: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        p = self.profile
        return {
            "profile": {
                "user_id": p.user_id,
                "cohort": p.cohort,
                "faculty": p.faculty,
                "class_id": p.class_id,
                "interest_tags": list(p.interest_tags),
                "user_vec": list(p.user_vec) if p.user_vec is not None else None,
                "target_total": float(p.target_total),
                "target_by_group": dict(p.target_by_group),
                "max_budget_vnd": p.max_budget_vnd,
                "max_travel_min": p.max_travel_min,
                "hidden_event_ids": list(p.hidden_event_ids),
                "participated_event_ids": list(p.participated_event_ids),
                "saved_event_ids": list(p.saved_event_ids),
                "weights": p.weights.to_dict(),
            },
            "home_campus": self.home_campus,
            "u_declared": list(self.u_declared) if self.u_declared is not None else None,
            "u_learned": list(self.u_learned) if self.u_learned is not None else None,
            "u_learned_accum": list(self.u_learned_accum) if self.u_learned_accum is not None else None,
            "weight_preset": self.weight_preset,
            "declared_weights": self.declared_weights.to_dict(),
            "behavior_count": int(self.behavior_count),
            "weight_update_count": int(self.weight_update_count),
            "weight_attribution": {
                str(bucket): entry.to_dict()
                for bucket, entry in self.weight_attribution.items()
            },
            "free_text": self.free_text,
            "u_free_text": list(self.u_free_text) if self.u_free_text is not None else None,
            "format_chips": list(self.format_chips),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "UserProfileState":
        p_raw = data["profile"]
        w_raw = p_raw.get("weights") or {}
        dw_raw = data.get("declared_weights") or w_raw
        profile = UserProfile(
            user_id=str(p_raw["user_id"]),
            cohort=p_raw.get("cohort"),
            faculty=p_raw.get("faculty"),
            class_id=p_raw.get("class_id"),
            interest_tags=list(p_raw.get("interest_tags") or []),
            user_vec=list(p_raw["user_vec"]) if p_raw.get("user_vec") is not None else None,
            target_total=float(p_raw.get("target_total", 80.0)),
            target_by_group=dict(p_raw.get("target_by_group") or {}),
            max_budget_vnd=p_raw.get("max_budget_vnd"),
            max_travel_min=p_raw.get("max_travel_min"),
            hidden_event_ids=list(p_raw.get("hidden_event_ids") or []),
            participated_event_ids=list(p_raw.get("participated_event_ids") or []),
            saved_event_ids=list(p_raw.get("saved_event_ids") or []),
            weights=ScoringWeights(
                w1_gain=float(w_raw.get("w1_gain", 0.40)),
                w2_interest=float(w_raw.get("w2_interest", 0.25)),
                w3_fit=float(w_raw.get("w3_fit", 0.20)),
                w4_urgency=float(w_raw.get("w4_urgency", 0.15)),
            ),
        )
        declared_weights = ScoringWeights(
            w1_gain=float(dw_raw.get("w1_gain", 0.40)),
            w2_interest=float(dw_raw.get("w2_interest", 0.25)),
            w3_fit=float(dw_raw.get("w3_fit", 0.20)),
            w4_urgency=float(dw_raw.get("w4_urgency", 0.15)),
        )
        raw_attr = data.get("weight_attribution") or {}
        weight_attribution = {
            str(bucket): AttributionEntry.from_dict(entry_data)
            for bucket, entry_data in raw_attr.items()
            if isinstance(entry_data, dict)
        }
        raw_free_text = data.get("free_text")
        free_text = str(raw_free_text) if raw_free_text is not None else None
        raw_u_free_text = data.get("u_free_text")
        u_free_text = (
            [float(x) for x in raw_u_free_text] if raw_u_free_text is not None else None
        )
        return cls(
            profile=profile,
            home_campus=data.get("home_campus"),
            u_declared=list(data["u_declared"]) if data.get("u_declared") is not None else None,
            u_learned=list(data["u_learned"]) if data.get("u_learned") is not None else None,
            u_learned_accum=(
                list(data["u_learned_accum"]) if data.get("u_learned_accum") is not None else None
            ),
            weight_preset=str(data.get("weight_preset") or "balanced"),
            declared_weights=declared_weights,
            behavior_count=int(data.get("behavior_count", 0)),
            weight_update_count=int(data.get("weight_update_count", 0)),
            weight_attribution=weight_attribution,
            free_text=free_text,
            u_free_text=u_free_text,
            format_chips=[str(x) for x in (data.get("format_chips") or []) if str(x).strip()],
        )


def _weights_to_list(w: ScoringWeights) -> List[float]:
    return [float(w.w1_gain), float(w.w2_interest), float(w.w3_fit), float(w.w4_urgency)]


def _list_to_weights(vals: Sequence[float]) -> ScoringWeights:
    return ScoringWeights(
        w1_gain=float(vals[0]),
        w2_interest=float(vals[1]),
        w3_fit=float(vals[2]),
        w4_urgency=float(vals[3]),
    )


def _project_bounded_simplex(values: Sequence[float], lo: float, hi: float) -> List[float]:
    """Project a 4-vector onto {w : sum(w) == 1.0, lo <= w_i <= hi}."""
    n = len(values)
    if n == 0:
        return []
    if n * lo > 1.0 + 1e-9 or n * hi < 1.0 - 1e-9:
        raise ValueError(f"Infeasible bounded simplex: n={n}, lo={lo}, hi={hi}")

    vals = [float(v) for v in values]
    tau_lo = min(vals) - hi - 1.0
    tau_hi = max(vals) - lo + 1.0

    for _ in range(80):
        tau = 0.5 * (tau_lo + tau_hi)
        s = sum(min(hi, max(lo, v - tau)) for v in vals)
        if s > 1.0:
            tau_lo = tau
        else:
            tau_hi = tau

    tau = 0.5 * (tau_lo + tau_hi)
    projected = [min(hi, max(lo, v - tau)) for v in vals]

    # Exact floating-point sum adjustment onto interior coordinate
    residual = 1.0 - sum(projected)
    if abs(residual) > 0.0:
        best_idx = max(
            range(n),
            key=lambda i: min(projected[i] - lo, hi - projected[i]),
        )
        projected[best_idx] = min(hi, max(lo, projected[best_idx] + residual))

    return [round(x, 8) for x in projected]


def _normalize_weights_strict(w: ScoringWeights) -> ScoringWeights:
    vals = _weights_to_list(w)
    if any(v < 0.0 or not math.isfinite(v) for v in vals):
        raise ValueError(f"All scoring weights must be finite and >= 0, got {vals}")
    total = sum(vals)
    if total <= 0.0:
        raise ValueError("Sum of scoring weights must be > 0")
    normalized = _list_to_weights([v / total for v in vals])
    rep = validate_scoring_weights(normalized)
    if not rep.is_valid:
        raise ValueError(f"Invalid scoring weights: {[i.message for i in rep.errors]}")
    return normalized


class UserProfileManager:
    """Manages P4 Cold-Start onboarding, vector blending, and weight adaptation."""

    def __init__(
        self,
        embedder: Optional[BaseEmbedder] = None,
        config: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._cfg = config if config is not None else load_recommendation_config()
        self._embedder = embedder
        self._chips: Dict[str, Dict[str, str]] = {
            str(k): {"id": str(k), "label": str(v["label"]), "text": str(v["text"])}
            for k, v in (self._cfg.get("interest_chips") or {}).items()
        }
        self._chip_lookup: Dict[str, str] = _build_chip_lookup(
            self._chips,
            self._cfg.get("interest_chip_aliases") or {},
        )
        self._format_chips: Dict[str, Dict[str, str]] = {
            str(k): {"id": str(k), "label": str(v["label"]), "text": str(v["text"])}
            for k, v in (self._cfg.get("format_chips") or {}).items()
        }
        self._format_lookup: Dict[str, str] = _build_chip_lookup(
            self._format_chips,
            self._cfg.get("format_chip_aliases") or {},
        )
        self._presets: Dict[str, Dict[str, Any]] = dict(self._cfg.get("weight_presets") or {})
        self._profile_cfg: Dict[str, Any] = dict(self._cfg.get("profile") or {})
        self._chip_vec_cache: Dict[str, List[float]] = {}
        self._format_vec_cache: Dict[str, List[float]] = {}

    def _get_embedder(self) -> BaseEmbedder:
        if self._embedder is None:
            self._embedder, _ = create_embedder()
        return self._embedder

    def available_interest_chips(self) -> List[Dict[str, str]]:
        return [dict(c) for c in self._chips.values()]

    def available_weight_presets(self) -> Dict[str, Dict[str, Any]]:
        return {k: dict(v) for k, v in self._presets.items()}

    def _resolve_initial_weights(
        self,
        weight_preset: str,
        custom_weights: Optional[ScoringWeights],
    ) -> Tuple[str, ScoringWeights]:
        if custom_weights is not None:
            return "custom", _normalize_weights_strict(custom_weights)

        if weight_preset not in self._presets:
            raise ValueError(
                f"Unknown weight_preset '{weight_preset}'. Available: {sorted(self._presets.keys())}"
            )
        raw = self._presets[weight_preset]["weights"]
        weights = _normalize_weights_strict(
            ScoringWeights(
                w1_gain=float(raw["w1_gain"]),
                w2_interest=float(raw["w2_interest"]),
                w3_fit=float(raw["w3_fit"]),
                w4_urgency=float(raw["w4_urgency"]),
            )
        )
        return weight_preset, weights

    def _resolve_chip_id(self, raw_id: str) -> str:
        clean = str(raw_id).strip()
        canon = self._chip_lookup.get(clean) or self._chip_lookup.get(clean.lower())
        if canon is None:
            raise ValueError(
                f"Unknown interest chip '{raw_id}'. Available: {sorted(self._chips.keys())}"
            )
        return canon

    def _resolve_format_chip_id(self, raw_id: str) -> Optional[str]:
        clean = str(raw_id).strip()
        if not clean:
            return None
        return self._format_lookup.get(clean) or self._format_lookup.get(clean.lower())

    @staticmethod
    def _mean_l2_vectors(vectors: Sequence[Sequence[float]]) -> Optional[List[float]]:
        if not vectors:
            return None
        dim = len(vectors[0])
        summed = [0.0] * dim
        for vec in vectors:
            for i in range(dim):
                summed[i] += float(vec[i])
        return l2_normalize(summed) if l2_norm(summed) > 1e-12 else None

    def _encode_cold_start_vectors(
        self,
        chip_ids: Sequence[str],
        free_text: Optional[str],
        format_chips: Sequence[str] = (),
    ) -> Tuple[Optional[List[float]], Optional[List[float]]]:
        unique_raw_chips = list(dict.fromkeys(str(c).strip() for c in chip_ids if str(c).strip()))
        resolved_pairs: List[Tuple[str, str]] = [
            (raw_id, self._resolve_chip_id(raw_id)) for raw_id in unique_raw_chips
        ]

        unique_raw_fmts = list(dict.fromkeys(str(f).strip() for f in format_chips if str(f).strip()))
        resolved_fmts: List[str] = []
        extra_fmt_texts: List[str] = []
        for raw_f in unique_raw_fmts:
            fid = self._resolve_format_chip_id(raw_f)
            if fid is not None and fid not in resolved_fmts:
                resolved_fmts.append(fid)
            elif fid is None:
                extra_fmt_texts.append(raw_f)

        clean_free = (free_text or "").strip()
        if extra_fmt_texts:
            fmt_note = f"Hình thức: {', '.join(extra_fmt_texts)}"
            clean_free = f"{clean_free}. {fmt_note}" if clean_free else fmt_note

        if not resolved_pairs and not clean_free and not resolved_fmts:
            return None, None

        embedder = self._get_embedder()

        # 1. Topic chip vectors (cached under canonical ID & alias for seamless trace lookup)
        missing_canon = list(
            dict.fromkeys(canon for _, canon in resolved_pairs if canon not in self._chip_vec_cache)
        )
        if missing_canon:
            texts = [self._chips[cid]["text"] for cid in missing_canon]
            encoded = embedder.encode_queries(texts)
            for cid, vec in zip(missing_canon, encoded):
                self._chip_vec_cache[cid] = l2_normalize(vec)
        topic_vecs: List[List[float]] = []
        for raw_id, canon in resolved_pairs:
            vec = self._chip_vec_cache[canon]
            if raw_id != canon and raw_id not in self._chip_vec_cache:
                self._chip_vec_cache[raw_id] = list(vec)
            topic_vecs.append(vec)
        v_topics = self._mean_l2_vectors(topic_vecs)

        # 2. Format chip vectors
        missing_fmts = [fid for fid in resolved_fmts if fid not in self._format_vec_cache]
        if missing_fmts:
            fmt_texts = [self._format_chips[fid]["text"] for fid in missing_fmts]
            encoded_fmts = embedder.encode_queries(fmt_texts)
            for fid, vec in zip(missing_fmts, encoded_fmts):
                self._format_vec_cache[fid] = l2_normalize(vec)
        v_formats = self._mean_l2_vectors([self._format_vec_cache[fid] for fid in resolved_fmts])

        # 3. Free text vector
        u_free_text: Optional[List[float]] = None
        if clean_free:
            u_free_text = l2_normalize(embedder.encode_query(clean_free))

        # Weighted fusion normalized over active signal groups (Step B)
        comp_weights = self._profile_cfg.get("declared_component_weights") or {}
        w_topic = float(comp_weights.get("topics", 0.65))
        w_free = float(comp_weights.get("free_text", 0.20))
        w_fmt = float(comp_weights.get("formats", 0.15))

        weighted_parts: List[Tuple[float, Sequence[float]]] = []
        if v_topics is not None and w_topic > 0:
            weighted_parts.append((w_topic, v_topics))
        if u_free_text is not None and w_free > 0:
            weighted_parts.append((w_free, u_free_text))
        if v_formats is not None and w_fmt > 0:
            weighted_parts.append((w_fmt, v_formats))

        if not weighted_parts:
            return None, None

        dim = len(weighted_parts[0][1])
        summed = [0.0] * dim
        for w, vec in weighted_parts:
            for i in range(dim):
                summed[i] += w * float(vec[i])
        u_declared = l2_normalize(summed) if l2_norm(summed) > 1e-12 else None
        return u_declared, (list(u_free_text) if u_free_text is not None else None)

    def _encode_cold_start_vector(
        self,
        chip_ids: Sequence[str],
        free_text: Optional[str],
        format_chips: Sequence[str] = (),
    ) -> Optional[List[float]]:
        u_declared, _ = self._encode_cold_start_vectors(chip_ids, free_text, format_chips=format_chips)
        return u_declared

    def compute_effective_blend_weight(self, u_learned_accum: Optional[Sequence[float]]) -> float:
        """Compute `beta(N)` decaying smoothly from `beta0` toward `beta_min` as behavior accumulates."""
        static_beta = max(0.0, min(1.0, float(self._profile_cfg.get("declared_blend_weight", 0.70))))
        if not bool(self._profile_cfg.get("dynamic_blend_enabled", True)):
            return static_beta
        if u_learned_accum is None:
            return static_beta
        mag = l2_norm(u_learned_accum)
        if mag <= 1e-12:
            return static_beta
        beta0 = float(self._profile_cfg.get("dynamic_blend_beta0", 0.80))
        beta_min = float(self._profile_cfg.get("dynamic_blend_beta_min", 0.20))
        tau = max(1e-6, float(self._profile_cfg.get("dynamic_blend_tau", 6.0)))
        return max(beta_min, min(1.0, beta0 / (1.0 + mag / tau)))

    def _blend_user_vector(
        self,
        u_declared: Optional[List[float]],
        u_learned: Optional[List[float]],
        *,
        u_learned_accum: Optional[Sequence[float]] = None,
    ) -> Optional[List[float]]:
        if u_declared is None and u_learned is None:
            return None
        if u_learned is None:
            return list(u_declared)  # type: ignore[arg-type]
        if u_declared is None:
            return list(u_learned)

        beta = self.compute_effective_blend_weight(u_learned_accum)
        dim = len(u_declared)
        blended = [beta * u_declared[i] + (1.0 - beta) * u_learned[i] for i in range(dim)]
        if l2_norm(blended) <= 1e-12:
            return list(u_declared)
        return l2_normalize(blended)

    @staticmethod
    def _extract_component_vector(score_components: Dict[str, float]) -> List[float]:
        gain = float(score_components.get("gain", score_components.get("w1_gain", 0.0)))
        interest = float(score_components.get("interest", score_components.get("w2_interest", 0.0)))
        fit = float(score_components.get("fit", score_components.get("w3_fit", 0.0)))
        urgency = float(score_components.get("urgency", score_components.get("w4_urgency", 0.0)))
        return [gain, interest, fit, urgency]

    def _adapt_weights(
        self,
        *,
        current_weights: ScoringWeights,
        declared_weights: ScoringWeights,
        action: str,
        score_components: Optional[Dict[str, float]],
        dismiss_reason: Optional[str],
    ) -> Tuple[ScoringWeights, bool, Dict[str, List[float]]]:
        adapt_cfg = self._profile_cfg.get("weight_adaptation") or {}
        if not bool(adapt_cfg.get("enabled", True)):
            return current_weights, False, {}

        boosts_map = adapt_cfg.get("dismiss_reason_boosts") or {}
        reason_boosts = boosts_map.get(dismiss_reason) if (action == "dismiss" and dismiss_reason) else None
        if score_components is None and not reason_boosts:
            return current_weights, False, {}

        lo = float(adapt_cfg.get("min_weight", 0.05))
        hi = float(adapt_cfg.get("max_weight", 0.70))
        pull = max(0.0, min(1.0, float(adapt_cfg.get("declared_anchor_pull", 0.10))))
        rates = adapt_cfg.get("action_learning_rates") or {}
        lr = float(rates.get(action, 0.0))

        w_curr = _weights_to_list(current_weights)
        w_decl = _weights_to_list(declared_weights)
        w_new = list(w_curr)
        source_deltas: Dict[str, List[float]] = {}

        if score_components is not None and lr != 0.0:
            comps = self._extract_component_vector(score_components)
            mean_c = sum(comps) / 4.0
            delta_learn = [lr * (comps[i] - mean_c) for i in range(4)]
            for i in range(4):
                w_new[i] += delta_learn[i]
            scaled_learn = [(1.0 - pull) * x for x in delta_learn]
            if max(abs(x) for x in scaled_learn) > 1e-12:
                source_deltas[f"learn:{action}"] = scaled_learn

        if isinstance(reason_boosts, dict):
            delta_boost = [0.0, 0.0, 0.0, 0.0]
            for i, key in enumerate(WEIGHT_KEYS):
                if key in reason_boosts:
                    val = float(reason_boosts[key])
                    delta_boost[i] = val
                    w_new[i] += val
            mean_boost = sum(delta_boost) / 4.0
            delta_boost_centered = [x - mean_boost for x in delta_boost]
            scaled_boost = [(1.0 - pull) * x for x in delta_boost_centered]
            if max(abs(x) for x in scaled_boost) > 1e-12:
                source_deltas[f"dismiss:{dismiss_reason}"] = scaled_boost

        for i in range(4):
            w_new[i] = (1.0 - pull) * w_new[i] + pull * w_decl[i]

        projected = _project_bounded_simplex(w_new, lo=lo, hi=hi)
        updated = _list_to_weights(projected)
        rep = validate_scoring_weights(updated)
        if not rep.is_valid:
            raise ValueError(f"Weight adaptation violated invariants: {[i.message for i in rep.errors]}")
        return updated, True, source_deltas

    def create_cold_start_profile(self, onboarding: OnboardingInput) -> UserProfileState:
        if not onboarding.user_id or not str(onboarding.user_id).strip():
            raise ValueError("onboarding.user_id must be a non-empty string.")

        preset_name, init_weights = self._resolve_initial_weights(
            onboarding.weight_preset,
            onboarding.custom_weights,
        )
        chip_tags = list(dict.fromkeys(str(c).strip() for c in onboarding.interest_chips if str(c).strip()))
        fmt_tags = list(dict.fromkeys(str(f).strip() for f in onboarding.format_chips if str(f).strip()))
        clean_free = (onboarding.free_text or "").strip() or None
        u_declared, u_free_text = self._encode_cold_start_vectors(
            chip_tags,
            clean_free,
            format_chips=fmt_tags,
        )

        profile = UserProfile(
            user_id=str(onboarding.user_id).strip(),
            cohort=onboarding.cohort,
            faculty=onboarding.faculty,
            class_id=onboarding.class_id,
            interest_tags=chip_tags,
            user_vec=list(u_declared) if u_declared is not None else None,
            target_total=float(onboarding.target_total),
            target_by_group=dict(onboarding.target_by_group),
            max_budget_vnd=onboarding.max_budget_vnd,
            max_travel_min=onboarding.max_travel_min,
            weights=init_weights,
        )
        return UserProfileState(
            profile=profile,
            home_campus=onboarding.home_campus,
            u_declared=u_declared,
            u_learned=None,
            u_learned_accum=None,
            weight_preset=preset_name,
            declared_weights=init_weights,
            behavior_count=0,
            weight_update_count=0,
            weight_attribution={},
            free_text=clean_free,
            u_free_text=u_free_text,
            format_chips=fmt_tags,
        )

    def record_behavior(
        self,
        state: UserProfileState,
        signal: BehaviorSignal,
    ) -> UserProfileState:
        action = str(signal.action).strip()
        if action not in VALID_BEHAVIOR_ACTIONS:
            raise ValueError(
                f"Unsupported behavior action '{action}'. Must be one of {VALID_BEHAVIOR_ACTIONS}"
            )
        eid = str(signal.event_id).strip()
        if not eid:
            raise ValueError("BehaviorSignal.event_id must be non-empty.")

        # 1. Update event state lists cleanly (deduplicated)
        p = state.profile
        if action == "save" and eid not in p.saved_event_ids:
            p.saved_event_ids.append(eid)
        elif action == "joined" and eid not in p.participated_event_ids:
            p.participated_event_ids.append(eid)
        elif action == "dismiss" and eid not in p.hidden_event_ids:
            p.hidden_event_ids.append(eid)

        # 2. Update Rocchio learned vector (u_learned) with recency decay
        vec_weights = self._profile_cfg.get("behavior_vector_weights") or {}
        decay = max(0.0, min(1.0, float(self._profile_cfg.get("learned_recency_decay", 0.92))))
        if signal.event_vector is not None:
            if len(signal.event_vector) != EMBEDDING_DIMENSION:
                raise ValueError(
                    f"Expected {EMBEDDING_DIMENSION}d event_vector, got {len(signal.event_vector)}"
                )
            ev_vec = l2_normalize(signal.event_vector)
            alpha = float(vec_weights.get(action, 0.0))
            if state.u_learned_accum is None:
                state.u_learned_accum = [0.0] * EMBEDDING_DIMENSION
                for i in range(EMBEDDING_DIMENSION):
                    state.u_learned_accum[i] = alpha * ev_vec[i]
            else:
                for i in range(EMBEDDING_DIMENSION):
                    state.u_learned_accum[i] = decay * state.u_learned_accum[i] + alpha * ev_vec[i]

            if l2_norm(state.u_learned_accum) > 1e-12:
                state.u_learned = l2_normalize(state.u_learned_accum)
            else:
                state.u_learned = None

            p.user_vec = self._blend_user_vector(
                state.u_declared,
                state.u_learned,
                u_learned_accum=state.u_learned_accum,
            )

        # 3. Behavior-driven adaptation of w1..w4 + exact weight attribution
        updated_weights, weights_changed, source_deltas = self._adapt_weights(
            current_weights=p.weights,
            declared_weights=state.declared_weights,
            action=action,
            score_components=signal.score_components,
            dismiss_reason=signal.dismiss_reason,
        )
        p.weights = updated_weights
        state.behavior_count += 1
        if weights_changed:
            adapt_cfg = self._profile_cfg.get("weight_adaptation") or {}
            pull = max(0.0, min(1.0, float(adapt_cfg.get("declared_anchor_pull", 0.10))))
            decay = 1.0 - pull
            for entry in state.weight_attribution.values():
                entry.acc = [x * decay for x in entry.acc]

            clean_title = (
                str(signal.event_title).strip()
                if signal.event_title is not None and str(signal.event_title).strip()
                else None
            )
            for bucket, d_vec in source_deltas.items():
                entry = state.weight_attribution.get(bucket)
                if entry is None:
                    entry = AttributionEntry()
                    state.weight_attribution[bucket] = entry
                for i in range(4):
                    entry.acc[i] += d_vec[i]
                entry.count += 1
                entry.last_example_event_id = eid
                if clean_title is not None:
                    entry.last_example_title = clean_title

            w_after = _weights_to_list(updated_weights)
            w_decl = _weights_to_list(state.declared_weights)
            acc_sum = [0.0, 0.0, 0.0, 0.0]
            for entry in state.weight_attribution.values():
                for i in range(4):
                    acc_sum[i] += entry.acc[i]
            residual = [(w_after[i] - w_decl[i]) - acc_sum[i] for i in range(4)]
            if max(abs(x) for x in residual) > 1e-12:
                adj = state.weight_attribution.get("adjust")
                if adj is None:
                    adj = AttributionEntry()
                    state.weight_attribution["adjust"] = adj
                for i in range(4):
                    adj.acc[i] += residual[i]

            state.weight_update_count += 1

        return state

    def set_custom_weights(
        self,
        state: UserProfileState,
        weights: ScoringWeights,
        *,
        update_declared: bool = True,
    ) -> UserProfileState:
        w_old = _weights_to_list(state.profile.weights)
        normalized = _normalize_weights_strict(weights)
        state.profile.weights = normalized
        if update_declared:
            state.declared_weights = normalized
            state.weight_preset = "custom"
            state.weight_attribution.clear()
        else:
            w_new = _weights_to_list(normalized)
            diff = [w_new[i] - w_old[i] for i in range(4)]
            override = state.weight_attribution.get("manual_override")
            if override is None:
                override = AttributionEntry()
                state.weight_attribution["manual_override"] = override
            for i in range(4):
                override.acc[i] += diff[i]
            override.count += 1
        return state

    def update_declared_preferences(
        self,
        state: UserProfileState,
        *,
        interest_chips: Optional[Sequence[str]] = None,
        format_chips: Optional[Sequence[str]] = None,
        free_text: Optional[str] = None,
        declared_weights: Optional[ScoringWeights] = None,
        weight_preset: Optional[str] = None,
        reset_current_weights: bool = False,
        target_total: Optional[float] = None,
        cohort: Optional[str] = None,
        faculty: Optional[str] = None,
        home_campus: Optional[str] = None,
    ) -> UserProfileState:
        """Selectively update declared onboarding anchors while preserving learned behavior."""
        if target_total is not None:
            state.profile.target_total = max(0.0, min(100.0, float(target_total)))
        if cohort is not None:
            state.profile.cohort = cohort or None
        if faculty is not None:
            state.profile.faculty = faculty or None
        if home_campus is not None:
            state.home_campus = home_campus or None

        recompute_vec = False
        if interest_chips is not None:
            new_chips = list(dict.fromkeys(str(c).strip() for c in interest_chips if str(c).strip()))
            if new_chips != state.profile.interest_tags:
                state.profile.interest_tags = new_chips
                recompute_vec = True
        if format_chips is not None:
            new_fmts = list(dict.fromkeys(str(f).strip() for f in format_chips if str(f).strip()))
            if new_fmts != state.format_chips:
                state.format_chips = new_fmts
                recompute_vec = True
        if free_text is not None:
            clean_free = str(free_text).strip() or None
            if clean_free != state.free_text:
                state.free_text = clean_free
                recompute_vec = True

        if recompute_vec or (state.profile.interest_tags and state.u_declared is None):
            u_declared, u_free_text = self._encode_cold_start_vectors(
                state.profile.interest_tags,
                state.free_text,
                format_chips=state.format_chips,
            )
            state.u_declared = u_declared
            state.u_free_text = u_free_text
            state.profile.user_vec = self._blend_user_vector(
                state.u_declared,
                state.u_learned,
                u_learned_accum=state.u_learned_accum,
            )

        if declared_weights is not None:
            norm_decl = _normalize_weights_strict(declared_weights)
            state.declared_weights = norm_decl
            if weight_preset:
                state.weight_preset = str(weight_preset)
            if reset_current_weights:
                state.profile.weights = ScoringWeights(**norm_decl.to_dict())
                state.weight_attribution.clear()
                state.weight_update_count = 0

        return state

    def reset_learned_behavior(self, state: UserProfileState) -> UserProfileState:
        """Reset learned behavior signals back to the student's cold-start baseline."""
        state.u_learned = None
        state.u_learned_accum = None
        state.profile.user_vec = list(state.u_declared) if state.u_declared is not None else None
        state.profile.weights = ScoringWeights(
            w1_gain=state.declared_weights.w1_gain,
            w2_interest=state.declared_weights.w2_interest,
            w3_fit=state.declared_weights.w3_fit,
            w4_urgency=state.declared_weights.w4_urgency,
        )
        state.profile.saved_event_ids.clear()
        state.profile.hidden_event_ids.clear()
        state.weight_attribution.clear()
        state.behavior_count = 0
        state.weight_update_count = 0
        return state
