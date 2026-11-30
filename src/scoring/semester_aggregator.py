"""Semester, academic-year, and whole-course DRL aggregation layer.

Strictly separated from `calculate_event_score(event_id, role)`:
- Evaluates semester-scoped, student-profile, and disciplinary criteria
  (1.1-1.4, 2.1-2.2, 3.7, 4.1, 4.7-4.8, 5.7-5.11, 6.2-6.3, 6.5-6.6).
- Enforces deduplication, repeatability (`ONCE_PER_SEMESTER`), 5.1 highest-award-only
  per award content, 5.2 highest-prize-only per competition and 5.1/5.2 exclusivity,
  and 5.11 exclusivity with 5.8-5.10.
- Applies official group caps (`C1=30, C2=20, C3=25, C4=25, C5=30`), unlimited
  deductions (`P`), and `final_total = min(raw_total, 100)`.
- Keeps lower-bound floor disabled by default (matching `res/drl2025.pdf`), with
  an explicit configurable option (`apply_lower_bound_floor`) documented as an assumption.
- Computes academic-year and whole-course averages per Articles 4.5 & 6.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.scoring.models import (
    DisciplineLevel,
    DRLRank,
    EventScoreResult,
    ProgramType,
    ScoringStatus,
    SemesterCriterionRecord,
    SemesterRecordInput,
    SemesterScoreResult,
    SemesterSummaryEntry,
    SourceReference,
    WholeCourseScoreResult,
    YearScoreResult,
)
from src.scoring.rule_loader import ScoringRuleCatalog, load_scoring_rules
from src.scoring.student_policy import classify_drl_rank

POSITIVE_GROUPS: Tuple[str, ...] = ("C1", "C2", "C3", "C4", "C5")


class SemesterAggregator:
    """Deterministic semester, year, and whole-course DRL aggregator."""

    def __init__(self, rules: Optional[ScoringRuleCatalog] = None) -> None:
        self.rules = rules if rules is not None else load_scoring_rules()

    def evaluate_semester_criteria(
        self,
        record: SemesterRecordInput,
    ) -> List[SemesterCriterionRecord]:
        """Evaluate non-event semester, student-profile, and disciplinary criteria."""
        items: List[SemesterCriterionRecord] = []
        sem = record.semester_id

        def add_item(cid: str, pts: float, reason: str, *, suffix: str = "") -> None:
            spec = self.rules.get_criterion(cid)
            assert spec is not None
            dkey = f"semester:{sem}|criterion:{cid}" + (f"|{suffix}" if suffix else "")
            items.append(
                SemesterCriterionRecord(
                    criterion_id=cid,
                    group=str(spec["group"]),
                    points=float(pts),
                    unit=str(spec.get("unit") or "PER_SEMESTER"),
                    status=ScoringStatus.SCORED.value,
                    deduplication_key=dkey,
                    source_reference=self.rules.get_source_reference(cid),
                    reason=reason,
                )
            )

        # --- C1 semester criteria ---
        if record.no_academic_violation is True:
            add_item("1.1", 15, "No violation of academic/examination regulations.")

        if record.semester_gpa is not None:
            gpa = float(record.semester_gpa)
            gpa_pts = self._score_gpa_1_2(gpa)
            if gpa_pts > 0:
                add_item("1.2", gpa_pts, f"Semester GPA={gpa:.2f} matched band (+{gpa_pts:g}).")

        if record.maintained_excellent_classification is True:
            add_item("1.3", 5, "Maintained Excellent academic classification vs previous semester.")

        if record.gpa_delta is not None:
            delta = float(record.gpa_delta)
            delta_pts = self._score_gpa_delta_1_4(delta)
            if delta_pts > 0:
                add_item("1.4", delta_pts, f"GPA improvement={delta:.2f} matched band (+{delta_pts:g}).")

        # --- C2 semester criteria ---
        if record.no_university_rule_violation is True:
            add_item("2.1", 15, "No violation of university regulations (excluding 1.1).")

        if record.evaluated_courses_ratio is not None:
            ratio = float(record.evaluated_courses_ratio)
            # Regulation strictly requires MORE THAN 50% (> 0.5), NOT >= 0.5
            if ratio > 0.5:
                if not record.is_final_year or record.completed_program_evaluation is True:
                    add_item(
                        "2.2",
                        5,
                        f"Evaluated {ratio * 100:.2f}% (> 50%) of registered courses"
                        + (" and completed final-year program evaluation." if record.is_final_year else "."),
                    )

        # --- C3 semester criterion ---
        if record.no_social_evils_violation is True:
            add_item("3.7", 10, "No violation or concealment of social evils.")

        # --- C4 semester criteria ---
        if record.no_law_violation is True:
            add_item("4.1", 10, "No violation of the law.")

        if record.class_exec_duties_completed is True:
            add_item("4.7", 10, "Class executive committee member completed duties or better.")

        if record.union_or_party_classification_met is True:
            add_item("4.8", 10, "Achieved excellent Union member or good Party member classification.")

        # --- C5 student-profile criteria ---
        if record.has_hardship_scholarship_or_council_rec is True:
            add_item("5.7", 10, "Qualifying hardship scholarship or faculty-council recommendation.")

        has_5_8_to_5_10 = False
        if record.is_orphan_both_parents is True:
            add_item("5.8", 20, "Orphan of both parents.")
            has_5_8_to_5_10 = True
        if record.is_disabled_student is True:
            add_item("5.9", 10, "Disabled student with mobility/daily-living difficulties.")
            has_5_8_to_5_10 = True
        if record.is_poor_or_near_poor is True:
            add_item("5.10", 10, "Poor or near-poor household under MOET policy.")
            has_5_8_to_5_10 = True
        if record.has_tuition_exemption is True and not has_5_8_to_5_10:
            add_item("5.11", 10, "Tuition exemption (excluding cases covered by 5.8-5.10).")

        # --- Group P semester / disciplinary deductions ---
        if record.missing_residence_declaration is True:
            add_item("6.2", -15, "No temporary-residence declaration/confirmation as required.")

        if record.failed_official_duty_occurrences > 0:
            for idx in range(1, int(record.failed_official_duty_occurrences) + 1):
                add_item(
                    "6.3",
                    -5,
                    f"Failed duties as class/Union/Association official (occurrence #{idx}).",
                    suffix=f"occ:{idx}",
                )

        if record.discipline_level == DisciplineLevel.REPRIMAND:
            add_item("6.5", -10, "Reprimand disciplinary decision in evaluated semester.")
        elif record.discipline_level == DisciplineLevel.WARNING:
            add_item("6.6", -20, "Warning disciplinary decision in evaluated semester.")

        return items

    @staticmethod
    def _score_gpa_1_2(gpa: float) -> float:
        if gpa < 5.0 or gpa > 10.0:
            return 0.0
        if gpa < 6.5:
            return 5.0
        if gpa < 8.0:
            return 7.0
        if gpa < 9.0:
            return 10.0
        return 15.0

    @staticmethod
    def _score_gpa_delta_1_4(delta: float) -> float:
        if delta < 0.1:
            return 0.0
        if delta < 0.2:
            return 2.0
        if delta < 0.4:
            return 4.0
        if delta < 0.6:
            return 6.0
        if delta < 0.8:
            return 8.0
        return 10.0

    def aggregate_semester(
        self,
        *,
        semester_id: str,
        event_results: Sequence[EventScoreResult] = (),
        semester_records: Sequence[SemesterCriterionRecord] = (),
        semester_input: Optional[SemesterRecordInput] = None,
        apply_lower_bound_floor: Optional[bool] = None,
        lower_bound_floor: Optional[float] = None,
        waive_deductions: bool = False,
    ) -> SemesterScoreResult:
        """Aggregate valid event scores + semester-level items into a semester DRL score."""
        evaluated_records: List[SemesterCriterionRecord] = list(semester_records)
        if semester_input is not None:
            evaluated_records.extend(self.evaluate_semester_criteria(semester_input))

        # Normalize all candidate entries into a uniform list for deduplication & exclusivity
        candidates: List[Dict[str, Any]] = []
        excluded: List[Dict[str, Any]] = []

        for ev in event_results:
            if ev.status != ScoringStatus.SCORED.value or ev.points is None or not ev.criterion_id or not ev.group:
                excluded.append(
                    {
                        "source": "event",
                        "event_id": ev.event_id,
                        "criterion_id": ev.criterion_id,
                        "status": ev.status,
                        "exclusion_reason": f"Non-scored event status: {ev.status}",
                    }
                )
                continue
            candidates.append(
                {
                    "source": "event",
                    "event_id": ev.event_id,
                    "criterion_id": ev.criterion_id,
                    "group": ev.group,
                    "points": float(ev.points),
                    "unit": ev.unit,
                    "role": ev.role,
                    "deduplication_key": ev.deduplication_key or f"event:{ev.event_id}|criterion:{ev.criterion_id}",
                    "award_content_id": (ev.metadata_used or {}).get("award_content_id"),
                    "competition_id": (ev.metadata_used or {}).get("competition_id"),
                    "reason": ev.reason,
                }
            )

        for rec in evaluated_records:
            if rec.status != ScoringStatus.SCORED.value:
                excluded.append(
                    {
                        "source": "semester_record",
                        "criterion_id": rec.criterion_id,
                        "status": rec.status,
                        "exclusion_reason": f"Non-scored semester record status: {rec.status}",
                    }
                )
                continue
            candidates.append(
                {
                    "source": "semester_record",
                    "event_id": None,
                    "criterion_id": rec.criterion_id,
                    "group": rec.group,
                    "points": float(rec.points),
                    "unit": rec.unit,
                    "role": None,
                    "deduplication_key": rec.deduplication_key or f"semester:{semester_id}|criterion:{rec.criterion_id}",
                    "award_content_id": (rec.metadata or {}).get("award_content_id"),
                    "competition_id": (rec.metadata or {}).get("competition_id"),
                    "reason": rec.reason,
                }
            )

        # Pass 1: Resolve 5.1 highest-only per award_content_id and 5.2 highest-only + 5.1 exclusivity
        best_5_1_by_content: Dict[str, Tuple[int, float]] = {}
        for idx, item in enumerate(candidates):
            if item["criterion_id"] == "5.1":
                content_key = str(item.get("award_content_id") or item["deduplication_key"])
                prev = best_5_1_by_content.get(content_key)
                if prev is None or item["points"] > prev[1]:
                    best_5_1_by_content[content_key] = (idx, item["points"])

        covered_5_1_contents = set(best_5_1_by_content.keys())

        best_5_2_by_comp: Dict[str, Tuple[int, float]] = {}
        for idx, item in enumerate(candidates):
            if item["criterion_id"] == "5.2":
                content_id = item.get("award_content_id")
                comp_id = item.get("competition_id")
                if (content_id and str(content_id) in covered_5_1_contents) or (
                    comp_id and str(comp_id) in covered_5_1_contents
                ):
                    continue
                comp_key = str(comp_id or content_id or item["deduplication_key"])
                prev = best_5_2_by_comp.get(comp_key)
                if prev is None or item["points"] > prev[1]:
                    best_5_2_by_comp[comp_key] = (idx, item["points"])

        # Track whether 5.8-5.10 is present to enforce 5.11 exclusion
        has_special_5_8_10 = any(c["criterion_id"] in ("5.8", "5.9", "5.10") for c in candidates)

        # Pass 2: Deduplicate & enforce ONCE_PER_SEMESTER / MVP_ONCE_PER_SEMESTER
        seen_dedup_keys: set[str] = set()
        seen_once_per_semester: set[str] = set()
        counted: List[Dict[str, Any]] = []

        for idx, item in enumerate(candidates):
            cid = item["criterion_id"]
            spec = self.rules.get_criterion(cid) or {}
            repeatability = str(spec.get("repeatability") or "")

            # 5.1 highest-only check
            if cid == "5.1":
                content_key = str(item.get("award_content_id") or item["deduplication_key"])
                if best_5_1_by_content.get(content_key, (-1, -1))[0] != idx:
                    excluded.append(
                        {
                            **item,
                            "exclusion_reason": (
                                f"5.1_LOWER_OR_DUPLICATE_AWARD: only highest award form is counted "
                                f"for award_content='{content_key}'."
                            ),
                        }
                    )
                    continue

            # 5.2 exclusivity with 5.1 + highest-prize-only check
            if cid == "5.2":
                content_id = item.get("award_content_id")
                comp_id = item.get("competition_id")
                if (content_id and str(content_id) in covered_5_1_contents) or (
                    comp_id and str(comp_id) in covered_5_1_contents
                ):
                    excluded.append(
                        {
                            **item,
                            "exclusion_reason": "5.2_EXCLUDED_BY_5.1: award content already scored under criterion 5.1.",
                        }
                    )
                    continue
                comp_key = str(comp_id or content_id or item["deduplication_key"])
                if best_5_2_by_comp.get(comp_key, (-1, -1))[0] != idx:
                    excluded.append(
                        {
                            **item,
                            "exclusion_reason": (
                                f"5.2_LOWER_OR_DUPLICATE_PRIZE: only highest prize is counted "
                                f"for competition='{comp_key}'."
                            ),
                        }
                    )
                    continue

            # 5.11 exclusion when 5.8-5.10 applies
            if cid == "5.11" and has_special_5_8_10:
                excluded.append(
                    {
                        **item,
                        "exclusion_reason": "5.11_EXCLUDED_BY_5.8_TO_5.10: tuition exemption excluded when 5.8-5.10 applies.",
                    }
                )
                continue

            # Late-graduation waiver of deductions (Article 8.8, passed explicitly from policy layer)
            if waive_deductions and (item["group"] == "P" or item["points"] < 0):
                excluded.append(
                    {
                        **item,
                        "exclusion_reason": "DEDUCTION_WAIVED_BY_ARTICLE_8_8",
                    }
                )
                continue

            # Semester-scoped repeatability check
            if repeatability in ("ONCE_PER_SEMESTER", "MVP_ONCE_PER_SEMESTER"):
                if cid in seen_once_per_semester:
                    excluded.append(
                        {
                            **item,
                            "exclusion_reason": f"ALREADY_COUNTED_IN_SEMESTER ({repeatability})",
                        }
                    )
                    continue
                seen_once_per_semester.add(cid)

            # General stable deduplication key check
            dkey = str(item["deduplication_key"])
            if dkey in seen_dedup_keys:
                excluded.append(
                    {
                        **item,
                        "exclusion_reason": f"DUPLICATE_DEDUPLICATION_KEY ({dkey})",
                    }
                )
                continue
            seen_dedup_keys.add(dkey)
            counted.append(item)

        # Pass 3: Sum positive groups, apply group caps, sum unlimited deductions, cap total at 100
        group_caps = self.rules.group_caps()
        raw_by_group: Dict[str, float] = {g: 0.0 for g in POSITIVE_GROUPS}
        raw_by_group["P"] = 0.0

        for item in counted:
            grp = item["group"]
            pts = float(item["points"])
            if grp == "P" or pts < 0:
                raw_by_group["P"] += pts
            elif grp in raw_by_group:
                raw_by_group[grp] += pts

        capped_by_group: Dict[str, float] = {}
        for grp in POSITIVE_GROUPS:
            cap = group_caps[grp]
            assert cap is not None
            capped_by_group[grp] = min(raw_by_group[grp], cap)
        capped_by_group["P"] = raw_by_group["P"]  # Deductions are unlimited (Article 4.2f)

        total_positive = sum(capped_by_group[g] for g in POSITIVE_GROUPS)
        total_deductions = raw_by_group["P"]
        raw_total = total_positive + total_deductions

        total_max = float(self.rules.aggregation.get("total_max", 100))
        final_total = min(raw_total, total_max)

        use_floor = (
            bool(apply_lower_bound_floor)
            if apply_lower_bound_floor is not None
            else bool(self.rules.aggregation.get("apply_lower_bound_floor", False))
        )
        floor_val = (
            float(lower_bound_floor)
            if lower_bound_floor is not None
            else float(self.rules.aggregation.get("lower_bound_floor", 0))
        )
        assumptions: List[str] = []
        if use_floor:
            final_total = max(final_total, floor_val)
            assumptions.append(f"lower_bound_floor_assumption={floor_val:g}")

        rank = classify_drl_rank(final_total)

        return SemesterScoreResult(
            semester_id=semester_id,
            raw_by_group=raw_by_group,
            capped_by_group=capped_by_group,
            group_caps=group_caps,
            total_positive=total_positive,
            total_deductions=total_deductions,
            raw_total=raw_total,
            final_total=final_total,
            rank=rank.value,
            rule_version=self.rules.rule_version,
            lower_bound_floor_applied=use_floor,
            lower_bound_floor=floor_val if use_floor else None,
            counted_items=counted,
            excluded_items=excluded,
            assumptions_applied=assumptions,
        )

    def calculate_year_score(
        self,
        *,
        academic_year: str,
        semesters: Sequence[SemesterSummaryEntry],
        program_type: ProgramType = ProgramType.REGULAR,
    ) -> YearScoreResult:
        """Compute academic-year arithmetic mean of evaluated official semesters (Articles 4.5 & 6.2)."""
        included: List[SemesterSummaryEntry] = []
        excluded: List[str] = []

        for sem in semesters:
            if sem.academic_year != academic_year:
                continue
            if not sem.is_evaluated:
                excluded.append(sem.semester_id)
                continue
            if program_type == ProgramType.REGULAR and sem.is_summer_semester:
                excluded.append(sem.semester_id)
                continue
            included.append(sem)

        src_ref = SourceReference(
            document="res/drl2025.pdf",
            section="Article 4.5 & Article 6.2",
            page=119,
            pdf_page=4,
        )
        if not included:
            return YearScoreResult(
                academic_year=academic_year,
                program_type=program_type.value,
                included_semesters=[],
                excluded_semesters=excluded,
                year_score=None,
                rank=DRLRank.NOT_EVALUATED.value,
                source_reference=src_ref,
            )

        mean_score = round(sum(s.score for s in included) / len(included), 4)
        return YearScoreResult(
            academic_year=academic_year,
            program_type=program_type.value,
            included_semesters=[s.semester_id for s in included],
            excluded_semesters=excluded,
            year_score=mean_score,
            rank=classify_drl_rank(mean_score).value,
            source_reference=src_ref,
        )

    def calculate_whole_course_score(
        self,
        *,
        semesters: Sequence[SemesterSummaryEntry],
        program_type: ProgramType = ProgramType.REGULAR,
        is_valedictorian: bool = False,
        has_national_award: bool = False,
        has_any_discipline: bool = False,
        has_any_rule_violation: bool = False,
    ) -> WholeCourseScoreResult:
        """Compute whole-course arithmetic mean (Article 6.3) + Article 8.10-8.11 bonuses."""
        included: List[SemesterSummaryEntry] = []
        excluded: List[str] = []

        for sem in semesters:
            if not sem.is_evaluated:
                excluded.append(sem.semester_id)
                continue
            if program_type == ProgramType.REGULAR and sem.is_summer_semester:
                excluded.append(sem.semester_id)
                continue
            included.append(sem)

        src_ref = SourceReference(
            document="res/drl2025.pdf",
            section="Article 6.3 & Article 8.10-8.11",
            page=119,
            pdf_page=4,
        )
        if not included:
            return WholeCourseScoreResult(
                program_type=program_type.value,
                included_semesters=[],
                excluded_semesters=excluded,
                base_score=None,
                bonuses_applied=[],
                final_score=None,
                rank=DRLRank.NOT_EVALUATED.value,
                source_reference=src_ref,
            )

        base_score = round(sum(s.score for s in included) / len(included), 4)
        bonuses: List[Dict[str, Any]] = []
        total_bonus = 0.0

        overrides_cfg = self.rules.aggregation.get("article8_overrides") or {}
        if is_valedictorian and not has_any_discipline:
            b = float(overrides_cfg.get("valedictorian_whole_course_bonus", 10))
            total_bonus += b
            bonuses.append(
                {
                    "rule": "Article 8.10",
                    "description": "Graduation valedictorian with no disciplinary record",
                    "bonus": b,
                }
            )
        if has_national_award and not has_any_discipline and not has_any_rule_violation:
            b = float(overrides_cfg.get("national_award_whole_course_bonus", 5))
            total_bonus += b
            bonuses.append(
                {
                    "rule": "Article 8.11",
                    "description": "National-level-or-higher competition award with no rule/disciplinary violation",
                    "bonus": b,
                }
            )

        total_max = float(self.rules.aggregation.get("total_max", 100))
        final_score = round(min(base_score + total_bonus, total_max), 4)
        return WholeCourseScoreResult(
            program_type=program_type.value,
            included_semesters=[s.semester_id for s in included],
            excluded_semesters=excluded,
            base_score=base_score,
            bonuses_applied=bonuses,
            final_score=final_score,
            rank=classify_drl_rank(final_score).value,
            source_reference=src_ref,
        )
