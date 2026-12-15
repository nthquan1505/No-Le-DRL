"""Explainable Pairwise Boundary Reranker for the 4 primary Rubric v3.2 confusion pairs:
  1. `1.9 <-> 3.5` (Cross-group C1 Academic/Research/Career vs C3 Political-Social/Arts/Sports/Movement)
  2. `1.6 <-> 3.5` (Cross-group C1 Faculty/School Academic Competition vs C3 Class/Club Activity)
  3. `3.1 <-> 3.5` (Within C3: Faculty/School Formal Competition vs Class/Club Activity)
  4. `4.3 <-> 4.5` (Within C4: Direct Volunteer Participation vs Indirect Donation/Fundraising)

Design principles:
  - Soft, bounded reranking (`|shift| <= max_rerank_shift`) activated ONLY when a target pair
    competes closely within `activation_gap` of Top-1.
  - Uses ONLY observable text cues from `title + description + format` and optional calibrated
    cross-group contrast. Never infers personal student attendance, role, or points.
  - When competing signals conflict (e.g., mixed volunteering + fundraising post), applies zero
    shift so `RubricRuleValidator` routes the ambiguous event to `NEEDS_REVIEW`.
  - Every applied adjustment is recorded with full provenance for auditability.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.classification.embeddings.event_text_builder import (
    extract_activity_format_tokens,
    normalize_event_text,
)
from src.classification.only_rubric.criterion_retriever import CriterionScoreEntry

# ---------------------------------------------------------------------------
# High-precision observable cue vocabularies (Rubric v3.2 + Q-001/Q-011)
# ---------------------------------------------------------------------------

# High-specificity Group 1 (C1) academic / research / career-orientation cues
_C1_STRICT_ACADEMIC_CUES: Tuple[str, ...] = (
    "nghiên cứu khoa học",
    "nckh",
    "seminar",
    "hội thảo khoa học",
    "hội thảo chuyên đề",
    "tọa đàm khoa học",
    "tech talk",
    "tư vấn hướng nghiệp",
    "định hướng nghề nghiệp",
    "viết cv",
    "phỏng vấn thực tập",
    "tham quan doanh nghiệp",
    "company tour",
    "ôn thi",
    "lớp ôn tập",
    "trường hè",
    "học bổng",
    "báo cáo viên",
    "hội nghị khoa học",
)

# High-specificity Group 3 (C3) movement / arts / sports / entertainment / class-club cues
_C3_MOVEMENT_CUES: Tuple[str, ...] = (
    "văn nghệ",
    "đêm nhạc",
    "âm nhạc",
    "ca hát",
    "thể thao",
    "bóng đá",
    "futsal",
    "cầu lông",
    "bóng chuyền",
    "e-sports",
    "esports",
    "liên quân",
    "minigame",
    "mini game",
    "trà chiều",
    "giải trí",
    "phong trào",
    "teambuilding",
    "team building",
    "hội trại",
    "chi đoàn",
    "chi hội",
    "cấp lớp",
    "sinh hoạt lớp",
    "đêm hội",
    "chào đón tân sinh viên",
    "tâm lý",
    "trò chơi",
)

# 1.6 Specific: Faculty / School Academic Competitions (Q-001, Q-006)
_COMP_1_6_CUES: Tuple[str, ...] = (
    "olympic",
    "icpc",
    "hackathon",
    "cuộc thi học thuật",
    "thi học thuật",
    "lập trình sinh viên",
    "kỳ thi toán",
    "kỳ thi vật lý",
    "kỳ thi hóa",
    "cuộc thi nghiên cứu khoa học",
    "cuộc thi sáng tạo khoa học",
)

# Organizational Level Cues (3.1 vs 3.5 & 1.6 vs 3.5 — Q-001)
_LEVEL_FACULTY_SCHOOL_CUES: Tuple[str, ...] = (
    "cấp trường",
    "cấp khoa",
    "toàn trường",
    "cấp thành",
    "cấp đhqg",
    "đoàn trường",
    "hội sinh viên trường",
)

_LEVEL_CLASS_CLUB_CUES: Tuple[str, ...] = (
    "cấp lớp",
    "chi đoàn",
    "chi hội",
    "nội bộ lớp",
    "sinh hoạt lớp",
    "ban cán sự lớp",
    "câu lạc bộ",
    "clb",
    "sinh hoạt định kỳ",
    "minigame",
    "trà chiều",
    "giao lưu",
)

# 3.1 Specific: Formal Political / History / Arts / Sports Competition
_COMP_3_1_CUES: Tuple[str, ...] = (
    "cuộc thi",
    "hội thi",
    "giải đấu",
    "hội thao",
    "mác",
    "lênin",
    "tư tưởng hồ chí minh",
    "lịch sử",
    "chính trị",
    "văn hóa văn nghệ",
    "thể dục thể thao",
    "văn nghệ truyền thống",
)

# 4.5 Specific: Indirect Donation / Fundraising (Q-011)
_DONATION_4_5_CUES: Tuple[str, ...] = (
    "quyên góp",
    "gây quỹ",
    "ủng hộ hiện kim",
    "ủng hộ hiện vật",
    "ủng hộ đồng bào",
    "ủng hộ lũ lụt",
    "chuyển khoản",
    "số tài khoản",
    "stk",
    "mua hàng gây quỹ",
    "bán hàng gây quỹ",
    "gian hàng gây quỹ",
    "đóng góp quỹ",
    "hòm từ thiện",
    "quyên tặng",
    "gây quỹ thiện nguyện",
    "đóng góp hiện vật",
)

# 4.3 Specific: Direct Hands-on Volunteer Participation (Q-011)
_DIRECT_VOLUNTEER_4_3_CUES: Tuple[str, ...] = (
    "tuyển tình nguyện viên",
    "tuyển chiến sĩ",
    "tình nguyện viên",
    "chiến sĩ tình nguyện",
    "ra quân",
    "tham gia trực tiếp",
    "chiến dịch tình nguyện",
    "mùa hè xanh",
    "xuân tình nguyện",
    "chủ nhật xanh",
    "tiếp sức mùa thi",
    "dọn rác",
    "trồng cây",
    "trực tiếp hỗ trợ",
    "đội hình tình nguyện",
    "ngày hội tình nguyện",
    "tình nguyện tại",
    "thiện nguyện tại",
)


@dataclass(frozen=True)
class BoundaryRerankEvent:
    """Auditable record of one pairwise boundary reranking decision."""

    pair: str
    winner: Optional[str]
    loser: Optional[str]
    shift_applied: float
    group_direct_delta: Optional[float]
    matched_cues_a: Tuple[str, ...]
    matched_cues_b: Tuple[str, ...]
    rationale: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pair": self.pair,
            "winner": self.winner,
            "loser": self.loser,
            "shift_applied": round(float(self.shift_applied), 6),
            "group_direct_delta": (
                round(float(self.group_direct_delta), 6) if self.group_direct_delta is not None else None
            ),
            "matched_cues_a": list(self.matched_cues_a),
            "matched_cues_b": list(self.matched_cues_b),
            "rationale": self.rationale,
        }


def _match_cues(text_lower: str, cues: Sequence[str]) -> Tuple[str, ...]:
    return tuple(c for c in cues if c in text_lower)


class BoundaryPairReranker:
    """Soft, explainable pairwise reranker for the 4 primary Rubric v3.2 confusion pairs."""

    def __init__(
        self,
        *,
        activation_gap: float = 0.035,
        max_rerank_shift: float = 0.025,
        cross_group_direct_weight: float = 0.0,
        cue_step: float = 0.008,
    ) -> None:
        self.activation_gap = float(activation_gap)
        self.max_rerank_shift = float(max_rerank_shift)
        # Default 0.0 because raw E5 C1 direct_group cosine is systematically higher than C3's 4-topic summary;
        # callers can still enable a non-zero weight if using a calibrated group encoder.
        self.cross_group_direct_weight = float(cross_group_direct_weight)
        self.cue_step = float(cue_step)

    def _clip(self, val: float) -> float:
        return float(max(-self.max_rerank_shift, min(self.max_rerank_shift, val)))

    def rerank(
        self,
        *,
        event: Dict[str, Any],
        global_entries: Sequence[CriterionScoreEntry],
        direct_group_scores: Dict[str, float],
    ) -> Tuple[List[CriterionScoreEntry], Tuple[BoundaryRerankEvent, ...]]:
        """Inspect closely competing Top-3 criteria and apply bounded pairwise adjustments."""
        if len(global_entries) < 2:
            return list(global_entries), ()

        title = normalize_event_text(event.get("title"))
        desc = normalize_event_text(event.get("description"))
        fmt_tokens = extract_activity_format_tokens(event)
        combined_lower = f"{title} {' '.join(fmt_tokens)} {desc}".strip().lower()

        top1_score = float(global_entries[0].final_score)
        close_entries = [
            e for e in global_entries[:3] if (top1_score - float(e.final_score)) <= self.activation_gap
        ]
        close_refs = {e.criterion_ref for e in close_entries}
        if len(close_refs) < 2:
            return list(global_entries), ()

        adjustments: Dict[str, float] = {e.criterion_ref: 0.0 for e in global_entries}
        rerank_logs: List[BoundaryRerankEvent] = []

        # ------------------------------------------------------------------
        # Pair 1: 1.9 <-> 3.5 (Cross-group C1 Academic/Career vs C3 Movement/Class-Club)
        # ------------------------------------------------------------------
        if {"1.9", "3.5"}.issubset(close_refs):
            c1_cues = _match_cues(combined_lower, _C1_STRICT_ACADEMIC_CUES)
            c3_cues = _match_cues(combined_lower, _C3_MOVEMENT_CUES)
            g_delta = (
                float(direct_group_scores["C1"] - direct_group_scores["C3"])
                if ("C1" in direct_group_scores and "C3" in direct_group_scores)
                else 0.0
            )
            shift = 0.0
            if c3_cues and not c1_cues:
                # Clear Group 3 movement/arts/sports/class-club event -> favor 3.5
                shift = -self._clip((len(c3_cues) + 0.5) * self.cue_step)
            elif c1_cues and not c3_cues:
                # Clear Group 1 academic/research/career event -> favor 1.9
                shift = self._clip((len(c1_cues) + 0.5) * self.cue_step + self.cross_group_direct_weight * g_delta)
            elif len(c3_cues) >= len(c1_cues) + 2:
                shift = -self._clip((len(c3_cues) - len(c1_cues)) * self.cue_step * 0.7)
            elif len(c1_cues) >= len(c3_cues) + 2:
                shift = self._clip((len(c1_cues) - len(c3_cues)) * self.cue_step * 0.7)

            if abs(shift) >= 0.004:
                adjustments["1.9"] += shift * 0.5
                adjustments["3.5"] -= shift * 0.5
                winner, loser = ("1.9", "3.5") if shift > 0 else ("3.5", "1.9")
                rerank_logs.append(
                    BoundaryRerankEvent(
                        pair="1.9<->3.5",
                        winner=winner,
                        loser=loser,
                        shift_applied=abs(shift),
                        group_direct_delta=g_delta,
                        matched_cues_a=c1_cues[:4],
                        matched_cues_b=c3_cues[:4],
                        rationale=(
                            f"Cross-group C1 vs C3 disambiguation "
                            f"(c1_strict={len(c1_cues)}, c3_movement={len(c3_cues)}, direct_delta={g_delta:+.4f})."
                        ),
                    )
                )

        # ------------------------------------------------------------------
        # Pair 2: 1.6 <-> 3.5 (Cross-group C1 Academic Competition vs C3 Class/Club)
        # ------------------------------------------------------------------
        if {"1.6", "3.5"}.issubset(close_refs):
            c16_cues = _match_cues(combined_lower, _COMP_1_6_CUES)
            lvl_high = _match_cues(combined_lower, _LEVEL_FACULTY_SCHOOL_CUES)
            lvl_low = _match_cues(combined_lower, _LEVEL_CLASS_CLUB_CUES)
            c3_cues = _match_cues(combined_lower, _C3_MOVEMENT_CUES)
            g_delta = (
                float(direct_group_scores["C1"] - direct_group_scores["C3"])
                if ("C1" in direct_group_scores and "C3" in direct_group_scores)
                else 0.0
            )
            shift = 0.0
            if c16_cues and not c3_cues and not (lvl_low and not lvl_high):
                shift = self._clip((len(c16_cues) + (0.8 if lvl_high else 0.0)) * self.cue_step)
            elif (c3_cues or lvl_low) and not c16_cues and not lvl_high:
                shift = -self._clip((len(c3_cues) + len(lvl_low)) * self.cue_step)

            if abs(shift) >= 0.004:
                adjustments["1.6"] += shift * 0.5
                adjustments["3.5"] -= shift * 0.5
                winner, loser = ("1.6", "3.5") if shift > 0 else ("3.5", "1.6")
                rerank_logs.append(
                    BoundaryRerankEvent(
                        pair="1.6<->3.5",
                        winner=winner,
                        loser=loser,
                        shift_applied=abs(shift),
                        group_direct_delta=g_delta,
                        matched_cues_a=(*c16_cues[:3], *lvl_high[:2]),
                        matched_cues_b=(*c3_cues[:3], *lvl_low[:2]),
                        rationale=(
                            f"Cross-group C1 academic competition vs C3 class/club activity "
                            f"(c16={len(c16_cues)}, c3={len(c3_cues)}, lvl_high={len(lvl_high)}, lvl_low={len(lvl_low)})."
                        ),
                    )
                )

        # ------------------------------------------------------------------
        # Pair 3: 3.1 <-> 3.5 (Within C3: Organizational Level — Faculty/School vs Class/Club)
        # ------------------------------------------------------------------
        if {"3.1", "3.5"}.issubset(close_refs):
            lvl_high = _match_cues(combined_lower, _LEVEL_FACULTY_SCHOOL_CUES)
            lvl_low = _match_cues(combined_lower, _LEVEL_CLASS_CLUB_CUES)
            comp_31 = _match_cues(combined_lower, _COMP_3_1_CUES)

            shift = 0.0
            rationale = ""
            if lvl_high and comp_31 and not lvl_low:
                # Explicit faculty/school level + formal political/arts/sports competition -> 3.1
                shift = self._clip((len(lvl_high) + len(comp_31)) * self.cue_step)
                rationale = "Explicit faculty/school level + formal competition cues favor 3.1 over 3.5."
            elif lvl_low and not lvl_high:
                # Q-001: class/club/minigame/giao lưu without explicit faculty/school level -> 3.5
                shift = -self._clip((len(lvl_low) + 0.8) * self.cue_step)
                rationale = "Observable class/club level cues without faculty/school scope favor 3.5 over 3.1."

            if abs(shift) >= 0.004:
                adjustments["3.1"] += shift * 0.5
                adjustments["3.5"] -= shift * 0.5
                winner, loser = ("3.1", "3.5") if shift > 0 else ("3.5", "3.1")
                rerank_logs.append(
                    BoundaryRerankEvent(
                        pair="3.1<->3.5",
                        winner=winner,
                        loser=loser,
                        shift_applied=abs(shift),
                        group_direct_delta=None,
                        matched_cues_a=(*lvl_high[:2], *comp_31[:3]),
                        matched_cues_b=lvl_low[:3],
                        rationale=rationale,
                    )
                )

        # ------------------------------------------------------------------
        # Pair 4: 4.3 <-> 4.5 (Within C4: Direct Volunteer vs Indirect Donation/Fundraising)
        # ------------------------------------------------------------------
        if {"4.3", "4.5"}.issubset(close_refs):
            vol_43 = _match_cues(combined_lower, _DIRECT_VOLUNTEER_4_3_CUES)
            don_45 = _match_cues(combined_lower, _DONATION_4_5_CUES)

            shift = 0.0
            rationale = ""
            if don_45 and not vol_43:
                shift = -self._clip((len(don_45) + 1.0) * self.cue_step)
                rationale = "Observable indirect donation/fundraising cues without direct volunteer labor favor 4.5."
            elif vol_43 and not don_45:
                shift = self._clip((len(vol_43) + 1.0) * self.cue_step)
                rationale = "Observable direct volunteering/campaign cues without donation-only cues favor 4.3."

            if abs(shift) >= 0.004:
                adjustments["4.3"] += shift * 0.5
                adjustments["4.5"] -= shift * 0.5
                winner, loser = ("4.3", "4.5") if shift > 0 else ("4.5", "4.3")
                rerank_logs.append(
                    BoundaryRerankEvent(
                        pair="4.3<->4.5",
                        winner=winner,
                        loser=loser,
                        shift_applied=abs(shift),
                        group_direct_delta=None,
                        matched_cues_a=vol_43[:4],
                        matched_cues_b=don_45[:4],
                        rationale=rationale,
                    )
                )

        if not rerank_logs:
            return list(global_entries), ()

        updated: List[CriterionScoreEntry] = []
        for e in global_entries:
            delta = adjustments.get(e.criterion_ref, 0.0)
            new_score = float(e.final_score + delta)
            updated.append(
                CriterionScoreEntry(
                    rank=0,
                    criterion_ref=e.criterion_ref,
                    group_ref=e.group_ref,
                    official_name=e.official_name,
                    final_score=new_score,
                    positive_score=e.positive_score,
                    max_raw_positive_similarity=e.max_raw_positive_similarity,
                    max_negative_similarity=e.max_negative_similarity,
                    contrastive_penalty=e.contrastive_penalty,
                    family_scores=e.family_scores,
                    family_contributions=e.family_contributions,
                    supporting_families_count=e.supporting_families_count,
                    positive_prototype_count=e.positive_prototype_count,
                    top_positive_hits=e.top_positive_hits,
                    top_negative_hits=e.top_negative_hits,
                    is_edge_case=e.is_edge_case,
                )
            )
        updated.sort(key=lambda e: (-e.final_score, -e.max_raw_positive_similarity, e.criterion_ref))
        reranked = [
            CriterionScoreEntry(
                rank=idx,
                criterion_ref=e.criterion_ref,
                group_ref=e.group_ref,
                official_name=e.official_name,
                final_score=e.final_score,
                positive_score=e.positive_score,
                max_raw_positive_similarity=e.max_raw_positive_similarity,
                max_negative_similarity=e.max_negative_similarity,
                contrastive_penalty=e.contrastive_penalty,
                family_scores=e.family_scores,
                family_contributions=e.family_contributions,
                supporting_families_count=e.supporting_families_count,
                positive_prototype_count=e.positive_prototype_count,
                top_positive_hits=e.top_positive_hits,
                top_negative_hits=e.top_negative_hits,
                is_edge_case=e.is_edge_case,
            )
            for idx, e in enumerate(updated, start=1)
        ]
        return reranked, tuple(rerank_logs)
