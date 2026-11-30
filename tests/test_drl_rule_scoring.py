"""Comprehensive unit & integration tests for deterministic HCMUS DRL rule-based scoring (`src.scoring`)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Optional

import pytest
import yaml

from src.scoring import (
    CanonicalRole,
    DefaultEventRepository,
    DisciplineLevel,
    DRLRank,
    EnrollmentStatus,
    InMemoryEventRepository,
    ProgramType,
    RuleBasedEventScorer,
    ScoringStatus,
    SemesterAggregator,
    SemesterRecordInput,
    SemesterSummaryEntry,
    StudentEvaluationPolicy,
    StudentPolicyInput,
    calculate_event_score,
    calculateEventScore,
    load_scoring_rules,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _make_event(
    event_id: str,
    *,
    criterion_ref: Optional[str] = None,
    criterion_key: Optional[str] = None,
    group_id: Optional[str] = None,
    cls_status: str = "PREDICTED",
    title: str = "Sample HCMUS Event",
    is_cancelled: bool = False,
    metadata: Optional[Dict[str, Any]] = None,
    start_datetime: Optional[str] = None,
    end_datetime: Optional[str] = None,
    include_classification: bool = True,
    db_category: Optional[int] = None,
) -> Dict[str, Any]:
    rec: Dict[str, Any] = {
        "event_id": event_id,
        "title": title,
        "is_cancelled": is_cancelled,
        "metadata": dict(metadata or {}),
    }
    if start_datetime is not None:
        rec["start_datetime"] = start_datetime
    if end_datetime is not None:
        rec["end_datetime"] = end_datetime
    if db_category is not None:
        rec["db_category"] = db_category
    if include_classification:
        rec["classification"] = {
            "status": cls_status,
            "predicted_criterion_ref": criterion_ref,
            "predicted_criterion_key": criterion_key,
            "predicted_group_id": group_id,
        }
    return rec


# =============================================================================
# 1. CATEGORY COVERAGE, ROLE MAPPING & NON-DOUBLE-COUNTING
# =============================================================================


class TestCategoryAndRoleMapping:
    def test_all_51_rubric_v2_criteria_are_mapped_in_rule_catalog(self) -> None:
        rules = load_scoring_rules()
        rubric_v2_path = PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_v2.yaml"
        r2 = yaml.safe_load(rubric_v2_path.read_text(encoding="utf-8"))
        refs_v2 = [str(c["ref"]) for c in r2["criteria"]]
        assert len(refs_v2) == 51
        for ref in refs_v2:
            assert rules.resolve_category_to_criterion(ref) == ref
            spec = rules.get_criterion(ref)
            assert spec is not None
            src = rules.get_source_reference(ref)
            assert src is not None
            assert src.document == "res/drl2025.pdf"
            assert src.page >= 126

    def test_v1_semantic_keys_and_v2_generated_keys_resolve(self) -> None:
        rules = load_scoring_rules()
        assert rules.resolve_category_to_criterion("C1.cuoc_thi_hoc_thuat") == "1.6"
        assert rules.resolve_category_to_criterion("C1.sinh_hoat_hoc_thuat") == "1.9"
        assert rules.resolve_category_to_criterion("C3.item_3_10") == "3.10"
        assert rules.resolve_category_to_criterion("C3.item_3_9") == "3.9"
        assert rules.resolve_category_to_criterion("C4.hien_mau") == "4.2"
        assert rules.resolve_category_to_criterion("P.sinh_hoat_cong_dan") == "6.4"

    @pytest.mark.parametrize(
        ("raw_role", "expected_role"),
        [
            ("participant", CanonicalRole.PARTICIPANT),
            ("Tham gia", CanonicalRole.PARTICIPANT),
            ("Tình nguyện viên", CanonicalRole.PARTICIPANT),
            ("Huy động lực lượng", CanonicalRole.PARTICIPANT),
            ("Gây quỹ", CanonicalRole.PARTICIPANT),
            ("host", CanonicalRole.ORGANIZER),
            ("organizer", CanonicalRole.ORGANIZER),
            ("BTC", CanonicalRole.ORGANIZER),
            ("Ban tổ chức", CanonicalRole.ORGANIZER),
            ("collaborator", CanonicalRole.COLLABORATOR),
            ("CTV", CanonicalRole.COLLABORATOR),
            ("Cộng tác viên", CanonicalRole.COLLABORATOR),
        ],
    )
    def test_controlled_role_normalization(self, raw_role: str, expected_role: CanonicalRole) -> None:
        rules = load_scoring_rules()
        canon, state = rules.normalize_role(raw_role)
        assert state == "OK"
        assert canon == expected_role

    @pytest.mark.parametrize("bad_role", ["spectator", "vip_guest", "admin", "judge"])
    def test_unknown_role_returns_needs_review(self, bad_role: str) -> None:
        repo = InMemoryEventRepository([_make_event("e1", criterion_ref="1.6", group_id="C1")])
        res = calculate_event_score("e1", bad_role, repository=repo)
        assert res.status == ScoringStatus.NEEDS_REVIEW.value
        assert res.points is None
        assert "role" in res.missing_fields

    def test_missing_role_never_inferred_from_event_title(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event(
                    "e_btc_title",
                    criterion_ref="1.7",
                    group_id="C1",
                    title="Tuyển Ban Tổ Chức cuộc thi học thuật AI 2026",
                )
            ]
        )
        res = calculate_event_score("e_btc_title", "", repository=repo)
        assert res.status == ScoringStatus.NEEDS_REVIEW.value
        assert res.points is None
        assert "role" in res.missing_fields

    def test_category_already_encoding_role_does_not_double_count(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e17", criterion_ref="1.7", group_id="C1"),
                _make_event("e314", criterion_ref="3.14", group_id="C3", metadata={"activity_level": "university"}),
                _make_event("e44", criterion_ref="4.4", group_id="C4", metadata={"activity_level": "faculty"}),
            ]
        )
        r17 = calculate_event_score("e17", "host", repository=repo)
        assert r17.status == ScoringStatus.SCORED.value
        assert r17.criterion_id == "1.7"
        assert r17.points == 10.0  # NOT 15

        r314 = calculate_event_score("e314", "Ban tổ chức", repository=repo)
        assert r314.status == ScoringStatus.SCORED.value
        assert r314.criterion_id == "3.14"
        assert r314.points == 10.0  # NOT 20

        r44 = calculate_event_score("e44", "collaborator", repository=repo)
        assert r44.status == ScoringStatus.SCORED.value
        assert r44.criterion_id == "4.4"
        assert r44.points == 3.0

        # Participant passed into role-specific category returns NEEDS_REVIEW
        r17_part = calculate_event_score("e17", "participant", repository=repo)
        assert r17_part.status == ScoringStatus.NEEDS_REVIEW.value
        assert r17_part.points is None

    def test_non_double_counting_redirect_from_base_activity(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e16", criterion_ref="1.6", group_id="C1"),
                _make_event("e35", criterion_ref="3.5", group_id="C3", metadata={"activity_level": "truong"}),
                _make_event("e43", criterion_ref="4.3", group_id="C4", metadata={"activity_level": "khoa"}),
            ]
        )
        r16_org = calculate_event_score("e16", "organizer", repository=repo)
        assert r16_org.status == ScoringStatus.SCORED.value
        assert r16_org.criterion_id == "1.7"
        assert r16_org.points == 10.0  # Redirected to 1.7, NOT 5 + 10
        assert "non_double_counting=ROLE_OVERRIDES_BASE_ACTIVITY" in r16_org.assumptions_applied

        r35_org = calculate_event_score("e35", "host", repository=repo)
        assert r35_org.status == ScoringStatus.SCORED.value
        assert r35_org.criterion_id == "3.14"
        assert r35_org.points == 10.0

        r43_ctv = calculate_event_score("e43", "ctv", repository=repo)
        assert r43_ctv.status == ScoringStatus.SCORED.value
        assert r43_ctv.criterion_id == "4.4"
        assert r43_ctv.points == 3.0

    @pytest.mark.parametrize(
        ("cls_status", "expected_score_status"),
        [
            ("NEEDS_REVIEW", ScoringStatus.NEEDS_REVIEW.value),
            ("NO_MATCH", ScoringStatus.SKIPPED.value),
            ("SKIPPED_NOT_EVENT", ScoringStatus.SKIPPED.value),
        ],
    )
    def test_non_predicted_classification_statuses_never_become_confirmed_scores(
        self, cls_status: str, expected_score_status: str
    ) -> None:
        repo = InMemoryEventRepository(
            [_make_event("e_np", criterion_ref="1.9", group_id="C1", cls_status=cls_status)]
        )
        res = calculate_event_score("e_np", "participant", repository=repo)
        assert res.status == expected_score_status
        assert res.points is None  # Never a confirmed 0-point score
        assert res.classification_status == cls_status

    def test_unmapped_category_and_db_group_only_return_needs_review(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e_bad_cat", criterion_ref="9.99", group_id="C9"),
                _make_event("e_db_only", include_classification=False, db_category=1),
            ]
        )
        r_bad = calculate_event_score("e_bad_cat", "participant", repository=repo)
        assert r_bad.status == ScoringStatus.NEEDS_REVIEW.value
        assert r_bad.points is None
        assert "criterion_mapping" in r_bad.missing_fields

        r_db = calculate_event_score("e_db_only", "participant", repository=repo)
        assert r_db.status == ScoringStatus.NEEDS_REVIEW.value
        assert r_db.points is None
        assert "classification.predicted_criterion_ref" in r_db.missing_fields


# =============================================================================
# 2. POINT BOUNDARIES (EVENT & SEMESTER CRITERIA)
# =============================================================================


class TestPointBoundaries:
    @pytest.mark.parametrize(
        ("gpa", "expected_pts"),
        [
            (4.99, 0.0),
            (5.0, 5.0),
            (6.49, 5.0),
            (6.5, 7.0),
            (7.99, 7.0),
            (8.0, 10.0),
            (8.99, 10.0),
            (9.0, 15.0),
            (10.0, 15.0),
        ],
    )
    def test_criterion_1_2_gpa_boundaries(self, gpa: float, expected_pts: float) -> None:
        agg = SemesterAggregator()
        recs = agg.evaluate_semester_criteria(SemesterRecordInput(semester_id="2025-1", semester_gpa=gpa))
        pts = sum(r.points for r in recs if r.criterion_id == "1.2")
        assert pts == expected_pts

    @pytest.mark.parametrize(
        ("delta", "expected_pts"),
        [
            (0.09, 0.0),
            (0.10, 2.0),
            (0.19, 2.0),
            (0.20, 4.0),
            (0.39, 4.0),
            (0.40, 6.0),
            (0.59, 6.0),
            (0.60, 8.0),
            (0.79, 8.0),
            (0.80, 10.0),
            (1.25, 10.0),
        ],
    )
    def test_criterion_1_4_gpa_delta_boundaries(self, delta: float, expected_pts: float) -> None:
        agg = SemesterAggregator()
        recs = agg.evaluate_semester_criteria(SemesterRecordInput(semester_id="2025-1", gpa_delta=delta))
        pts = sum(r.points for r in recs if r.criterion_id == "1.4")
        assert pts == expected_pts

    def test_criterion_2_2_strictly_greater_than_50_percent(self) -> None:
        agg = SemesterAggregator()
        # Exactly 50% MUST NOT score
        r_eq = agg.evaluate_semester_criteria(
            SemesterRecordInput(semester_id="2025-1", evaluated_courses_ratio=0.50)
        )
        assert not any(r.criterion_id == "2.2" for r in r_eq)

        # Strictly > 50% scores +5
        r_gt = agg.evaluate_semester_criteria(
            SemesterRecordInput(semester_id="2025-1", evaluated_courses_ratio=0.5001)
        )
        assert sum(r.points for r in r_gt if r.criterion_id == "2.2") == 5.0

        # Final-year student must also complete program evaluation
        r_fy_missing = agg.evaluate_semester_criteria(
            SemesterRecordInput(
                semester_id="2025-1",
                evaluated_courses_ratio=0.80,
                is_final_year=True,
                completed_program_evaluation=False,
            )
        )
        assert not any(r.criterion_id == "2.2" for r in r_fy_missing)

        r_fy_ok = agg.evaluate_semester_criteria(
            SemesterRecordInput(
                semester_id="2025-1",
                evaluated_courses_ratio=0.80,
                is_final_year=True,
                completed_program_evaluation=True,
            )
        )
        assert sum(r.points for r in r_fy_ok if r.criterion_id == "2.2") == 5.0

    def test_criterion_3_1_competition_level_boundaries(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e_univ", criterion_ref="3.1", group_id="C3", metadata={"activity_level": "university"}),
                _make_event("e_nat", criterion_ref="3.1", group_id="C3", metadata={"activity_level": "national"}),
                _make_event("e_fac", criterion_ref="3.1", group_id="C3", metadata={"activity_level": "faculty"}),
                _make_event("e_cls", criterion_ref="3.1", group_id="C3", metadata={"activity_level": "class"}),
                _make_event("e_none", criterion_ref="3.1", group_id="C3"),
            ]
        )
        assert calculate_event_score("e_univ", "participant", repository=repo).points == 10.0
        assert calculate_event_score("e_nat", "participant", repository=repo).points == 10.0
        assert calculate_event_score("e_fac", "participant", repository=repo).points == 5.0
        assert calculate_event_score("e_cls", "participant", repository=repo).status == ScoringStatus.NEEDS_REVIEW.value
        r_none = calculate_event_score("e_none", "participant", repository=repo)
        assert r_none.status == ScoringStatus.NEEDS_REVIEW.value
        assert "activity_level" in r_none.missing_fields

    def test_criterion_3_6_minimum_4_teams_and_level(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e_3t", criterion_ref="3.6", group_id="C3", metadata={"activity_level": "university", "participating_teams_count": 3}),
                _make_event("e_4t", criterion_ref="3.6", group_id="C3", metadata={"activity_level": "university", "participating_teams_count": 4}),
                _make_event("e_fac4", criterion_ref="3.6", group_id="C3", metadata={"activity_level": "faculty", "participating_teams_count": 6}),
                _make_event("e_miss", criterion_ref="3.6", group_id="C3"),
            ]
        )
        assert calculate_event_score("e_3t", "participant", repository=repo).status == ScoringStatus.SKIPPED.value
        r_4t = calculate_event_score("e_4t", "participant", repository=repo)
        assert r_4t.status == ScoringStatus.SCORED.value
        assert r_4t.points == 15.0
        assert calculate_event_score("e_fac4", "participant", repository=repo).status == ScoringStatus.SKIPPED.value
        r_miss = calculate_event_score("e_miss", "participant", repository=repo)
        assert r_miss.status == ScoringStatus.NEEDS_REVIEW.value
        assert set(r_miss.missing_fields) == {"participating_teams_count", "activity_level"}

    @pytest.mark.parametrize(
        ("hours", "expected_pts"),
        [
            (0.5, 5.0),
            (23.99, 5.0),
            (24.0, 10.0),
            (167.99, 10.0),
            (168.0, 15.0),
            (240.0, 15.0),
        ],
    )
    def test_criterion_4_3_volunteer_duration_boundaries(self, hours: float, expected_pts: float) -> None:
        repo = InMemoryEventRepository(
            [_make_event("e43", criterion_ref="4.3", group_id="C4", metadata={"volunteer_duration_hours": hours})]
        )
        res = calculate_event_score("e43", "volunteer", repository=repo)
        assert res.status == ScoringStatus.SCORED.value
        assert res.points == expected_pts

    def test_criterion_4_3_missing_duration_and_timestamp_fallback(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e43_miss", criterion_ref="4.3", group_id="C4"),
                _make_event(
                    "e43_ts",
                    criterion_ref="4.3",
                    group_id="C4",
                    start_datetime="2026-11-01T08:00:00+07:00",
                    end_datetime="2026-11-02T08:00:00+07:00",  # exactly 24h
                ),
            ]
        )
        r_miss = calculate_event_score("e43_miss", "participant", repository=repo)
        assert r_miss.status == ScoringStatus.NEEDS_REVIEW.value
        assert "volunteer_duration_hours" in r_miss.missing_fields

        r_ts = calculate_event_score("e43_ts", "participant", repository=repo)
        assert r_ts.status == ScoringStatus.SCORED.value
        assert r_ts.points == 10.0
        assert "volunteer_duration_inferred_from_event_timestamps" in r_ts.assumptions_applied

    @pytest.mark.parametrize("criterion_id", ["3.14", "4.4"])
    @pytest.mark.parametrize(
        ("role", "level", "expected_status", "expected_pts"),
        [
            ("organizer", "university", ScoringStatus.SCORED.value, 10.0),
            ("collaborator", "university", ScoringStatus.SCORED.value, 5.0),
            ("organizer", "faculty", ScoringStatus.SCORED.value, 5.0),
            ("organizer", "class", ScoringStatus.SCORED.value, 5.0),
            ("collaborator", "faculty", ScoringStatus.SCORED.value, 3.0),
            ("collaborator", "class", ScoringStatus.NEEDS_REVIEW.value, None),
            ("organizer", None, ScoringStatus.NEEDS_REVIEW.value, None),
        ],
    )
    def test_criteria_3_14_and_4_4_role_level_matrix(
        self,
        criterion_id: str,
        role: str,
        level: Optional[str],
        expected_status: str,
        expected_pts: Optional[float],
    ) -> None:
        grp = "C3" if criterion_id == "3.14" else "C4"
        meta = {"activity_level": level} if level is not None else {}
        repo = InMemoryEventRepository([_make_event("e_rl", criterion_ref=criterion_id, group_id=grp, metadata=meta)])
        res = calculate_event_score("e_rl", role, repository=repo)
        assert res.status == expected_status
        assert res.points == expected_pts

    def test_criterion_1_7_role_variants(self) -> None:
        repo = InMemoryEventRepository([_make_event("e17", criterion_ref="1.7", group_id="C1")])
        assert calculate_event_score("e17", "organizer", repository=repo).points == 10.0
        assert calculate_event_score("e17", "collaborator", repository=repo).points == 5.0
        assert calculate_event_score("e17", "participant", repository=repo).status == ScoringStatus.NEEDS_REVIEW.value

    @pytest.mark.parametrize(
        ("tier", "expected_pts"),
        [
            ("INTERNATIONAL_MEDAL", 20.0),
            ("NATIONAL_MEDAL", 15.0),
            ("VNU_OR_PROVINCIAL_MERIT", 15.0),
            ("MASS_ORG_MERIT", 10.0),
            ("RECTOR_COMMENDATION", 10.0),
            ("MASS_ORG_OR_LOCAL_COMMENDATION", 5.0),
        ],
    )
    def test_criterion_5_1_all_award_tiers(self, tier: str, expected_pts: float) -> None:
        repo = InMemoryEventRepository(
            [_make_event("e51", criterion_ref="5.1", group_id="C5", metadata={"award_tier": tier})]
        )
        res = calculate_event_score("e51", "participant", repository=repo)
        assert res.status == ScoringStatus.SCORED.value
        assert res.points == expected_pts

    def test_criteria_5_2_5_3_5_4_5_5_5_6_and_3_12_3_13_metadata_rules(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e52_1", criterion_ref="5.2", group_id="C5", metadata={"award_tier": "first"}),
                _make_event("e52_2", criterion_ref="5.2", group_id="C5", metadata={"award_tier": "second"}),
                _make_event("e52_51", criterion_ref="5.2", group_id="C5", metadata={"award_tier": "first", "covered_by_5_1": True}),
                _make_event("e53_ok", criterion_ref="5.3", group_id="C5", metadata={"activity_level": "city"}),
                _make_event("e53_low", criterion_ref="5.3", group_id="C5", metadata={"activity_level": "university"}),
                _make_event("e54_ok", criterion_ref="5.4", group_id="C5", metadata={"publication_level": "international"}),
                _make_event("e55_ok", criterion_ref="5.5", group_id="C5", metadata={"publication_level": "domestic"}),
                _make_event("e55_conflict", criterion_ref="5.5", group_id="C5", metadata={"publication_level": "international"}),
                _make_event("e56_ok", criterion_ref="5.6", group_id="C5", metadata={"awarding_org_licensed_in_vn": True}),
                _make_event("e56_no", criterion_ref="5.6", group_id="C5", metadata={"awarding_org_licensed_in_vn": False}),
                _make_event("e312_ok", criterion_ref="3.12", group_id="C3", metadata={"selection_mode": "official_selected"}),
                _make_event("e313_ok", criterion_ref="3.13", group_id="C3", metadata={"selection_mode": "self_applied"}),
                _make_event("e312_miss", criterion_ref="3.12", group_id="C3"),
            ]
        )
        assert calculate_event_score("e52_1", "participant", repository=repo).points == 5.0
        assert calculate_event_score("e52_2", "participant", repository=repo).points == 3.0
        assert calculate_event_score("e52_51", "participant", repository=repo).status == ScoringStatus.SKIPPED.value
        assert calculate_event_score("e53_ok", "participant", repository=repo).points == 15.0
        assert calculate_event_score("e53_low", "participant", repository=repo).status == ScoringStatus.SKIPPED.value
        assert calculate_event_score("e54_ok", "participant", repository=repo).points == 25.0
        assert calculate_event_score("e55_ok", "participant", repository=repo).points == 15.0
        assert calculate_event_score("e55_conflict", "participant", repository=repo).status == ScoringStatus.NEEDS_REVIEW.value
        assert calculate_event_score("e56_ok", "participant", repository=repo).points == 10.0
        assert calculate_event_score("e56_no", "participant", repository=repo).status == ScoringStatus.SKIPPED.value
        assert calculate_event_score("e312_ok", "participant", repository=repo).points == 15.0
        assert calculate_event_score("e313_ok", "participant", repository=repo).points == 10.0
        assert calculate_event_score("e312_miss", "participant", repository=repo).status == ScoringStatus.NEEDS_REVIEW.value

    def test_deduction_events_6_1_and_6_4(self) -> None:
        repo = InMemoryEventRepository(
            [
                _make_event("e61_fail", criterion_ref="6.1", group_id="P", metadata={"deduction_outcome": "NON_COMPLIANT"}),
                _make_event("e61_miss", criterion_ref="6.1", group_id="P"),
                _make_event("e64_miss_sess", criterion_ref="6.4", group_id="P", metadata={"civic_week_outcome": "MISSED_REQUIRED_SESSIONS"}),
                _make_event("e64_fail_ref", criterion_ref="6.4", group_id="P", metadata={"civic_week_outcome": "ATTENDED_FAILED_OR_MISSING_REFLECTION"}),
                _make_event("e64_ok", criterion_ref="6.4", group_id="P", metadata={"civic_week_outcome": "COMPLETED_ALL"}),
                _make_event("e64_no_meta", criterion_ref="6.4", group_id="P"),
            ]
        )
        assert calculate_event_score("e61_fail", "participant", repository=repo).points == -5.0
        assert calculate_event_score("e61_miss", "participant", repository=repo).status == ScoringStatus.NEEDS_REVIEW.value
        assert calculate_event_score("e64_miss_sess", "participant", repository=repo).points == -20.0
        assert calculate_event_score("e64_fail_ref", "participant", repository=repo).points == -10.0
        assert calculate_event_score("e64_ok", "participant", repository=repo).status == ScoringStatus.SKIPPED.value
        assert calculate_event_score("e64_no_meta", "participant", repository=repo).status == ScoringStatus.NEEDS_REVIEW.value


# =============================================================================
# 3. AGGREGATION, CAPS, DEDUPLICATION, EXCLUSIVITY & ARTICLE 6/7/8
# =============================================================================


class TestAggregationAndPolicies:
    def test_all_five_group_caps_and_total_cap_at_100(self) -> None:
        events = [
            # C1: 3 x 15 = 45 -> capped at 30
            *[_make_event(f"c1_{i}", criterion_ref="1.5", group_id="C1") for i in range(3)],
            # C2: 6 x 5 = 30 -> capped at 20
            *[_make_event(f"c2_{i}", criterion_ref="2.3", group_id="C2") for i in range(6)],
            # C3: 4 x 10 = 40 -> capped at 25
            *[
                _make_event(f"c3_{i}", criterion_ref="3.1", group_id="C3", metadata={"activity_level": "university"})
                for i in range(4)
            ],
            # C4: 3 x 15 = 45 -> capped at 25
            *[
                _make_event(f"c4_{i}", criterion_ref="4.3", group_id="C4", metadata={"volunteer_duration_hours": 170})
                for i in range(3)
            ],
            # C5: 2 x 25 = 50 -> capped at 30
            *[
                _make_event(f"c5_{i}", criterion_ref="5.4", group_id="C5", metadata={"publication_level": "international"})
                for i in range(2)
            ],
        ]
        repo = InMemoryEventRepository(events)
        scored = [calculate_event_score(ev["event_id"], "participant", repository=repo) for ev in events]

        agg = SemesterAggregator()
        sem = agg.aggregate_semester(semester_id="2025-1", event_results=scored)
        assert sem.raw_by_group["C1"] == 45.0 and sem.capped_by_group["C1"] == 30.0
        assert sem.raw_by_group["C2"] == 30.0 and sem.capped_by_group["C2"] == 20.0
        assert sem.raw_by_group["C3"] == 40.0 and sem.capped_by_group["C3"] == 25.0
        assert sem.raw_by_group["C4"] == 45.0 and sem.capped_by_group["C4"] == 25.0
        assert sem.raw_by_group["C5"] == 50.0 and sem.capped_by_group["C5"] == 30.0
        assert sem.total_positive == 130.0
        assert sem.raw_total == 130.0
        assert sem.final_total == 100.0
        assert sem.rank == DRLRank.XUAT_SAC.value

    def test_deductions_are_unlimited_and_lower_bound_floor_is_opt_in(self) -> None:
        events = [
            _make_event("d1", criterion_ref="6.4", group_id="P", metadata={"civic_week_outcome": "MISSED_REQUIRED_SESSIONS"}),
            _make_event("d2", criterion_ref="6.4", group_id="P", metadata={"civic_week_outcome": "MISSED_REQUIRED_SESSIONS"}),
            _make_event("d3", criterion_ref="6.1", group_id="P", metadata={"deduction_outcome": "NON_COMPLIANT"}),
        ]
        repo = InMemoryEventRepository(events)
        scored = [calculate_event_score(ev["event_id"], "participant", repository=repo) for ev in events]
        sem_input = SemesterRecordInput(
            semester_id="2025-1",
            missing_residence_declaration=True,  # -15
            discipline_level=DisciplineLevel.WARNING,  # -20
        )
        agg = SemesterAggregator()
        # Default: no artificial lower-bound floor
        res_default = agg.aggregate_semester(semester_id="2025-1", event_results=scored, semester_input=sem_input)
        assert res_default.total_deductions == -80.0
        assert res_default.final_total == -80.0
        assert res_default.lower_bound_floor_applied is False

        # Explicit opt-in floor=0
        res_floored = agg.aggregate_semester(
            semester_id="2025-1",
            event_results=scored,
            semester_input=sem_input,
            apply_lower_bound_floor=True,
            lower_bound_floor=0.0,
        )
        assert res_floored.final_total == 0.0
        assert res_floored.lower_bound_floor_applied is True
        assert "lower_bound_floor_assumption=0" in res_floored.assumptions_applied

    def test_duplicate_prevention_semester_scoped_and_5_1_5_2_exclusivity(self) -> None:
        events = [
            # Duplicate event_id scored twice
            _make_event("e_dup", criterion_ref="1.9", group_id="C1"),
            # Semester-scoped 1.8 & 4.2 appearing on two different events
            _make_event("e18_a", criterion_ref="1.8", group_id="C1"),
            _make_event("e18_b", criterion_ref="1.8", group_id="C1"),
            _make_event("e42_a", criterion_ref="4.2", group_id="C4"),
            _make_event("e42_b", criterion_ref="4.2", group_id="C4"),
            # 5.1 two awards for same content -> keep ONLY highest (+20, drop +10)
            _make_event("e51_low", criterion_ref="5.1", group_id="C5", metadata={"award_tier": "RECTOR_COMMENDATION", "award_content_id": "ICPC-2026"}),
            _make_event("e51_high", criterion_ref="5.1", group_id="C5", metadata={"award_tier": "INTERNATIONAL_MEDAL", "award_content_id": "ICPC-2026"}),
            # 5.2 for same award_content_id as 5.1 -> MUST BE EXCLUDED
            _make_event("e52_excl", criterion_ref="5.2", group_id="C5", metadata={"award_tier": "first", "award_content_id": "ICPC-2026", "competition_id": "ICPC-2026"}),
            # 5.2 two prizes in another competition -> keep ONLY highest (+5, drop +3)
            _make_event("e52_c_low", criterion_ref="5.2", group_id="C5", metadata={"award_tier": "third", "competition_id": "HACK-2026"}),
            _make_event("e52_c_high", criterion_ref="5.2", group_id="C5", metadata={"award_tier": "first", "competition_id": "HACK-2026"}),
        ]
        repo = InMemoryEventRepository(events)
        first_dup = calculate_event_score("e_dup", "participant", semester_id="2025-1", repository=repo)
        # Event-level ALREADY_COUNTED check
        second_dup_direct = calculate_event_score(
            "e_dup",
            "participant",
            semester_id="2025-1",
            counted_keys={first_dup.deduplication_key},
            repository=repo,
        )
        assert second_dup_direct.status == ScoringStatus.ALREADY_COUNTED.value
        assert second_dup_direct.points is None

        # Aggregation-level deduplication & exclusivity check
        all_results = [
            first_dup,
            calculate_event_score("e_dup", "participant", semester_id="2025-1", repository=repo),  # duplicate passed in
            *[
                calculate_event_score(ev["event_id"], "participant", semester_id="2025-1", repository=repo)
                for ev in events[1:]
            ],
        ]
        agg = SemesterAggregator()
        sem = agg.aggregate_semester(semester_id="2025-1", event_results=all_results)
        # C1: e_dup (+5 once) + e18 (+5 once) = 10
        assert sem.capped_by_group["C1"] == 10.0
        # C4: e42 (+10 once) = 10
        assert sem.capped_by_group["C4"] == 10.0
        # C5: 5.1 (+20 only) + 5.2 HACK-2026 (+5 only) = 25 (5.2 ICPC excluded by 5.1)
        assert sem.capped_by_group["C5"] == 25.0

    def test_criterion_5_11_excluded_when_5_8_to_5_10_present(self) -> None:
        agg = SemesterAggregator()
        sem_in = SemesterRecordInput(
            semester_id="2025-1",
            is_poor_or_near_poor=True,  # 5.10 (+10)
            has_tuition_exemption=True,  # 5.11 (+10) -> must be excluded
        )
        sem = agg.aggregate_semester(semester_id="2025-1", semester_input=sem_in)
        assert sem.capped_by_group["C5"] == 10.0

    def test_year_and_whole_course_averages_and_article8_overrides(self) -> None:
        agg = SemesterAggregator()
        sems = [
            SemesterSummaryEntry("2025-HK1", "2025-2026", 80.0, is_summer_semester=False),
            SemesterSummaryEntry("2025-HK2", "2025-2026", 90.0, is_summer_semester=False),
            SemesterSummaryEntry("2025-HE", "2025-2026", 100.0, is_summer_semester=True),
        ]
        # Regular program excludes summer
        yr_reg = agg.calculate_year_score(academic_year="2025-2026", semesters=sems, program_type=ProgramType.REGULAR)
        assert yr_reg.included_semesters == ["2025-HK1", "2025-HK2"]
        assert yr_reg.excluded_semesters == ["2025-HE"]
        assert yr_reg.year_score == 85.0

        # Special scheme includes all 3 semesters
        yr_sp = agg.calculate_year_score(academic_year="2025-2026", semesters=sems, program_type=ProgramType.SPECIAL_SCHEME)
        assert yr_sp.included_semesters == ["2025-HK1", "2025-HK2", "2025-HE"]
        assert yr_sp.year_score == 90.0

        # Whole-course bonuses (Article 8.10 & 8.11)
        wc_bonus = agg.calculate_whole_course_score(
            semesters=sems,
            program_type=ProgramType.REGULAR,
            is_valedictorian=True,
            has_national_award=True,
            has_any_discipline=False,
            has_any_rule_violation=False,
        )
        assert wc_bonus.base_score == 85.0
        assert wc_bonus.final_score == 100.0  # 85 + 10 + 5 = 100

        wc_disc = agg.calculate_whole_course_score(
            semesters=sems,
            program_type=ProgramType.REGULAR,
            is_valedictorian=True,
            has_national_award=True,
            has_any_discipline=True,
        )
        assert wc_disc.final_score == 85.0  # bonuses blocked by discipline

        # Article 8 semester overrides
        policy = StudentEvaluationPolicy()
        p_rep = policy.apply_semester_policy(92.0, StudentPolicyInput(discipline_level=DisciplineLevel.REPRIMAND))
        assert p_rep.final_rank == DRLRank.KHA.value and p_rep.final_score == 79.0

        p_warn = policy.apply_semester_policy(88.0, StudentPolicyInput(discipline_level=DisciplineLevel.WARNING))
        assert p_warn.final_rank == DRLRank.TRUNG_BINH.value and p_warn.final_score == 64.0

        p_susp = policy.apply_semester_policy(85.0, StudentPolicyInput(discipline_level=DisciplineLevel.SUSPENSION))
        assert p_susp.evaluated is False and p_susp.final_rank == DRLRank.NOT_EVALUATED.value

        p_leave = policy.apply_semester_policy(None, StudentPolicyInput(enrollment_status=EnrollmentStatus.TEMPORARY_LEAVE))
        assert p_leave.evaluated is True and p_leave.final_score == 50.0 and p_leave.final_rank == DRLRank.TRUNG_BINH.value


# =============================================================================
# 4. UNSUPPORTED NON-EVENT CRITERIA
# =============================================================================


class TestUnsupportedCriteriaInEventScoring:
    @pytest.mark.parametrize(
        "non_event_ref",
        [
            "1.1", "1.2", "1.3", "1.4",
            "2.1", "2.2",
            "3.7",
            "4.1", "4.7", "4.8",
            "5.7", "5.8", "5.9", "5.10", "5.11",
            "6.2", "6.3", "6.5", "6.6",
        ],
    )
    def test_semester_profile_and_disciplinary_criteria_are_not_event_scorable(
        self, non_event_ref: str
    ) -> None:
        repo = InMemoryEventRepository([_make_event("e_ne", criterion_ref=non_event_ref)])
        res = calculate_event_score("e_ne", "participant", repository=repo)
        assert res.status == ScoringStatus.NOT_EVENT_SCORABLE.value
        assert res.points is None
        assert res.criterion_id == non_event_ref


# =============================================================================
# 5. INTEGRATION TESTS WITH REAL REPOSITORY & SUBSCRIPTION DB
# =============================================================================


class TestIntegrationWithProjectData:
    def test_real_classification_json_event_1_and_needs_review_event(self) -> None:
        cls_path = PROJECT_ROOT / "outputs" / "classification_events.json"
        if not cls_path.is_file():
            pytest.skip("outputs/classification_events.json not present")

        # Event 1 in outputs/classification_events.json is PREDICTED as 1.6
        res_part = calculateEventScore("1", "participant")
        assert res_part.event_id == "1"
        assert res_part.status == ScoringStatus.SCORED.value
        assert res_part.criterion_id == "1.6"
        assert res_part.group == "C1"
        assert res_part.points == 5.0
        assert res_part.participation_context["scope"] == "EVENT_LEVEL_ESTIMATE"
        assert res_part.participation_context["student_participation_verified"] is False
        assert res_part.source_reference is not None
        assert res_part.source_reference.document == "res/drl2025.pdf"

        # Same event with host role redirects cleanly to 1.7 (+10)
        res_host = calculateEventScore("db_1", "host")
        assert res_host.status == ScoringStatus.SCORED.value
        assert res_host.criterion_id == "1.7"
        assert res_host.points == 10.0

        # Find one real NEEDS_REVIEW event and confirm it is never converted to a score
        raw_events = json.loads(cls_path.read_text(encoding="utf-8"))
        nr_event = next(
            (e for e in raw_events if (e.get("classification") or {}).get("status") == "NEEDS_REVIEW"),
            None,
        )
        if nr_event is not None:
            res_nr = calculate_event_score(nr_event["event_id"], "participant")
            assert res_nr.status == ScoringStatus.NEEDS_REVIEW.value
            assert res_nr.points is None

    def test_default_repository_with_temp_sqlite_subscription_already_counted(self, tmp_path: Path) -> None:
        db_file = tmp_path / "test_drl.db"
        cls_file = tmp_path / "cls.json"

        conn = sqlite3.connect(db_file)
        conn.executescript(
            """
            CREATE TABLE events (
                event_id INTEGER PRIMARY KEY,
                title TEXT,
                is_cancelled BOOLEAN NOT NULL DEFAULT 0,
                category INTEGER
            );
            CREATE TABLE event_subscription (
                user_id TEXT NOT NULL,
                event_id INTEGER NOT NULL,
                role TEXT,
                status TEXT,
                credit INTEGER,
                PRIMARY KEY (user_id, event_id)
            );
            INSERT INTO events (event_id, title, is_cancelled, category)
            VALUES (10, 'Seminar AI HCMUS', 0, 1);
            INSERT INTO event_subscription (user_id, event_id, role, status, credit)
            VALUES ('sv001', 10, 'participant', 'done', 5);
            """
        )
        conn.commit()
        conn.close()

        cls_file.write_text(
            json.dumps(
                [
                    {
                        "event_id": 10,
                        "post_id": "db_10",
                        "title": "Seminar AI HCMUS",
                        "classification": {
                            "status": "PREDICTED",
                            "predicted_group_id": "C1",
                            "predicted_criterion_ref": "1.9",
                            "predicted_criterion_key": "C1.sinh_hoat_hoc_thuat",
                        },
                    }
                ]
            ),
            encoding="utf-8",
        )

        repo = DefaultEventRepository(classification_json_path=cls_file, db_path=db_file)
        scorer = RuleBasedEventScorer(repository=repo)

        # Without user_id: event-level estimate scores +5
        r_ev = scorer.calculate_event_score(10, "participant")
        assert r_ev.status == ScoringStatus.SCORED.value
        assert r_ev.points == 5.0
        assert r_ev.participation_context["scope"] == "EVENT_LEVEL_ESTIMATE"

        # With user_id whose subscription already has credit=5: returns ALREADY_COUNTED
        r_user = scorer.calculate_event_score(10, "participant", user_id="sv001")
        assert r_user.status == ScoringStatus.ALREADY_COUNTED.value
        assert r_user.points is None
        assert r_user.participation_context["scope"] == "STUDENT_SUBSCRIPTION"
        assert r_user.participation_context["student_participation_verified"] is True

    def test_app_http_scoring_endpoints(self) -> None:
        from http.server import ThreadingHTTPServer
        import threading
        import urllib.request

        import app as web_app

        # Build lightweight PrototypeService instance without triggering DB/embedder init
        svc = web_app.PrototypeService.__new__(web_app.PrototypeService)
        svc.drl_scoring_rules = load_scoring_rules()
        svc.db_path = PROJECT_ROOT / "drl_database.db"
        svc.dual_batch_events = [
            _make_event("101", criterion_ref="1.6", group_id="C1"),
            _make_event("102", criterion_ref="3.1", group_id="C3", metadata={"activity_level": "university"}),
            _make_event("103", criterion_ref="1.9", group_id="C1", cls_status="NEEDS_REVIEW"),
        ]

        server = ThreadingHTTPServer(("127.0.0.1", 0), web_app.make_handler(svc))
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            # 1. GET /api/scoring/rules
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/scoring/rules", timeout=5) as resp:
                assert resp.status == 200
                rules_data = json.loads(resp.read().decode("utf-8"))
                assert rules_data["rule_version"] == "drl2025-mvp-v1"
                assert rules_data["criteria_count"] == 51
                assert rules_data["group_caps"] == {"C1": 30.0, "C2": 20.0, "C3": 25.0, "C4": 25.0, "C5": 30.0, "P": None}

            # 2. POST /api/scoring/event -> SCORED
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/scoring/event",
                data=json.dumps({"event_id": "102", "role": "participant"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                assert resp.status == 200
                scored_data = json.loads(resp.read().decode("utf-8"))
                assert scored_data["status"] == "SCORED"
                assert scored_data["criterion_id"] == "3.1"
                assert scored_data["points"] == 10.0

            # 3. POST /api/scoring/event -> NEEDS_REVIEW (upstream status)
            req_nr = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/scoring/event",
                data=json.dumps({"event_id": "103", "role": "participant"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req_nr, timeout=5) as resp:
                assert resp.status == 200
                nr_data = json.loads(resp.read().decode("utf-8"))
                assert nr_data["status"] == "NEEDS_REVIEW"
                assert nr_data["points"] is None
        finally:
            server.shutdown()
            server.server_close()
