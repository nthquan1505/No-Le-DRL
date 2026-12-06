"""Deterministic, rule-based event-level DRL scorer (`calculate_event_score`).

Public contract:
    calculate_event_score(event_id: str | int, role: str, ...) -> EventScoreResult
    calculateEventScore(event_id: str | int, role: str, ...) -> EventScoreResult  # alias

Guarantees:
- Consumes existing stored classification results; NEVER reclassifies events.
- Uses NO LLM, NO embeddings, NO KNN, NO probabilistic inference.
- Respects classification statuses (`PREDICTED`, `NEEDS_REVIEW`, `NO_MATCH`, `SKIPPED_NOT_EVENT`).
- Never infers privileged roles (`ORGANIZER`, `COLLABORATOR`) from event titles.
- Never silently awards 0 or max points when objective metadata is missing (`NEEDS_REVIEW`).
- Never claims a specific student earned points merely from an event's existence.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Collection, Dict, List, Mapping, Optional, Union

from src.scoring.data_resolver import (
    DefaultEventRepository,
    EventRepository,
    ResolvedEventRecord,
)
from src.scoring.models import (
    CanonicalLevel,
    CanonicalRole,
    EventScoreResult,
    ScoringStatus,
)
from src.scoring.rule_loader import ScoringRuleCatalog, load_scoring_rules


def _parse_iso_datetime(value: Any) -> Optional[datetime]:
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


def _coerce_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("true", "yes", "1"):
            return True
        if low in ("false", "no", "0"):
            return False
    return None


def _coerce_float(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


class RuleBasedEventScorer:
    """Deterministic event-level DRL scorer backed by `configs/drl_scoring_rules.yaml`."""

    def __init__(
        self,
        *,
        rules: Optional[ScoringRuleCatalog] = None,
        repository: Optional[EventRepository] = None,
    ) -> None:
        self.rules = rules if rules is not None else load_scoring_rules()
        self.repository = repository if repository is not None else DefaultEventRepository()

    def _lookup_meta(
        self,
        keys: tuple[str, ...],
        record: ResolvedEventRecord,
        metadata_override: Optional[Mapping[str, Any]],
    ) -> Any:
        sources: List[Mapping[str, Any]] = []
        if metadata_override:
            sources.append(metadata_override)
        if record.metadata:
            sources.append(record.metadata)
        if record.event:
            sources.append(record.event)
        if record.classification:
            sources.append(record.classification)
        if record.participation:
            sources.append(record.participation)

        for src in sources:
            for k in keys:
                if k in src and src[k] is not None and src[k] != "":
                    return src[k]
        return None

    def _build_participation_context(
        self,
        record: Optional[ResolvedEventRecord],
        user_id: Optional[str],
    ) -> Dict[str, Any]:
        if user_id is None:
            return {
                "scope": "EVENT_LEVEL_ESTIMATE",
                "student_participation_verified": False,
                "user_id": None,
                "note": (
                    "event_id identifies a general event, not a verified student-event participation "
                    "record. Points represent the event-level rule outcome under completion_default."
                ),
            }
        part = record.participation if record is not None else None
        if part is None:
            return {
                "scope": "EVENT_LEVEL_ESTIMATE",
                "student_participation_verified": False,
                "user_id": str(user_id),
                "subscription_found": False,
                "note": "No event_subscription record found for (user_id, event_id).",
            }
        sub_status = part.get("status")
        return {
            "scope": "STUDENT_SUBSCRIPTION",
            "student_participation_verified": str(sub_status or "").lower() == "done",
            "user_id": str(user_id),
            "subscription_found": True,
            "subscription_status": sub_status,
            "stored_role": part.get("role"),
            "stored_credit": part.get("credit"),
        }

    def _build_deduplication_key(
        self,
        *,
        event_id: str,
        criterion_id: str,
        spec: Dict[str, Any],
        role: Optional[CanonicalRole],
        record: ResolvedEventRecord,
        metadata_override: Optional[Mapping[str, Any]],
        semester_id: Optional[str],
    ) -> str:
        """Build a stable deduplication key (never uses event title alone)."""
        repeatability = str(spec.get("repeatability") or "")
        role_tok = role.value if role is not None else "NONE"

        if repeatability in ("ONCE_PER_SEMESTER", "MVP_ONCE_PER_SEMESTER"):
            sem = semester_id or self._lookup_meta(("semester_id",), record, metadata_override)
            if sem:
                return f"semester:{sem}|criterion:{criterion_id}"
            return f"criterion:{criterion_id}|event:{event_id}"

        if criterion_id == "5.1":
            award_id = self._lookup_meta(("award_content_id", "award_id"), record, metadata_override)
            if award_id:
                return f"award_content:{award_id}|criterion:5.1"
            return f"event:{event_id}|criterion:5.1"

        if criterion_id == "5.2":
            comp_id = self._lookup_meta(("competition_id", "award_content_id"), record, metadata_override)
            if comp_id:
                return f"competition:{comp_id}|criterion:5.2"
            return f"event:{event_id}|criterion:5.2"

        if criterion_id in ("1.5", "3.11"):
            proj_id = self._lookup_meta(("project_id",), record, metadata_override)
            if proj_id:
                return f"project:{proj_id}|criterion:{criterion_id}"
            return f"event:{event_id}|criterion:{criterion_id}|role:{role_tok}"

        if criterion_id in ("5.4", "5.5"):
            paper_id = self._lookup_meta(("paper_id",), record, metadata_override)
            if paper_id:
                return f"paper:{paper_id}|criterion:{criterion_id}"
            return f"event:{event_id}|criterion:{criterion_id}"

        if criterion_id == "5.6":
            award_id = self._lookup_meta(("award_content_id", "award_id"), record, metadata_override)
            if award_id:
                return f"award:{award_id}|criterion:5.6"
            return f"event:{event_id}|criterion:5.6"

        if spec.get("scope") == "EVENT_DEDUCTION":
            return f"event:{event_id}|criterion:{criterion_id}"

        return f"event:{event_id}|criterion:{criterion_id}|role:{role_tok}"

    def calculate_event_score(
        self,
        event_id: Union[str, int],
        role: Optional[str],
        *,
        user_id: Optional[str] = None,
        semester_id: Optional[str] = None,
        metadata_override: Optional[Mapping[str, Any]] = None,
        counted_keys: Optional[Collection[str]] = None,
    ) -> EventScoreResult:
        """Deterministically evaluate the DRL score for a single `(event_id, role)` pair."""
        req_event_id = str(event_id).strip()
        record = self.repository.get_event_record(event_id, user_id=user_id)
        part_ctx = self._build_participation_context(record, user_id)

        # 1. Event existence & cancellation checks
        if record is None:
            return EventScoreResult(
                event_id=req_event_id,
                category=None,
                criterion_id=None,
                group=None,
                role=None,
                raw_role=role,
                points=None,
                unit=None,
                status=ScoringStatus.SKIPPED.value,
                rule_version=self.rules.rule_version,
                reason=f"Event record not found for event_id='{req_event_id}'.",
                participation_context=part_ctx,
            )

        canonical_event_id = record.event_id
        if bool(record.event.get("is_cancelled", False)):
            return EventScoreResult(
                event_id=canonical_event_id,
                category=None,
                criterion_id=None,
                group=None,
                role=None,
                raw_role=role,
                points=None,
                unit=None,
                status=ScoringStatus.SKIPPED.value,
                rule_version=self.rules.rule_version,
                reason="Event is cancelled; scoring skipped.",
                participation_context=part_ctx,
            )

        # 2. Retrieve stored classification (NEVER reclassify!)
        cls = record.classification
        if not cls:
            from database.drl_db_manager import parse_event_category

            db_cat = record.event.get("db_category")
            db_maj, db_sub = parse_event_category(db_cat)
            if db_sub:
                cls = {"status": "PREDICTED", "predicted_criterion_ref": db_sub}
            elif db_maj is not None and 1 <= db_maj <= 5:
                return EventScoreResult(
                    event_id=canonical_event_id,
                    category=f"C{db_maj}",
                    criterion_id=None,
                    group=f"C{db_maj}",
                    role=None,
                    raw_role=role,
                    points=None,
                    unit=None,
                    status=ScoringStatus.NEEDS_REVIEW.value,
                    rule_version=self.rules.rule_version,
                    missing_fields=["classification.predicted_criterion_ref"],
                    reason=(
                        f"Database events.category={db_cat} (group C{db_maj}) only stores the major group; "
                        "no stored criterion-level classification result was found. "
                        "Scoring module does not independently reclassify events."
                    ),
                    participation_context=part_ctx,
                )
            else:
                return EventScoreResult(
                    event_id=canonical_event_id,
                    category=None,
                    criterion_id=None,
                    group=None,
                    role=None,
                    raw_role=role,
                    points=None,
                    unit=None,
                    status=ScoringStatus.NEEDS_REVIEW.value,
                    rule_version=self.rules.rule_version,
                    missing_fields=["classification"],
                    reason=(
                        "No stored classification result exists for this event. "
                        "Scoring module does not independently reclassify events."
                    ),
                    participation_context=part_ctx,
                )

        cls_status = str(cls.get("status") or "").strip().upper()
        raw_category_ref = cls.get("predicted_criterion_ref")
        raw_category_key = cls.get("predicted_criterion_key")
        raw_category_generic = cls.get("category")
        stored_category = (
            str(raw_category_ref).strip()
            if raw_category_ref is not None and str(raw_category_ref).strip()
            else (
                str(raw_category_key).strip()
                if raw_category_key is not None and str(raw_category_key).strip()
                else (
                    str(raw_category_generic).strip()
                    if raw_category_generic is not None and str(raw_category_generic).strip()
                    else None
                )
            )
        )
        stored_group = str(cls.get("predicted_group_id") or "").strip() or None

        # Check classification status policy BEFORE awarding any score
        action = self.rules.classification_status_policy.get(cls_status)
        if action == "NEEDS_REVIEW":
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=self.rules.resolve_category_to_criterion(stored_category),
                group=stored_group,
                role=None,
                raw_role=role,
                points=None,
                unit=None,
                status=ScoringStatus.NEEDS_REVIEW.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                reason=(
                    f"Stored classification status is '{cls_status}'; points must not be "
                    "automatically finalized without human review."
                ),
                participation_context=part_ctx,
            )
        if action == "SKIPPED":
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=None,
                group=stored_group,
                role=None,
                raw_role=role,
                points=None,
                unit=None,
                status=ScoringStatus.SKIPPED.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                reason=(
                    f"Stored classification status is '{cls_status}'; scoring skipped "
                    "(not converted to a zero-point confirmed score)."
                ),
                participation_context=part_ctx,
            )
        if action != "SCORE":
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=None,
                group=stored_group,
                role=None,
                raw_role=role,
                points=None,
                unit=None,
                status=ScoringStatus.NEEDS_REVIEW.value,
                classification_status=cls_status or None,
                rule_version=self.rules.rule_version,
                missing_fields=["classification.status"],
                reason=f"Unrecognized or missing classification status '{cls_status}'.",
                participation_context=part_ctx,
            )

        # 3. Map stored category -> official criterion_id
        base_criterion_id = self.rules.resolve_category_to_criterion(raw_category_ref)
        if base_criterion_id is None:
            base_criterion_id = self.rules.resolve_category_to_criterion(raw_category_key)
        if base_criterion_id is None:
            base_criterion_id = self.rules.resolve_category_to_criterion(raw_category_generic)

        if base_criterion_id is None:
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=None,
                group=stored_group,
                role=None,
                raw_role=role,
                points=None,
                unit=None,
                status=ScoringStatus.NEEDS_REVIEW.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                missing_fields=["criterion_mapping"],
                reason=(
                    f"Stored classification category '{stored_category}' cannot be mapped to "
                    "any official DRL criterion in the rule catalog."
                ),
                participation_context=part_ctx,
            )

        base_spec = self.rules.get_criterion(base_criterion_id)
        assert base_spec is not None
        base_group = str(base_spec["group"])
        base_source_ref = self.rules.get_source_reference(base_criterion_id)

        # 4. Normalize role (controlled vocabulary; NEVER infer privileged roles from title)
        assumptions: List[str] = []
        effective_raw_role = role
        if (effective_raw_role is None or not str(effective_raw_role).strip()) and record.participation:
            sub_role = record.participation.get("role")
            if sub_role is not None and str(sub_role).strip():
                effective_raw_role = str(sub_role)
                assumptions.append("role_resolved_from_participation_record")

        canon_role, role_state = self.rules.normalize_role(effective_raw_role)

        # 5. Reject non-event criteria BEFORE applying event rules
        scope = str(base_spec.get("scope") or "")
        if scope in ("SEMESTER", "STUDENT_PROFILE", "DISCIPLINARY"):
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=base_criterion_id,
                group=base_group,
                role=canon_role.value if canon_role is not None else None,
                raw_role=effective_raw_role,
                points=None,
                unit=str(base_spec.get("unit") or ""),
                status=ScoringStatus.NOT_EVENT_SCORABLE.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                source_reference=base_source_ref,
                reason=(
                    f"Criterion {base_criterion_id} ({base_spec.get('name')}) is scope='{scope}' "
                    "and cannot be calculated from event_id and role alone. "
                    "Use SemesterAggregator / StudentEvaluationPolicy instead."
                ),
                participation_context=part_ctx,
            )

        # 6. Handle unknown or missing role strictly
        if role_state == "UNKNOWN":
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=base_criterion_id,
                group=base_group,
                role=None,
                raw_role=effective_raw_role,
                points=None,
                unit=str(base_spec.get("unit") or ""),
                status=ScoringStatus.NEEDS_REVIEW.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                source_reference=base_source_ref,
                missing_fields=["role"],
                reason=(
                    f"Role '{effective_raw_role}' is not recognized in the controlled role "
                    "normalization table; refusing to guess."
                ),
                participation_context=part_ctx,
            )

        if role_state == "MISSING" and scope != "EVENT_DEDUCTION":
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=base_criterion_id,
                group=base_group,
                role=None,
                raw_role=effective_raw_role,
                points=None,
                unit=str(base_spec.get("unit") or ""),
                status=ScoringStatus.NEEDS_REVIEW.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                source_reference=base_source_ref,
                missing_fields=["role"],
                reason=(
                    f"Role is missing for criterion {base_criterion_id}; refusing to infer "
                    "role from event title or assume a privileged role."
                ),
                participation_context=part_ctx,
            )

        # 7. Resolve (category, role) -> final criterion with non-double-counting policy
        metadata_used: Dict[str, Any] = {}
        if raw_category_key:
            metadata_used["predicted_criterion_key"] = str(raw_category_key)

        resolved_criterion_id = base_criterion_id
        resolved_spec = base_spec

        if bool(base_spec.get("already_role_specific", False)):
            # Category already encodes a role-specific criterion (1.7, 3.14, 4.4):
            # NEVER apply an additional role bonus or redirect.
            if canon_role not in (CanonicalRole.ORGANIZER, CanonicalRole.COLLABORATOR):
                return EventScoreResult(
                    event_id=canonical_event_id,
                    category=stored_category,
                    criterion_id=base_criterion_id,
                    group=base_group,
                    role=canon_role.value if canon_role is not None else None,
                    raw_role=effective_raw_role,
                    points=None,
                    unit=str(base_spec.get("unit") or ""),
                    status=ScoringStatus.NEEDS_REVIEW.value,
                    classification_status=cls_status,
                    rule_version=self.rules.rule_version,
                    source_reference=base_source_ref,
                    missing_fields=["role"],
                    reason=(
                        f"Criterion {base_criterion_id} is role-specific (ORGANIZER or COLLABORATOR), "
                        f"but received role='{canon_role.value if canon_role else None}'."
                    ),
                    participation_context=part_ctx,
                    metadata_used=metadata_used,
                )
            metadata_used["already_role_specific"] = True
        else:
            redirects = base_spec.get("role_redirect") or {}
            if canon_role is not None and canon_role.value in redirects:
                policy = self.rules.non_double_counting_policy
                target_id = str(redirects[canon_role.value])
                target_spec = self.rules.get_criterion(target_id)
                if target_spec is None:
                    return EventScoreResult(
                        event_id=canonical_event_id,
                        category=stored_category,
                        criterion_id=base_criterion_id,
                        group=base_group,
                        role=canon_role.value,
                        raw_role=effective_raw_role,
                        points=None,
                        unit=str(base_spec.get("unit") or ""),
                        status=ScoringStatus.NEEDS_REVIEW.value,
                        classification_status=cls_status,
                        rule_version=self.rules.rule_version,
                        source_reference=base_source_ref,
                        reason=f"Configured role redirect target '{target_id}' not found in rules.",
                        participation_context=part_ctx,
                    )
                resolved_criterion_id = target_id
                resolved_spec = target_spec
                assumptions.append(f"non_double_counting={policy}")
                metadata_used["redirected_from_criterion"] = base_criterion_id
            elif scope != "EVENT_DEDUCTION":
                allowed = base_spec.get("allowed_roles")
                if allowed and canon_role is not None and canon_role.value not in allowed:
                    return EventScoreResult(
                        event_id=canonical_event_id,
                        category=stored_category,
                        criterion_id=base_criterion_id,
                        group=base_group,
                        role=canon_role.value,
                        raw_role=effective_raw_role,
                        points=None,
                        unit=str(base_spec.get("unit") or ""),
                        status=ScoringStatus.NEEDS_REVIEW.value,
                        classification_status=cls_status,
                        rule_version=self.rules.rule_version,
                        source_reference=base_source_ref,
                        reason=(
                            f"Role '{canon_role.value}' is not directly eligible under criterion "
                            f"{base_criterion_id} (allowed: {allowed}) and no role redirect is defined."
                        ),
                        participation_context=part_ctx,
                        metadata_used=metadata_used,
                    )

        resolved_group = str(resolved_spec["group"])
        resolved_unit = str(resolved_spec.get("unit") or "")
        resolved_repeat = str(resolved_spec.get("repeatability") or "")
        resolved_source_ref = self.rules.get_source_reference(resolved_criterion_id)

        # 8. Build stable deduplication key and check ALREADY_COUNTED
        dedup_key = self._build_deduplication_key(
            event_id=canonical_event_id,
            criterion_id=resolved_criterion_id,
            spec=resolved_spec,
            role=canon_role,
            record=record,
            metadata_override=metadata_override,
            semester_id=semester_id,
        )

        already_in_counted = counted_keys is not None and dedup_key in counted_keys
        already_in_subscription = (
            user_id is not None
            and record.participation is not None
            and record.participation.get("credit") is not None
        )
        if already_in_counted or already_in_subscription:
            return EventScoreResult(
                event_id=canonical_event_id,
                category=stored_category,
                criterion_id=resolved_criterion_id,
                group=resolved_group,
                role=canon_role.value if canon_role is not None else None,
                raw_role=effective_raw_role,
                points=None,
                unit=resolved_unit,
                status=ScoringStatus.ALREADY_COUNTED.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                source_reference=resolved_source_ref,
                reason=(
                    f"Duplicate scoring prevented: deduplication_key='{dedup_key}' "
                    "was already counted."
                ),
                deduplication_key=dedup_key,
                repeatability=resolved_repeat,
                participation_context=part_ctx,
                metadata_used=metadata_used,
            )

        # 9. Apply deterministic point rule
        point_rule = str(resolved_spec.get("point_rule") or "")
        if scope == "EVENT":
            assumptions.insert(0, f"completion_default={self.rules.completion_default}")

        return self._evaluate_point_rule(
            point_rule=point_rule,
            event_id=canonical_event_id,
            stored_category=stored_category,
            criterion_id=resolved_criterion_id,
            spec=resolved_spec,
            group=resolved_group,
            unit=resolved_unit,
            repeatability=resolved_repeat,
            source_ref=resolved_source_ref,
            role=canon_role,
            raw_role=effective_raw_role,
            cls_status=cls_status,
            dedup_key=dedup_key,
            assumptions=assumptions,
            part_ctx=part_ctx,
            metadata_used=metadata_used,
            record=record,
            metadata_override=metadata_override,
        )

    def _evaluate_point_rule(
        self,
        *,
        point_rule: str,
        event_id: str,
        stored_category: Optional[str],
        criterion_id: str,
        spec: Dict[str, Any],
        group: str,
        unit: str,
        repeatability: str,
        source_ref: Any,
        role: Optional[CanonicalRole],
        raw_role: Optional[str],
        cls_status: str,
        dedup_key: str,
        assumptions: List[str],
        part_ctx: Dict[str, Any],
        metadata_used: Dict[str, Any],
        record: ResolvedEventRecord,
        metadata_override: Optional[Mapping[str, Any]],
    ) -> EventScoreResult:
        role_val = role.value if role is not None else None

        def make_result(
            *,
            status: ScoringStatus,
            points: Optional[float],
            reason: str,
            missing: Optional[List[str]] = None,
        ) -> EventScoreResult:
            return EventScoreResult(
                event_id=event_id,
                category=stored_category,
                criterion_id=criterion_id,
                group=group,
                role=role_val,
                raw_role=raw_role,
                points=points,
                unit=unit,
                status=status.value,
                classification_status=cls_status,
                rule_version=self.rules.rule_version,
                source_reference=source_ref,
                assumptions_applied=list(assumptions),
                missing_fields=list(missing or []),
                reason=reason,
                deduplication_key=dedup_key,
                repeatability=repeatability,
                participation_context=part_ctx,
                metadata_used=dict(metadata_used),
            )

        # --- Rule type 1: fixed ---
        if point_rule == "fixed":
            pts = float(spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched fixed regulation rule for criterion {criterion_id} (+{pts:g} {unit}).",
            )

        # --- Rule type 2: role_variant (1.7) ---
        if point_rule == "role_variant":
            variants = spec.get("role_variants") or {}
            if role_val is None or role_val not in variants:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["role"],
                    reason=f"Criterion {criterion_id} requires role in {sorted(variants.keys())}, got '{role_val}'.",
                )
            pts = float(variants[role_val])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched role-specific rule for criterion {criterion_id} with role={role_val} (+{pts:g} {unit}).",
            )

        # --- Rule type 3: level_variant (3.1) ---
        if point_rule == "level_variant":
            raw_lvl = self._lookup_meta(
                ("activity_level", "competition_level", "organization_level", "level"),
                record,
                metadata_override,
            )
            norm_lvl, lvl_state = self.rules.normalize_level(raw_lvl)
            if lvl_state != "OK" or norm_lvl is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["activity_level"],
                    reason=(
                        f"Criterion {criterion_id} requires objective activity_level "
                        f"(UNIVERSITY_OR_ABOVE vs FACULTY); got '{raw_lvl}'."
                    ),
                )
            bucket = self.rules.level_bucket_for_3_1_or_role(norm_lvl)
            metadata_used["activity_level"] = norm_lvl.value
            metadata_used["level_bucket"] = bucket
            variants = spec.get("level_variants") or {}
            if bucket not in variants:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["activity_level"],
                    reason=(
                        f"Criterion {criterion_id} does not define a point band for "
                        f"level_bucket='{bucket}' (only {sorted(variants.keys())})."
                    ),
                )
            pts = float(variants[bucket])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} at level={bucket} (+{pts:g} {unit}).",
            )

        # --- Rule type 4: role_level_variant (3.14, 4.4) ---
        if point_rule == "role_level_variant":
            raw_lvl = self._lookup_meta(
                ("activity_level", "organization_level", "competition_level", "level"),
                record,
                metadata_override,
            )
            norm_lvl, lvl_state = self.rules.normalize_level(raw_lvl)
            if lvl_state != "OK" or norm_lvl is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["activity_level"],
                    reason=(
                        f"Criterion {criterion_id} requires objective activity_level "
                        f"for role={role_val}; got '{raw_lvl}'."
                    ),
                )
            bucket = self.rules.level_bucket_for_3_1_or_role(norm_lvl)
            metadata_used["activity_level"] = norm_lvl.value
            metadata_used["level_bucket"] = bucket
            table = (spec.get("role_level_variants") or {}).get(role_val or "", {})
            if bucket not in table:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    reason=(
                        f"Regulation criterion {criterion_id} has no defined point value for "
                        f"(role={role_val}, level={bucket}); refusing to guess."
                    ),
                )
            pts = float(table[bucket])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} for (role={role_val}, level={bucket}) (+{pts:g} {unit}).",
            )

        # --- Rule type 5: team_threshold_and_level (3.6) ---
        if point_rule == "team_threshold_and_level":
            raw_teams = self._lookup_meta(
                ("participating_teams_count", "team_count", "num_teams"),
                record,
                metadata_override,
            )
            raw_lvl = self._lookup_meta(
                ("activity_level", "competition_level", "organization_level", "level"),
                record,
                metadata_override,
            )
            missing: List[str] = []
            teams_num = _coerce_float(raw_teams)
            if teams_num is None or teams_num < 0:
                missing.append("participating_teams_count")
            norm_lvl, lvl_state = self.rules.normalize_level(raw_lvl)
            if lvl_state != "OK" or norm_lvl is None:
                missing.append("activity_level")
            if missing:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=missing,
                    reason=f"Criterion {criterion_id} requires objective fields {missing}.",
                )

            assert norm_lvl is not None and teams_num is not None
            teams_int = int(teams_num)
            min_teams = int(spec.get("min_participating_teams", 4))
            req_level = str(spec.get("required_level", "UNIVERSITY_OR_ABOVE"))
            metadata_used["participating_teams_count"] = teams_int
            metadata_used["activity_level"] = norm_lvl.value

            if not self.rules.level_satisfies(norm_lvl, req_level):
                return make_result(
                    status=ScoringStatus.SKIPPED,
                    points=None,
                    reason=(
                        f"Activity level '{norm_lvl.value}' does not satisfy required "
                        f"'{req_level}' for criterion {criterion_id}."
                    ),
                )
            if teams_int < min_teams:
                return make_result(
                    status=ScoringStatus.SKIPPED,
                    points=None,
                    reason=(
                        f"participating_teams_count={teams_int} is below the minimum of "
                        f"{min_teams} participating teams required by criterion {criterion_id}."
                    ),
                )
            pts = float(spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=(
                    f"Matched criterion {criterion_id} (level={norm_lvl.value}, "
                    f"teams={teams_int} >= {min_teams}) (+{pts:g} {unit})."
                ),
            )

        # --- Rule type 6: selection_mode_match (3.12, 3.13) ---
        if point_rule == "selection_mode_match":
            raw_mode = self._lookup_meta(
                ("selection_mode", "delegate_selection_mode", "delegate_type"),
                record,
                metadata_override,
            )
            norm_mode = self.rules.normalize_selection_mode(raw_mode)
            if norm_mode is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["selection_mode"],
                    reason=(
                        f"Criterion {criterion_id} requires objective selection_mode "
                        "(OFFICIAL_SELECTED vs SELF_APPLIED); refusing to guess."
                    ),
                )
            metadata_used["selection_mode"] = norm_mode
            expected = str(spec.get("expected_selection_mode") or "")
            if norm_mode != expected:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    reason=(
                        f"Conflicting selection_mode='{norm_mode}' for criterion {criterion_id} "
                        f"(expected '{expected}'); human review required."
                    ),
                )
            pts = float(spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} with selection_mode={norm_mode} (+{pts:g} {unit}).",
            )

        # --- Rule type 7: duration_variant (4.3) ---
        if point_rule == "duration_variant":
            raw_hours = self._lookup_meta(
                ("volunteer_duration_hours", "actual_working_hours", "duration_hours"),
                record,
                metadata_override,
            )
            hours = _coerce_float(raw_hours)
            raw_bucket = self._lookup_meta(
                ("duration_bucket", "volunteer_duration_bucket"),
                record,
                metadata_override,
            )
            bucket = self.rules.normalize_duration_bucket(raw_bucket)

            if hours is None and bucket is None and self.rules.allow_event_timestamp_duration_fallback:
                start_raw = self._lookup_meta(
                    ("event_start_datetime", "start_datetime"),
                    record,
                    metadata_override,
                )
                end_raw = self._lookup_meta(
                    ("event_end_datetime", "end_datetime"),
                    record,
                    metadata_override,
                )
                s_dt = _parse_iso_datetime(start_raw)
                e_dt = _parse_iso_datetime(end_raw)
                if s_dt is not None and e_dt is not None and e_dt > s_dt:
                    hours = (e_dt - s_dt).total_seconds() / 3600.0
                    assumptions.append("volunteer_duration_inferred_from_event_timestamps")

            if hours is not None:
                if hours <= 0:
                    return make_result(
                        status=ScoringStatus.NEEDS_REVIEW,
                        points=None,
                        missing=["volunteer_duration_hours"],
                        reason=f"Invalid volunteer_duration_hours={hours}; must be > 0.",
                    )
                metadata_used["volunteer_duration_hours"] = round(hours, 4)
                if hours < 24.0:
                    bucket = "BELOW_24H"
                elif hours < 168.0:
                    bucket = "24H_TO_BELOW_1W"
                else:
                    bucket = "ONE_WEEK_OR_MORE"

            if bucket is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["volunteer_duration_hours"],
                    reason=(
                        "Criterion 4.3 requires objective actual volunteer working duration "
                        "(<24h, 24h..<1w, >=1w); refusing to guess."
                    ),
                )

            metadata_used["duration_bucket"] = bucket
            band_spec = (spec.get("duration_bands") or {}).get(bucket)
            if not band_spec:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["volunteer_duration_hours"],
                    reason=f"Unrecognized volunteer duration band '{bucket}'.",
                )
            pts = float(band_spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} for duration_bucket={bucket} (+{pts:g} {unit}).",
            )

        # --- Rule type 8: award_tier_variant (5.1, 5.2) ---
        if point_rule == "award_tier_variant":
            if criterion_id == "5.2":
                covered_by_5_1 = _coerce_bool(
                    self._lookup_meta(("covered_by_5_1",), record, metadata_override)
                )
                if covered_by_5_1 is True:
                    metadata_used["covered_by_5_1"] = True
                    return make_result(
                        status=ScoringStatus.SKIPPED,
                        points=None,
                        reason="Criterion 5.2 does not apply to cases already covered under criterion 5.1.",
                    )

            raw_tier = self._lookup_meta(
                ("award_tier", "prize_tier", "award_form"),
                record,
                metadata_override,
            )
            norm_tier = self.rules.normalize_award_tier(criterion_id, raw_tier)
            if norm_tier is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["award_tier"],
                    reason=(
                        f"Criterion {criterion_id} requires objective award_tier; "
                        f"got '{raw_tier}' (refusing to guess or award highest tier)."
                    ),
                )
            tiers = spec.get("award_tiers") or {}
            if norm_tier not in tiers:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["award_tier"],
                    reason=f"Award tier '{norm_tier}' is not defined for criterion {criterion_id}.",
                )
            metadata_used["award_tier"] = norm_tier
            for id_key in ("award_content_id", "competition_id"):
                val = self._lookup_meta((id_key,), record, metadata_override)
                if val is not None:
                    metadata_used[id_key] = str(val)
            pts = float(tiers[norm_tier])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} with award_tier={norm_tier} (+{pts:g} {unit}).",
            )

        # --- Rule type 9: level_threshold (5.3) ---
        if point_rule == "level_threshold":
            raw_lvl = self._lookup_meta(
                ("activity_level", "competition_level", "organization_level", "level"),
                record,
                metadata_override,
            )
            norm_lvl, lvl_state = self.rules.normalize_level(raw_lvl)
            if lvl_state != "OK" or norm_lvl is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["activity_level"],
                    reason=f"Criterion {criterion_id} requires objective activity_level (>= city level).",
                )
            req_level = str(spec.get("required_level", "CITY_OR_ABOVE"))
            metadata_used["activity_level"] = norm_lvl.value
            if not self.rules.level_satisfies(norm_lvl, req_level):
                return make_result(
                    status=ScoringStatus.SKIPPED,
                    points=None,
                    reason=(
                        f"Activity level '{norm_lvl.value}' does not satisfy required "
                        f"'{req_level}' for criterion {criterion_id}."
                    ),
                )
            pts = float(spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} at level={norm_lvl.value} (+{pts:g} {unit}).",
            )

        # --- Rule type 10: publication_level_match (5.4, 5.5) ---
        if point_rule == "publication_level_match":
            raw_pub = self._lookup_meta(
                ("publication_level", "venue_level"),
                record,
                metadata_override,
            )
            norm_pub = self.rules.normalize_publication_level(raw_pub)
            if norm_pub is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["publication_level"],
                    reason=(
                        f"Criterion {criterion_id} requires objective publication_level "
                        "(INTERNATIONAL vs DOMESTIC_OR_NATIONAL)."
                    ),
                )
            metadata_used["publication_level"] = norm_pub
            expected = str(spec.get("expected_publication_level") or "")
            if norm_pub != expected:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    reason=(
                        f"Conflicting publication_level='{norm_pub}' for criterion {criterion_id} "
                        f"(expected '{expected}'); human review required."
                    ),
                )
            pts = float(spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} with publication_level={norm_pub} (+{pts:g} {unit}).",
            )

        # --- Rule type 11: licensed_org_award (5.6) ---
        if point_rule == "licensed_org_award":
            raw_lic = self._lookup_meta(
                ("awarding_org_licensed_in_vn", "licensed_in_vietnam"),
                record,
                metadata_override,
            )
            licensed = _coerce_bool(raw_lic)
            if licensed is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=["awarding_org_licensed_in_vn"],
                    reason=(
                        "Criterion 5.6 requires objective confirmation that the awarding "
                        "government/NGO/multinational organization is licensed in Vietnam."
                    ),
                )
            metadata_used["awarding_org_licensed_in_vn"] = licensed
            if not licensed:
                return make_result(
                    status=ScoringStatus.SKIPPED,
                    points=None,
                    reason="Awarding organization is not licensed to operate in Vietnam.",
                )
            pts = float(spec["points"])
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Matched criterion {criterion_id} for licensed organization award (+{pts:g} {unit}).",
            )

        # --- Rule type 12: deduction_outcome (6.1, 6.4) ---
        if point_rule == "deduction_outcome":
            req_keys = ("civic_week_outcome", "deduction_outcome") if criterion_id == "6.4" else ("deduction_outcome",)
            raw_outcome = self._lookup_meta(req_keys, record, metadata_override)
            norm_outcome = self.rules.normalize_deduction_outcome(raw_outcome)
            if norm_outcome is None:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=list(spec.get("required_metadata") or ["deduction_outcome"]),
                    reason=(
                        f"Criterion {criterion_id} requires explicit objective compliance outcome; "
                        "refusing to fabricate a deduction from event existence alone."
                    ),
                )
            outcomes = spec.get("outcomes") or {}
            if norm_outcome not in outcomes:
                return make_result(
                    status=ScoringStatus.NEEDS_REVIEW,
                    points=None,
                    missing=list(spec.get("required_metadata") or ["deduction_outcome"]),
                    reason=f"Outcome '{norm_outcome}' is not valid for criterion {criterion_id}.",
                )
            metadata_used["deduction_outcome"] = norm_outcome
            pts = float(outcomes[norm_outcome])
            if pts == 0.0:
                return make_result(
                    status=ScoringStatus.SKIPPED,
                    points=None,
                    reason=f"Criterion {criterion_id} outcome is '{norm_outcome}'; no deduction applied.",
                )
            return make_result(
                status=ScoringStatus.SCORED,
                points=pts,
                reason=f"Applied regulation deduction for criterion {criterion_id} ({norm_outcome}: {pts:g} {unit}).",
            )

        return make_result(
            status=ScoringStatus.NEEDS_REVIEW,
            points=None,
            reason=f"Unsupported point_rule='{point_rule}' for criterion {criterion_id}.",
        )


_DEFAULT_SCORER: Optional[RuleBasedEventScorer] = None


def _get_default_scorer() -> RuleBasedEventScorer:
    global _DEFAULT_SCORER
    if _DEFAULT_SCORER is None:
        _DEFAULT_SCORER = RuleBasedEventScorer()
    return _DEFAULT_SCORER


def calculate_event_score(
    event_id: Union[str, int],
    role: Optional[str],
    *,
    user_id: Optional[str] = None,
    semester_id: Optional[str] = None,
    metadata_override: Optional[Mapping[str, Any]] = None,
    counted_keys: Optional[Collection[str]] = None,
    repository: Optional[EventRepository] = None,
    rules: Optional[ScoringRuleCatalog] = None,
) -> EventScoreResult:
    """Public deterministic event-level DRL scoring entrypoint.

    Signature parity with `calculateEventScore(event_id, role)` from the specification.
    """
    if repository is None and rules is None:
        scorer = _get_default_scorer()
    else:
        scorer = RuleBasedEventScorer(rules=rules, repository=repository)
    return scorer.calculate_event_score(
        event_id=event_id,
        role=role,
        user_id=user_id,
        semester_id=semester_id,
        metadata_override=metadata_override,
        counted_keys=counted_keys,
    )


# Explicit camelCase alias matching the task contract signature
calculateEventScore = calculate_event_score
