"""Dynamic Rubric v3.2 loader, schema validator, and provenance-safe anchor loader.

Strictly enforces:
  - Dynamic reading of `event_matchable` (`true`, `false`, `null`/invalid) and eligible groups
    directly from Rubric v3.2 YAML (never hard-codes counts, IDs, or group lists).
  - String preservation for all criterion IDs (`"3.1"` != `"3.10"`).
  - Zero access to Sample retrieval artifacts or database predictions.
  - Fold/family-safe anchor filtering to prevent data leakage during CV and evaluation.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Set, Tuple

import pandas as pd
import yaml


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def normalize_match_text(text: Any) -> str:
    """Unicode NFC + lowercase + punctuation/whitespace normalization for dedup/leakage checks."""
    if text is None:
        return ""
    norm = unicodedata.normalize("NFC", str(text)).lower()
    norm = re.sub(r"[^\w\s]", " ", norm)
    return re.sub(r"\s+", " ", norm).strip()


@dataclass(frozen=True)
class AnchorRecord:
    """One provenance-tracked anchor entry loaded from Rubric YAML or anchor bank CSV."""

    anchor_id: str
    criterion_ref: str
    anchor_text: str
    anchor_type: str
    source_record_id: Optional[str] = None
    source_event_family_id: Optional[str] = None
    source_file: Optional[str] = None
    identity_verification_status: str = "RUBRIC_EMBEDDED"
    created_from_split: str = "rubric_yaml"
    rubric_version: Optional[str] = None

    @property
    def is_negative(self) -> bool:
        low = self.anchor_type.lower()
        return any(tok in low for tok in ("exclusion", "contrast", "negative"))

    @property
    def quality_tier(self) -> str:
        """Distinguish verified anchors from partial/draft/boundary anchors."""
        if self.is_negative:
            return "exclusion_contrastive"
        status = (self.identity_verification_status or "").upper()
        atype = (self.anchor_type or "").lower()
        if "DRAFT" in status or "DRAFT" in atype:
            return "draft_anchor"
        if "PARTIAL" in status or "POTENTIALLY_STRONG" in status or atype == "boundary_example":
            return "partial_anchor"
        return "verified_anchor"


@dataclass(frozen=True)
class GroupSpec:
    """Normalized representation of a Rubric group."""

    group_ref: str
    official_name: str
    official_group_code: Optional[str]
    sign: str
    max_points: Optional[Any]
    group_semantic_summary: str
    tieu_chi_refs: Tuple[str, ...]
    raw: Dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class CriterionSpec:
    """Normalized representation of a single Rubric criterion preserving all v3.2 fields."""

    ref: str
    group_ref: str
    tieu_chi_ref: Optional[str]
    official_name: str
    official_text: str
    plain_language_summary: str
    event_matchable: Optional[bool]
    event_matchable_raw: Any
    event_matchable_status: str  # "true" | "false" | "null" | "invalid"
    semantic_description: str
    positive_scope: Tuple[str, ...]
    inclusion_rules: Tuple[str, ...]
    exclusion_rules: Tuple[str, ...]
    required_conditions: Tuple[str, ...]
    role_conditions: Tuple[str, ...]
    organization_level_conditions: Tuple[str, ...]
    personal_eligibility_conditions: Tuple[str, ...]
    boundary_rules: Tuple[str, ...]
    insufficient_evidence_guidance: Tuple[str, ...]
    archetypes: Tuple[Dict[str, Any], ...]
    positive_anchors: Tuple[str, ...]
    contrastive_examples: Tuple[str, ...]
    uncertainty: Dict[str, Any]
    edge_case: bool
    operational_priority: Optional[str]
    routing_note: Optional[str]
    raw: Dict[str, Any] = field(repr=False)


@dataclass(frozen=True)
class SchemaValidationReport:
    """Audit report from validating a loaded Rubric file."""

    is_valid: bool
    rubric_version: str
    rubric_sha256: str
    total_groups: int
    eligible_groups: Tuple[str, ...]
    total_criteria: int
    matchable_true_count: int
    matchable_false_count: int
    matchable_null_count: int
    matchable_invalid_count: int
    duplicate_refs: Tuple[str, ...]
    invalid_group_mappings: Tuple[str, ...]
    empty_field_warnings: Tuple[str, ...]
    resolved_questions_count: int
    open_questions_count: int
    open_question_ids: Tuple[str, ...]
    errors: Tuple[str, ...]


@dataclass
class ValidatedRubric:
    """Validated, read-only representation of Rubric v3.2 (or compatible v3.x/v2.x schema)."""

    rubric_path: Path
    rubric_sha256: str
    version: str
    meta: Dict[str, Any]
    groups: Dict[str, GroupSpec]
    criteria: Dict[str, CriterionSpec]
    eligible_criteria: Dict[str, CriterionSpec]
    non_matchable_criteria: Dict[str, CriterionSpec]
    unsupported_criteria: Dict[str, CriterionSpec]
    eligible_groups: Tuple[str, ...]
    group_to_eligible_criteria: Dict[str, Tuple[str, ...]]
    open_questions: Tuple[Dict[str, Any], ...]
    resolved_questions: Tuple[Dict[str, Any], ...]
    special_rules: Tuple[Dict[str, Any], ...]
    validation: SchemaValidationReport
    anchors: Tuple[AnchorRecord, ...] = ()
    anchor_bank_path: Optional[Path] = None
    anchor_bank_sha256: Optional[str] = None

    def get_criterion(self, ref: str) -> Optional[CriterionSpec]:
        return self.criteria.get(str(ref).strip())

    def get_group(self, group_ref: str) -> Optional[GroupSpec]:
        return self.groups.get(str(group_ref).strip())

    def get_open_questions_for_criterion(self, ref: str) -> List[Dict[str, Any]]:
        target = str(ref).strip()
        out: List[Dict[str, Any]] = []
        for q in self.open_questions:
            affected = [str(a).strip() for a in (q.get("affected") or [])]
            if target in affected or "ALL" in affected:
                out.append(dict(q))
        return out


def _as_str_tuple(value: Any) -> Tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        s = value.strip()
        return (s,) if s else ()
    if isinstance(value, (list, tuple)):
        items: List[str] = []
        for x in value:
            if x is None:
                continue
            s = str(x).strip()
            if s:
                items.append(s)
        return tuple(items)
    s = str(value).strip()
    return (s,) if s else ()


class RubricV32Loader:
    """Loads and validates Rubric v3.2 YAML + optional provenance-tracked anchor bank CSV."""

    @staticmethod
    def load_from_dict(
        data: Dict[str, Any],
        *,
        rubric_path: Optional[Path] = None,
        rubric_sha256: Optional[str] = None,
        anchor_bank_path: Optional[Path] = None,
        expected_version_substring: Optional[str] = None,
        strict: bool = True,
    ) -> ValidatedRubric:
        """Validate and construct a `ValidatedRubric` from a parsed YAML/JSON mapping."""
        if not isinstance(data, dict):
            raise ValueError(f"Rubric payload must be a dict, got {type(data).__name__}")

        meta = dict(data.get("meta") or {})
        version = str(meta.get("version") or data.get("version") or "unknown").strip()
        if expected_version_substring and expected_version_substring not in version:
            raise ValueError(
                f"Rubric version mismatch: found '{version}', expected substring "
                f"'{expected_version_substring}'."
            )

        if rubric_sha256 is None:
            if rubric_path is not None and rubric_path.exists():
                rubric_sha256 = sha256_file(rubric_path)
            else:
                canonical_bytes = yaml.safe_dump(data, sort_keys=True, allow_unicode=True).encode("utf-8")
                rubric_sha256 = hashlib.sha256(canonical_bytes).hexdigest()

        raw_groups = data.get("groups")
        raw_criteria = data.get("criteria")
        if not isinstance(raw_groups, list) or not isinstance(raw_criteria, list):
            raise ValueError(
                "Rubric v3.2 loader requires list-based 'groups' and 'criteria' schema. "
                "Legacy dict-based rubric.yaml is not silently substituted."
            )

        errors: List[str] = []
        warnings: List[str] = []

        # Parse groups dynamically
        groups: Dict[str, GroupSpec] = {}
        for g in raw_groups:
            if not isinstance(g, dict):
                errors.append(f"Non-dict group entry: {g!r}")
                continue
            gref = str(g.get("group_ref") or "").strip()
            if not gref:
                errors.append(f"Group missing group_ref: {g!r}")
                continue
            if gref in groups:
                errors.append(f"Duplicate group_ref: {gref}")
                continue
            tc_refs = tuple(
                str(tc.get("tieu_chi_ref")).strip()
                for tc in (g.get("tieu_chi") or [])
                if isinstance(tc, dict) and tc.get("tieu_chi_ref") is not None
            )
            groups[gref] = GroupSpec(
                group_ref=gref,
                official_name=str(g.get("official_name") or gref).strip(),
                official_group_code=str(g["official_group_code"]).strip()
                if g.get("official_group_code") is not None
                else None,
                sign=str(g.get("sign") or "positive").strip(),
                max_points=g.get("max_points"),
                group_semantic_summary=str(g.get("group_semantic_summary") or "").strip(),
                tieu_chi_refs=tc_refs,
                raw=dict(g),
            )

        # Parse criteria dynamically, enforcing string refs
        criteria: Dict[str, CriterionSpec] = {}
        eligible_criteria: Dict[str, CriterionSpec] = {}
        non_matchable_criteria: Dict[str, CriterionSpec] = {}
        unsupported_criteria: Dict[str, CriterionSpec] = {}
        duplicate_refs: List[str] = []
        invalid_group_mappings: List[str] = []

        n_true = 0
        n_false = 0
        n_null = 0
        n_invalid = 0

        for idx, c in enumerate(raw_criteria):
            if not isinstance(c, dict):
                errors.append(f"Criterion at index {idx} is not a dict.")
                continue
            raw_ref = c.get("ref")
            if raw_ref is None or str(raw_ref).strip() == "":
                errors.append(f"Criterion at index {idx} missing 'ref'.")
                continue
            # Strictly preserve string IDs (e.g., "3.1" vs "3.10")
            ref = str(raw_ref).strip()
            if ref in criteria:
                duplicate_refs.append(ref)
                errors.append(f"Duplicate criterion ref: '{ref}'")
                continue

            gref = str(c.get("group_ref") or "").strip()
            if gref not in groups:
                invalid_group_mappings.append(f"{ref}->{gref}")
                errors.append(f"Criterion '{ref}' maps to unknown group_ref '{gref}'")

            em_raw = c.get("event_matchable", "__MISSING__")
            if em_raw is True:
                em_val: Optional[bool] = True
                em_status = "true"
                n_true += 1
            elif em_raw is False:
                em_val = False
                em_status = "false"
                n_false += 1
            elif em_raw is None or em_raw == "__MISSING__":
                em_val = None
                em_status = "null"
                n_null += 1
            else:
                em_val = None
                em_status = "invalid"
                n_invalid += 1
                warnings.append(f"Criterion '{ref}' has invalid event_matchable={em_raw!r}")

            official_name = str(c.get("official_name") or "").strip()
            official_text = str(c.get("official_text") or official_name).strip()
            if not official_name and not official_text:
                warnings.append(f"Criterion '{ref}' missing both official_name and official_text")

            archetypes_raw = c.get("archetypes") or []
            archetypes = tuple(dict(a) for a in archetypes_raw if isinstance(a, dict))

            spec = CriterionSpec(
                ref=ref,
                group_ref=gref,
                tieu_chi_ref=str(c["tieu_chi_ref"]).strip() if c.get("tieu_chi_ref") is not None else None,
                official_name=official_name or official_text or ref,
                official_text=official_text or official_name or ref,
                plain_language_summary=str(c.get("plain_language_summary") or "").strip(),
                event_matchable=em_val,
                event_matchable_raw=None if em_raw == "__MISSING__" else em_raw,
                event_matchable_status=em_status,
                semantic_description=str(c.get("semantic_description") or "").strip(),
                positive_scope=_as_str_tuple(c.get("positive_scope")),
                inclusion_rules=_as_str_tuple(c.get("inclusion_rules")),
                exclusion_rules=_as_str_tuple(c.get("exclusion_rules")),
                required_conditions=_as_str_tuple(c.get("required_conditions")),
                role_conditions=_as_str_tuple(c.get("role_conditions")),
                organization_level_conditions=_as_str_tuple(c.get("organization_level_conditions")),
                personal_eligibility_conditions=_as_str_tuple(c.get("personal_eligibility_conditions")),
                boundary_rules=_as_str_tuple(c.get("boundary_rules")),
                insufficient_evidence_guidance=_as_str_tuple(c.get("insufficient_evidence_guidance")),
                archetypes=archetypes,
                positive_anchors=_as_str_tuple(c.get("positive_anchors")),
                contrastive_examples=_as_str_tuple(c.get("contrastive_examples")),
                uncertainty=dict(c.get("uncertainty") or {}) if isinstance(c.get("uncertainty"), dict) else {},
                edge_case=bool(c.get("edge_case", False)),
                operational_priority=str(c["operational_priority"]).strip()
                if c.get("operational_priority") is not None
                else None,
                routing_note=str(c["routing_note"]).strip() if c.get("routing_note") is not None else None,
                raw=dict(c),
            )
            criteria[ref] = spec
            if em_status == "true":
                eligible_criteria[ref] = spec
            elif em_status == "false":
                non_matchable_criteria[ref] = spec
            else:
                unsupported_criteria[ref] = spec

        # Dynamically determine eligible groups (only groups with >=1 event_matchable=true criterion)
        group_to_refs: Dict[str, List[str]] = {}
        for ref, spec in eligible_criteria.items():
            group_to_refs.setdefault(spec.group_ref, []).append(ref)

        eligible_groups = tuple(g for g in groups.keys() if g in group_to_refs)
        group_to_eligible_criteria = {g: tuple(group_to_refs[g]) for g in eligible_groups}

        # Check group semantic summaries for eligible groups
        for g in eligible_groups:
            if not groups[g].group_semantic_summary:
                warnings.append(f"Eligible group '{g}' has empty group_semantic_summary")

        open_questions = tuple(dict(q) for q in (data.get("open_questions") or []) if isinstance(q, dict))
        resolved_questions = tuple(dict(q) for q in (data.get("resolved_questions") or []) if isinstance(q, dict))
        special_rules = tuple(dict(r) for r in (data.get("special_rules") or []) if isinstance(r, dict))

        validation = SchemaValidationReport(
            is_valid=(len(errors) == 0),
            rubric_version=version,
            rubric_sha256=rubric_sha256,
            total_groups=len(groups),
            eligible_groups=eligible_groups,
            total_criteria=len(criteria),
            matchable_true_count=n_true,
            matchable_false_count=n_false,
            matchable_null_count=n_null,
            matchable_invalid_count=n_invalid,
            duplicate_refs=tuple(duplicate_refs),
            invalid_group_mappings=tuple(invalid_group_mappings),
            empty_field_warnings=tuple(warnings),
            resolved_questions_count=len(resolved_questions),
            open_questions_count=len(open_questions),
            open_question_ids=tuple(str(q.get("id") or "") for q in open_questions),
            errors=tuple(errors),
        )

        if strict and not validation.is_valid:
            raise ValueError(f"Rubric schema validation failed: {'; '.join(errors)}")

        # Load provenance-tracked anchor bank if provided; otherwise extract embedded YAML anchors
        anchors: List[AnchorRecord] = []
        ab_sha: Optional[str] = None
        if anchor_bank_path is not None:
            ab_path = Path(anchor_bank_path)
            if not ab_path.exists():
                raise FileNotFoundError(f"Anchor bank CSV not found: {ab_path}")
            ab_sha = sha256_file(ab_path)
            ab_df = pd.read_csv(ab_path, dtype=str).fillna("")
            for row_idx, row in ab_df.iterrows():
                cref = str(row.get("criterion_code", "")).strip()
                text = str(row.get("anchor_text", "")).strip()
                if not cref or not text:
                    continue
                # Enforce: only load positive/contrastive anchors belonging to eligible criteria
                if cref not in eligible_criteria:
                    continue
                anchors.append(
                    AnchorRecord(
                        anchor_id=str(row.get("anchor_id") or f"CSV_ANC_{row_idx}").strip(),
                        criterion_ref=cref,
                        anchor_text=text,
                        anchor_type=str(row.get("anchor_type") or "typical_example").strip(),
                        source_record_id=str(row.get("source_record_id") or "").strip() or None,
                        source_event_family_id=str(row.get("source_event_family_id") or "").strip() or None,
                        source_file=str(row.get("source_file") or ab_path.name).strip() or None,
                        identity_verification_status=str(
                            row.get("identity_verification_status") or "UNSPECIFIED"
                        ).strip(),
                        created_from_split=str(row.get("created_from_split") or "unspecified").strip(),
                        rubric_version=str(row.get("rubric_version") or version).strip(),
                    )
                )
        else:
            # Fallback to positive_anchors and contrastive_examples embedded in Rubric YAML
            for ref, spec in eligible_criteria.items():
                for i, text in enumerate(spec.positive_anchors):
                    anchors.append(
                        AnchorRecord(
                            anchor_id=f"YAML_POS_{ref.replace('.', '_')}_{i:03d}",
                            criterion_ref=ref,
                            anchor_text=text,
                            anchor_type="embedded_positive_anchor",
                            source_file=str(rubric_path.name) if rubric_path else "in_memory",
                            identity_verification_status="RUBRIC_EMBEDDED",
                            created_from_split="rubric_yaml",
                            rubric_version=version,
                        )
                    )
                for i, text in enumerate(spec.contrastive_examples):
                    anchors.append(
                        AnchorRecord(
                            anchor_id=f"YAML_NEG_{ref.replace('.', '_')}_{i:03d}",
                            criterion_ref=ref,
                            anchor_text=text,
                            anchor_type="exclusion_example",
                            source_file=str(rubric_path.name) if rubric_path else "in_memory",
                            identity_verification_status="RUBRIC_EMBEDDED",
                            created_from_split="rubric_yaml",
                            rubric_version=version,
                        )
                    )

        return ValidatedRubric(
            rubric_path=rubric_path or Path("<in-memory>"),
            rubric_sha256=rubric_sha256,
            version=version,
            meta=meta,
            groups=groups,
            criteria=criteria,
            eligible_criteria=eligible_criteria,
            non_matchable_criteria=non_matchable_criteria,
            unsupported_criteria=unsupported_criteria,
            eligible_groups=eligible_groups,
            group_to_eligible_criteria=group_to_eligible_criteria,
            open_questions=open_questions,
            resolved_questions=resolved_questions,
            special_rules=special_rules,
            validation=validation,
            anchors=tuple(anchors),
            anchor_bank_path=Path(anchor_bank_path) if anchor_bank_path else None,
            anchor_bank_sha256=ab_sha,
        )

    @classmethod
    def load(
        cls,
        rubric_path: Path | str,
        *,
        anchor_bank_path: Optional[Path | str] = None,
        expected_version_substring: Optional[str] = None,
        strict: bool = True,
    ) -> ValidatedRubric:
        """Load and validate Rubric v3.2 from disk."""
        path = Path(rubric_path)
        if not path.exists():
            raise FileNotFoundError(f"Rubric YAML file not found: {path}")
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
        sha = sha256_file(path)

        resolved_ab: Optional[Path] = Path(anchor_bank_path) if anchor_bank_path else None
        if resolved_ab is None:
            # Auto-discover sibling anchor bank CSV when loading v3.2 directly
            candidate_ab = path.parent / "anchor_bank_v3_2_train_only.csv"
            if candidate_ab.exists():
                resolved_ab = candidate_ab

        return cls.load_from_dict(
            data,
            rubric_path=path,
            rubric_sha256=sha,
            anchor_bank_path=resolved_ab,
            expected_version_substring=expected_version_substring,
            strict=strict,
        )


def filter_anchors_leakage_safe(
    anchors: Sequence[AnchorRecord] | Tuple[AnchorRecord, ...],
    *,
    exclude_family_ids: Optional[Collection[str]] = None,
    exclude_splits: Optional[Collection[str]] = None,
    exclude_normalized_texts: Optional[Collection[str]] = None,
    exclude_anchor_ids: Optional[Collection[str]] = None,
    allowed_verification_statuses: Optional[Collection[str]] = None,
) -> Tuple[List[AnchorRecord], List[Dict[str, str]]]:
    """Filter anchors to guarantee zero leakage from validation/test/overlapping families."""
    excl_fams: Set[str] = {str(x).strip() for x in (exclude_family_ids or ()) if str(x).strip()}
    excl_splits: Set[str] = {str(x).strip() for x in (exclude_splits or ()) if str(x).strip()}
    excl_texts: Set[str] = {normalize_match_text(x) for x in (exclude_normalized_texts or ()) if normalize_match_text(x)}
    excl_ids: Set[str] = {str(x).strip() for x in (exclude_anchor_ids or ()) if str(x).strip()}
    allowed_vs: Optional[Set[str]] = (
        {str(x).strip().upper() for x in allowed_verification_statuses}
        if allowed_verification_statuses is not None
        else None
    )

    kept: List[AnchorRecord] = []
    removed: List[Dict[str, str]] = []
    for anc in anchors:
        reason: Optional[str] = None
        if anc.anchor_id in excl_ids:
            reason = "excluded_anchor_id"
        elif anc.source_event_family_id and anc.source_event_family_id in excl_fams:
            reason = f"excluded_family:{anc.source_event_family_id}"
        elif anc.created_from_split and anc.created_from_split in excl_splits:
            reason = f"excluded_split:{anc.created_from_split}"
        elif excl_texts and normalize_match_text(anc.anchor_text) in excl_texts:
            reason = "excluded_normalized_text_overlap"
        elif allowed_vs is not None and anc.identity_verification_status.upper() not in allowed_vs:
            reason = f"disallowed_verification_status:{anc.identity_verification_status}"

        if reason is not None:
            removed.append({"anchor_id": anc.anchor_id, "criterion_ref": anc.criterion_ref, "reason": reason})
        else:
            kept.append(anc)
    return kept, removed
