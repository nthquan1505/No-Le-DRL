"""Structured, provenance-tracked prototype builder for Only-Rubric v3.2.

Builds prototypes strictly from eligible (`event_matchable: true`) criteria and groups,
separated into distinct semantic families so prototype-count imbalance never biases scores:
  - Group stage (`stage="group"`):
      * `group_profile`
  - Criterion positive stage (`stage="criterion"`, `polarity="positive"`):
      * `official_definition`
      * `semantic_profile`
      * `archetype`
      * `verified_anchor`
      * `partial_anchor`
      * `draft_anchor` (only if explicitly present & weighted down)
  - Criterion negative/contrastive stage (`stage="criterion"`, `polarity="negative"`):
      * `exclusion_contrastive` (NEVER mixed into positive candidates!)
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Collection, Dict, List, Optional, Sequence, Set, Tuple

from src.classification.only_rubric.rubric_loader import (
    AnchorRecord,
    CriterionSpec,
    GroupSpec,
    ValidatedRubric,
    filter_anchors_leakage_safe,
    normalize_match_text,
)

PROTOTYPE_SCHEMA_VERSION = "only_rubric_proto_v3.2_r1"

PROTOTYPE_COMPOSITIONS: Tuple[str, ...] = (
    "official_only",
    "official_semantic",
    "multi_prototype",
    "multi_prototype_contrastive",
)


@dataclass(frozen=True)
class RubricPrototype:
    """One semantic prototype entry with full provenance and family tag."""

    prototype_id: str
    stage: str  # "group" | "criterion"
    polarity: str  # "positive" | "negative"
    family: str  # group_profile | official_definition | semantic_profile | archetype | verified_anchor | partial_anchor | draft_anchor | exclusion_contrastive
    group_ref: str
    criterion_ref: Optional[str]
    text: str
    provenance_source: str
    verification_status: str
    source_event_family_id: Optional[str] = None
    created_from_split: Optional[str] = None
    anchor_id: Optional[str] = None


@dataclass(frozen=True)
class PrototypeBank:
    """Immutable collection of built prototypes plus deduplication & leakage stats."""

    schema_version: str
    composition: str
    rubric_version: str
    rubric_sha256: str
    anchor_bank_sha256: Optional[str]
    filter_fingerprint: str
    prototypes: Tuple[RubricPrototype, ...]
    deduplicated_count: int
    near_duplicate_removed_count: int
    leakage_filtered_count: int
    counts_by_family: Dict[str, int]
    counts_by_criterion: Dict[str, int]
    negative_counts_by_criterion: Dict[str, int]

    @property
    def group_prototypes(self) -> List[RubricPrototype]:
        return [p for p in self.prototypes if p.stage == "group" and p.polarity == "positive"]

    @property
    def positive_criterion_prototypes(self) -> List[RubricPrototype]:
        return [p for p in self.prototypes if p.stage == "criterion" and p.polarity == "positive"]

    @property
    def negative_criterion_prototypes(self) -> List[RubricPrototype]:
        return [p for p in self.prototypes if p.stage == "criterion" and p.polarity == "negative"]


def _jaccard_tokens(a: str, b: str) -> float:
    sa = set(a.split())
    sb = set(b.split())
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / float(len(sa | sb))


def _build_group_profile_text(group: GroupSpec, eligible_specs: Sequence[CriterionSpec]) -> str:
    parts: List[str] = [f"Nhóm {group.group_ref}: {group.official_name}."]
    if group.group_semantic_summary:
        parts.append(group.group_semantic_summary)
    elif eligible_specs:
        names = "; ".join(spec.official_name for spec in eligible_specs)
        parts.append(f"Bao gồm các hoạt động: {names}.")
    return " ".join(p.strip() for p in parts if p and p.strip())


def _build_official_definition_text(spec: CriterionSpec) -> str:
    parts: List[str] = [f"Tiêu chí {spec.ref} (Nhóm {spec.group_ref}): {spec.official_name}."]
    if spec.official_text and spec.official_text != spec.official_name:
        parts.append(spec.official_text)
    if spec.plain_language_summary:
        parts.append(f"Tóm tắt: {spec.plain_language_summary}")
    return " ".join(p.strip() for p in parts if p and p.strip())


def _build_semantic_profile_text(spec: CriterionSpec) -> Optional[str]:
    parts: List[str] = []
    if spec.semantic_description:
        parts.append(spec.semantic_description)
    if spec.positive_scope:
        parts.append("Phạm vi hoạt động: " + "; ".join(spec.positive_scope) + ".")
    if spec.inclusion_rules:
        parts.append("Quy tắc nhận diện: " + "; ".join(spec.inclusion_rules) + ".")
    if not parts:
        return None
    return f"Tiêu chí {spec.ref}: " + " ".join(parts)


def _build_archetype_text(spec: CriterionSpec, arch: Dict[str, Any]) -> str:
    fields: List[str] = []
    if arch.get("name"):
        fields.append(f"Loại hoạt động: {arch['name']}")
    if arch.get("core_purpose"):
        fields.append(f"Mục đích chính: {arch['core_purpose']}")
    if arch.get("main_activity"):
        fields.append(f"Hoạt động chính: {arch['main_activity']}")
    if arch.get("typical_organizer"):
        fields.append(f"Đơn vị tổ chức: {arch['typical_organizer']}")
    if arch.get("target_participants"):
        fields.append(f"Đối tượng: {arch['target_participants']}")
    if arch.get("distinguishing_evidence"):
        fields.append(f"Dấu hiệu nhận diện: {arch['distinguishing_evidence']}")
    return f"Tiêu chí {spec.ref}: " + ". ".join(fields) + "."


class RubricPrototypeBuilder:
    """Constructs structured, deduplicated, leakage-safe prototypes from `ValidatedRubric`."""

    def __init__(
        self,
        *,
        composition: str = "multi_prototype_contrastive",
        max_anchors_per_criterion: Optional[int] = 12,
        near_dup_jaccard_threshold: float = 0.88,
        include_exclusion_rules_as_contrastive: bool = True,
    ) -> None:
        if composition not in PROTOTYPE_COMPOSITIONS:
            raise ValueError(
                f"Invalid prototype composition {composition!r}. Expected one of {PROTOTYPE_COMPOSITIONS}."
            )
        self.composition = composition
        self.max_anchors_per_criterion = max_anchors_per_criterion
        self.near_dup_jaccard_threshold = float(near_dup_jaccard_threshold)
        self.include_exclusion_rules_as_contrastive = bool(include_exclusion_rules_as_contrastive)

    def build(
        self,
        rubric: ValidatedRubric,
        *,
        exclude_family_ids: Optional[Collection[str]] = None,
        exclude_splits: Optional[Collection[str]] = None,
        exclude_normalized_texts: Optional[Collection[str]] = None,
        exclude_anchor_ids: Optional[Collection[str]] = None,
        allowed_verification_statuses: Optional[Collection[str]] = None,
    ) -> PrototypeBank:
        """Build a deterministic `PrototypeBank` strictly for eligible (`event_matchable=true`) items."""
        filter_payload = {
            "composition": self.composition,
            "max_anchors_per_criterion": self.max_anchors_per_criterion,
            "near_dup_jaccard_threshold": self.near_dup_jaccard_threshold,
            "include_exclusion_rules_as_contrastive": self.include_exclusion_rules_as_contrastive,
            "exclude_family_ids": sorted({str(x).strip() for x in (exclude_family_ids or ()) if str(x).strip()}),
            "exclude_splits": sorted({str(x).strip() for x in (exclude_splits or ()) if str(x).strip()}),
            "exclude_normalized_texts": sorted(
                {normalize_match_text(x) for x in (exclude_normalized_texts or ()) if normalize_match_text(x)}
            ),
            "exclude_anchor_ids": sorted({str(x).strip() for x in (exclude_anchor_ids or ()) if str(x).strip()}),
            "allowed_verification_statuses": sorted(
                {str(x).strip().upper() for x in (allowed_verification_statuses or ())}
            )
            if allowed_verification_statuses is not None
            else None,
        }
        filter_fp = hashlib.sha256(
            json.dumps(filter_payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:16]

        prototypes: List[RubricPrototype] = []
        dedup_count = 0
        near_dup_count = 0

        # 1. Group prototypes (ONLY for dynamically eligible groups)
        for gref in rubric.eligible_groups:
            group = rubric.groups[gref]
            child_specs = [rubric.eligible_criteria[r] for r in rubric.group_to_eligible_criteria[gref]]
            gtext = _build_group_profile_text(group, child_specs)
            prototypes.append(
                RubricPrototype(
                    prototype_id=f"GRP_{gref}_PROFILE",
                    stage="group",
                    polarity="positive",
                    family="group_profile",
                    group_ref=gref,
                    criterion_ref=None,
                    text=gtext,
                    provenance_source=f"rubric:{rubric.version}:groups.{gref}",
                    verification_status="POLICY_NORMATIVE",
                )
            )

        # 2. Filter anchors cleanly against leakage constraints
        kept_anchors, removed_anchors = filter_anchors_leakage_safe(
            rubric.anchors,
            exclude_family_ids=exclude_family_ids,
            exclude_splits=exclude_splits,
            exclude_normalized_texts=exclude_normalized_texts,
            exclude_anchor_ids=exclude_anchor_ids,
            allowed_verification_statuses=allowed_verification_statuses,
        )
        anchors_by_crit: Dict[str, List[AnchorRecord]] = {}
        for anc in kept_anchors:
            anchors_by_crit.setdefault(anc.criterion_ref, []).append(anc)

        use_semantic = self.composition in ("official_semantic", "multi_prototype", "multi_prototype_contrastive")
        use_multi = self.composition in ("multi_prototype", "multi_prototype_contrastive")
        use_contrastive = self.composition == "multi_prototype_contrastive"

        # 3. Criterion prototypes strictly for event_matchable=true criteria
        for ref in sorted(rubric.eligible_criteria.keys()):
            spec = rubric.eligible_criteria[ref]
            safe_ref = ref.replace(".", "_")

            # 3a. Official definition (always included)
            prototypes.append(
                RubricPrototype(
                    prototype_id=f"CRIT_{safe_ref}_OFFICIAL_DEF",
                    stage="criterion",
                    polarity="positive",
                    family="official_definition",
                    group_ref=spec.group_ref,
                    criterion_ref=ref,
                    text=_build_official_definition_text(spec),
                    provenance_source=f"rubric:{rubric.version}:criteria.{ref}.official",
                    verification_status="POLICY_PDF",
                )
            )

            # 3b. Semantic profile
            if use_semantic:
                sem_text = _build_semantic_profile_text(spec)
                if sem_text:
                    prototypes.append(
                        RubricPrototype(
                            prototype_id=f"CRIT_{safe_ref}_SEMANTIC_PROFILE",
                            stage="criterion",
                            polarity="positive",
                            family="semantic_profile",
                            group_ref=spec.group_ref,
                            criterion_ref=ref,
                            text=sem_text,
                            provenance_source=f"rubric:{rubric.version}:criteria.{ref}.semantic",
                            verification_status="RUBRIC_CURATED",
                        )
                    )

            # 3c. Archetypes + deduplicated positive anchors
            if use_multi:
                for a_idx, arch in enumerate(spec.archetypes):
                    a_text = _build_archetype_text(spec, arch)
                    prototypes.append(
                        RubricPrototype(
                            prototype_id=f"CRIT_{safe_ref}_ARCH_{a_idx:02d}",
                            stage="criterion",
                            polarity="positive",
                            family="archetype",
                            group_ref=spec.group_ref,
                            criterion_ref=ref,
                            text=a_text,
                            provenance_source=f"rubric:{rubric.version}:criteria.{ref}.archetype.{a_idx}",
                            verification_status="RUBRIC_ARCHETYPE",
                        )
                    )

                crit_anchors = [a for a in anchors_by_crit.get(ref, []) if not a.is_negative]
                # Deterministic ordering: policy/verified first, then partial, then draft; stable by anchor_id
                tier_order = {"verified_anchor": 0, "partial_anchor": 1, "draft_anchor": 2}
                crit_anchors.sort(key=lambda a: (tier_order.get(a.quality_tier, 9), a.anchor_id))

                seen_norm: List[str] = []
                accepted_for_crit = 0
                for anc in crit_anchors:
                    nt = normalize_match_text(anc.anchor_text)
                    if not nt:
                        continue
                    if nt in seen_norm:
                        dedup_count += 1
                        continue
                    if any(_jaccard_tokens(nt, prev) >= self.near_dup_jaccard_threshold for prev in seen_norm):
                        near_dup_count += 1
                        continue
                    if self.max_anchors_per_criterion is not None and accepted_for_crit >= self.max_anchors_per_criterion:
                        break
                    seen_norm.append(nt)
                    accepted_for_crit += 1
                    prototypes.append(
                        RubricPrototype(
                            prototype_id=f"CRIT_{safe_ref}_ANC_{anc.anchor_id}",
                            stage="criterion",
                            polarity="positive",
                            family=anc.quality_tier,
                            group_ref=spec.group_ref,
                            criterion_ref=ref,
                            text=anc.anchor_text,
                            provenance_source=f"anchor_bank:{anc.source_file or 'rubric'}:{anc.anchor_id}",
                            verification_status=anc.identity_verification_status,
                            source_event_family_id=anc.source_event_family_id,
                            created_from_split=anc.created_from_split,
                            anchor_id=anc.anchor_id,
                        )
                    )

            # 3d. Negative / contrastive evidence (strictly polarity="negative")
            if use_contrastive:
                seen_neg: Set[str] = set()
                neg_idx = 0
                # From anchor bank exclusion examples
                for anc in anchors_by_crit.get(ref, []):
                    if not anc.is_negative:
                        continue
                    nt = normalize_match_text(anc.anchor_text)
                    if not nt or nt in seen_neg:
                        continue
                    seen_neg.add(nt)
                    prototypes.append(
                        RubricPrototype(
                            prototype_id=f"CRIT_{safe_ref}_NEG_ANC_{anc.anchor_id}",
                            stage="criterion",
                            polarity="negative",
                            family="exclusion_contrastive",
                            group_ref=spec.group_ref,
                            criterion_ref=ref,
                            text=anc.anchor_text,
                            provenance_source=f"anchor_bank:{anc.source_file or 'rubric'}:{anc.anchor_id}",
                            verification_status=anc.identity_verification_status,
                            source_event_family_id=anc.source_event_family_id,
                            created_from_split=anc.created_from_split,
                            anchor_id=anc.anchor_id,
                        )
                    )
                    neg_idx += 1

                # From Rubric contrastive_examples
                for c_ex in spec.contrastive_examples:
                    nt = normalize_match_text(c_ex)
                    if not nt or nt in seen_neg:
                        continue
                    seen_neg.add(nt)
                    prototypes.append(
                        RubricPrototype(
                            prototype_id=f"CRIT_{safe_ref}_NEG_YAML_{neg_idx:02d}",
                            stage="criterion",
                            polarity="negative",
                            family="exclusion_contrastive",
                            group_ref=spec.group_ref,
                            criterion_ref=ref,
                            text=c_ex,
                            provenance_source=f"rubric:{rubric.version}:criteria.{ref}.contrastive",
                            verification_status="RUBRIC_CONTRASTIVE",
                        )
                    )
                    neg_idx += 1

                # From Rubric exclusion_rules (cleanly stripping leading "Không bao gồm" so embedding captures the excluded activity topic)
                if self.include_exclusion_rules_as_contrastive:
                    for ex_rule in spec.exclusion_rules:
                        cleaned = ex_rule.strip()
                        for prefix in (
                            "Không bao gồm ",
                            "Không tính ",
                            "Không áp dụng cho ",
                            "Không thuộc mục này: ",
                        ):
                            if cleaned.startswith(prefix):
                                cleaned = cleaned[len(prefix) :].strip()
                                break
                        nt = normalize_match_text(cleaned)
                        if not nt or nt in seen_neg or len(nt) < 12:
                            continue
                        seen_neg.add(nt)
                        prototypes.append(
                            RubricPrototype(
                                prototype_id=f"CRIT_{safe_ref}_NEG_EXCL_{neg_idx:02d}",
                                stage="criterion",
                                polarity="negative",
                                family="exclusion_contrastive",
                                group_ref=spec.group_ref,
                                criterion_ref=ref,
                                text=cleaned,
                                provenance_source=f"rubric:{rubric.version}:criteria.{ref}.exclusion_rule",
                                verification_status="POLICY_EXCLUSION",
                            )
                        )
                        neg_idx += 1

        counts_by_family: Dict[str, int] = {}
        counts_by_crit: Dict[str, int] = {}
        neg_counts_by_crit: Dict[str, int] = {}
        for p in prototypes:
            counts_by_family[p.family] = counts_by_family.get(p.family, 0) + 1
            if p.criterion_ref is not None:
                if p.polarity == "positive":
                    counts_by_crit[p.criterion_ref] = counts_by_crit.get(p.criterion_ref, 0) + 1
                else:
                    neg_counts_by_crit[p.criterion_ref] = neg_counts_by_crit.get(p.criterion_ref, 0) + 1

        return PrototypeBank(
            schema_version=PROTOTYPE_SCHEMA_VERSION,
            composition=self.composition,
            rubric_version=rubric.version,
            rubric_sha256=rubric.rubric_sha256,
            anchor_bank_sha256=rubric.anchor_bank_sha256,
            filter_fingerprint=filter_fp,
            prototypes=tuple(prototypes),
            deduplicated_count=dedup_count,
            near_duplicate_removed_count=near_dup_count,
            leakage_filtered_count=len(removed_anchors),
            counts_by_family=counts_by_family,
            counts_by_criterion=counts_by_crit,
            negative_counts_by_criterion=neg_counts_by_crit,
        )
