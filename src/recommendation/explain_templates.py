"""Layer 1 Vietnamese Template Loader, Deterministic Selector & Validator (P8 EXPLAIN v3.1).

Implements §5.1–§5.3 of ``docs/p8_explain_design.md``:
- Loads ``configs/explain_templates.vi.yaml``
- Selects deterministic variants via ``sha1(f"{event_id}|{code}") % len(variants)``
- Formats numeric facts cleanly in Python before ``str.format(**facts)``
- Validates 100% coverage of ``REQUIRED_CODES``, placeholder consistency across variants,
  zero hardcoded digits ``0-9`` inside template strings, rendered length <= 240 chars,
  and optional ``combos`` placeholder subset rules
- Provides CLI entrypoint: ``python -m src.recommendation.explain_templates --check``
"""

from __future__ import annotations

import argparse
import hashlib
import re
import string
import sys
from pathlib import Path
from typing import Any, Dict, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

import yaml

from configs.model_config import PROJECT_ROOT

DEFAULT_TEMPLATES_PATH: Path = PROJECT_ROOT / "configs" / "explain_templates.vi.yaml"
DEFAULT_MAX_LENGTH: int = 240

_FORMATTER = string.Formatter()
_DIGIT_RE = re.compile(r"\d")
_COMBO_SPLIT_RE = re.compile(r"[|+,]")

REQUIRED_LABEL_KEYS: Dict[str, Tuple[str, ...]] = {
    "components": ("gain", "interest", "fit", "urgency"),
    "dismiss_reasons": (
        "too_far",
        "inconvenient_time",
        "too_busy",
        "low_points",
        "not_interested",
        "deadline_too_close",
    ),
    "actions": ("click", "save", "joined", "dismiss"),
}

REQUIRED_CONNECTOR_KEYS: Tuple[str, ...] = (
    "behavior_suffix",
    "secondary_prefix",
    "secondary_sep",
)

REQUIRED_BANNER_CODES: Tuple[str, ...] = (
    "BANNER.PRIORITY_2",
    "BANNER.PRIORITY_1",
    "BANNER.DECLARED",
    "BANNER.SHIFT_UP.DISMISS",
    "BANNER.SHIFT_DOWN.DISMISS",
    "BANNER.SHIFT_UP.LEARN",
    "BANNER.SHIFT_UP.LEARN_NO_TITLE",
    "BANNER.SHIFT_DOWN.LEARN",
    "BANNER.SHIFT_UP.GENERIC",
    "BANNER.SHIFT_DOWN.GENERIC",
)

REQUIRED_SELECTION_CODES: Tuple[str, ...] = (
    "SEL_MANDATORY",
    "SEL_EXPLORATION.UNSEEN_GROUP",
    "SEL_EXPLORATION.NOVEL_TOPIC",
)

REQUIRED_MATCH_PRIORITY_CODES: Tuple[str, ...] = (
    "MATCH_PRIORITY.GAIN.FILL_SHORTFALL",
    "MATCH_PRIORITY.GAIN.POINTS",
    "MATCH_PRIORITY.INTEREST.MATCH_CHIP",
    "MATCH_PRIORITY.INTEREST.MATCH_LEARNED",
    "MATCH_PRIORITY.INTEREST.MATCH_TEXT",
    "MATCH_PRIORITY.INTEREST.MATCH_SIMILAR_EVENT",
    "MATCH_PRIORITY.INTEREST.MATCH_PROFILE",
    "MATCH_PRIORITY.FIT.ONLINE",
    "MATCH_PRIORITY.FIT.NEARBY",
    "MATCH_PRIORITY.FIT.FREE_TIME",
    "MATCH_PRIORITY.FIT.CONVENIENT",
    "MATCH_PRIORITY.URGENCY.VERY_SOON",
    "MATCH_PRIORITY.URGENCY.UPCOMING",
)

REQUIRED_STRENGTH_CODES: Tuple[str, ...] = (
    "STRENGTH.GAIN.FILL_SHORTFALL",
    "STRENGTH.GAIN.POINTS",
    "STRENGTH.INTEREST.MATCH_CHIP",
    "STRENGTH.INTEREST.MATCH_LEARNED",
    "STRENGTH.INTEREST.MATCH_TEXT",
    "STRENGTH.INTEREST.MATCH_SIMILAR_EVENT",
    "STRENGTH.INTEREST.MATCH_PROFILE",
    "STRENGTH.FIT.ONLINE",
    "STRENGTH.FIT.NEARBY",
    "STRENGTH.FIT.FREE_TIME",
    "STRENGTH.FIT.CONVENIENT",
    "STRENGTH.URGENCY.VERY_SOON",
    "STRENGTH.URGENCY.UPCOMING",
)

REQUIRED_TRADEOFF_CODES: Tuple[str, ...] = (
    "TRADEOFF.GAIN.LOW_POINTS",
    "TRADEOFF.INTEREST.OFF_TOPIC",
    "TRADEOFF.FIT.EXAM_WEEK",
    "TRADEOFF.FIT.LONG_TRAVEL",
    "TRADEOFF.FIT.TIGHT_SLACK",
    "TRADEOFF.FIT.OUTSIDE_PREF",
    "TRADEOFF.FIT.GENERAL",
    "TRADEOFF.URGENCY.FAR_DEADLINE",
)

REQUIRED_WARNING_CODES: Tuple[str, ...] = (
    "WARN_MANDATORY_PENALTY",
    "WARN_DEADLINE_SOON",
    "WARN_GROUP_CAP_REACHED",
    "WARN_GROUP_CAP_NEAR",
    "WARN_EXAM_WEEK",
    "WARN_POINTS_ESTIMATED",
    "WARN_TIGHT_SLACK",
    "WARN_LONG_TRAVEL",
    "WARN_MISSING_DEADLINE",
)

REQUIRED_CLAUSE_CODES: Tuple[str, ...] = (
    REQUIRED_BANNER_CODES
    + REQUIRED_SELECTION_CODES
    + REQUIRED_MATCH_PRIORITY_CODES
    + REQUIRED_STRENGTH_CODES
    + REQUIRED_TRADEOFF_CODES
    + REQUIRED_WARNING_CODES
)

REQUIRED_SECONDARY_CODES: Tuple[str, ...] = (
    "GAIN.FILL_SHORTFALL",
    "GAIN.POINTS",
    "INTEREST.MATCH_CHIP",
    "INTEREST.MATCH_LEARNED",
    "INTEREST.MATCH_TEXT",
    "INTEREST.MATCH_SIMILAR_EVENT",
    "INTEREST.MATCH_PROFILE",
    "FIT.ONLINE",
    "FIT.NEARBY",
    "FIT.FREE_TIME",
    "FIT.CONVENIENT",
    "URGENCY.VERY_SOON",
    "URGENCY.UPCOMING",
)

REQUIRED_WHYNOT_CODES: Tuple[str, ...] = (
    "already_participated",
    "hidden_by_user",
    "expired",
    "audience_mismatch",
    "schedule_conflict",
    "over_budget",
    "too_far",
    "no_credit_gain",
)

REQUIRED_CODES: FrozenSet[str] = frozenset(
    list(REQUIRED_CLAUSE_CODES)
    + [f"secondary.{code}" for code in REQUIRED_SECONDARY_CODES]
    + [f"whynot.{code}" for code in REQUIRED_WHYNOT_CODES]
)

SAMPLE_FACTS: Dict[str, str] = {
    "comp_a": "điểm ĐRL",
    "pct_a": "40",
    "comp_b": "sở thích",
    "pct_b": "25",
    "preset_label": "Cân bằng",
    "component": "sự thuận tiện",
    "from_pct": "20",
    "to_pct": "27",
    "n": "3",
    "dismiss_reason_label": "đường đi xa",
    "action_label": "lưu",
    "example_title": "Workshop kỹ năng mềm HCMUS",
    "criterion_name": "Tuần Sinh hoạt Công dân",
    "penalty_pts": "10",
    "group_id": "C3",
    "points": "5",
    "gap": "8",
    "behavior_suffix": " (theo thói quen gần đây của bạn)",
    "chip_label": "AI & Công nghệ",
    "similar_action": "lưu",
    "similar_title": "Hội thảo AI thực chiến cho sinh viên CNTT",
    "travel": "10",
    "slack": "20",
    "days": "2",
    "deadline_date": "15/04/2026",
    "cap_left": "2",
}


class TemplateValidationError(ValueError):
    """Raised when an explanation template YAML fails validation."""

    def __init__(self, errors: Sequence[str]) -> None:
        self.errors = list(errors)
        super().__init__(
            f"Template validation failed with {len(self.errors)} error(s):\n"
            + "\n".join(f"  - {err}" for err in self.errors)
        )


# -----------------------------------------------------------------------------
# Number Formatting Helpers (§5.1)
# -----------------------------------------------------------------------------


def format_points(value: float | int) -> str:
    """Format DRL points cleanly: ``3.0 -> '3'``, ``2.5 -> '2.5'``."""
    num = round(float(value), 2)
    if abs(num) < 1e-9:
        return "0"
    if abs(num - round(num)) < 1e-6:
        return str(int(round(num)))
    return f"{num:.2f}".rstrip("0").rstrip(".")


def format_percent(weight: float) -> str:
    """Format a normalized weight in ``[0, 1]`` as an integer percent string."""
    return str(int(round(float(weight) * 100.0)))


def format_minutes(value: float | int) -> str:
    """Format a duration in minutes as an integer string."""
    return str(int(round(float(value))))


def format_days(value: float) -> str:
    """Format days remaining until deadline cleanly for ``{days} ngày`` slots.

    Examples: ``0.5 -> '0.5'``, ``2.0 -> '2'``, ``2.5 -> '2.5'``, ``14.3 -> '14'``.
    """
    num = max(0.0, float(value))
    if num == 0.0:
        return "0"
    if num < 1.0:
        rounded = max(0.1, round(num, 1))
        return f"{rounded:.1f}"
    if num < 10.0:
        rounded = round(num, 1)
        if abs(rounded - round(rounded)) < 1e-6:
            return str(int(round(rounded)))
        return f"{rounded:.1f}"
    return str(int(round(num)))


def format_count(value: int | float) -> str:
    """Format an integer count."""
    return str(int(round(float(value))))


# -----------------------------------------------------------------------------
# Placeholder & Digit Inspection Helpers
# -----------------------------------------------------------------------------


def extract_placeholders(template: str) -> Set[str]:
    """Return the set of named ``{placeholder}`` keys in *template*.

    Raises ``ValueError`` for malformed format strings or empty/positional ``{}``.
    """
    fields: Set[str] = set()
    for _, field_name, _, _ in _FORMATTER.parse(template):
        if field_name is not None:
            if field_name == "" or field_name.isdigit():
                raise ValueError(
                    f"Positional or empty placeholder is not allowed in template: {template!r}"
                )
            # Strip attribute / indexing syntax if present, checking base identifier
            base_name = field_name.split(".")[0].split("[")[0]
            if not base_name.isidentifier():
                raise ValueError(
                    f"Invalid placeholder name {field_name!r} in template: {template!r}"
                )
            fields.add(field_name)
    return fields


def has_hardcoded_digits(template: str) -> bool:
    """Return True if *template* contains any digit ``0-9`` outside ``{...}``."""
    for literal_text, _, _, _ in _FORMATTER.parse(template):
        if literal_text and _DIGIT_RE.search(literal_text):
            return True
    return False


# -----------------------------------------------------------------------------
# Deterministic Variant Selection & Rendering
# -----------------------------------------------------------------------------


def select_variant(
    variants: Sequence[str],
    *,
    event_id: Optional[str],
    code: str,
) -> str:
    """Select a variant deterministically using SHA-1.

    Uses ``sha1(f"{event_id}|{code}") % len(variants)`` when *event_id* is
    provided and non-empty, or ``sha1(code) % len(variants)`` otherwise (Banner).
    """
    if not variants:
        raise ValueError(f"No template variants available for code {code!r}")
    if len(variants) == 1:
        return variants[0]
    seed = f"{event_id}|{code}" if event_id else code
    idx = int(hashlib.sha1(seed.encode("utf-8")).hexdigest(), 16) % len(variants)
    return variants[idx]


def _normalize_variants(raw_entry: Any, code: str) -> List[str]:
    if isinstance(raw_entry, str):
        return [raw_entry]
    if isinstance(raw_entry, list) and all(isinstance(v, str) for v in raw_entry):
        return raw_entry
    raise ValueError(f"Template entry {code!r} must be a list of strings (or string).")


def render_clause(
    cfg: Mapping[str, Any],
    code: str,
    facts: Mapping[str, Any],
    *,
    event_id: Optional[str] = None,
) -> str:
    """Render a clause template from ``cfg['clauses'][code]``."""
    clauses = cfg.get("clauses")
    if not isinstance(clauses, Mapping) or code not in clauses:
        raise KeyError(f"Unknown clause template code: {code!r}")
    variants = _normalize_variants(clauses[code], code)
    template = select_variant(variants, event_id=event_id, code=code)
    return template.format(**facts)


def render_secondary(
    cfg: Mapping[str, Any],
    detail_key: str,
    facts: Mapping[str, Any],
    *,
    event_id: Optional[str] = None,
) -> str:
    """Render a secondary fragment from ``cfg['secondary'][detail_key]``."""
    secondary = cfg.get("secondary")
    if not isinstance(secondary, Mapping) or detail_key not in secondary:
        raise KeyError(f"Unknown secondary template code: {detail_key!r}")
    variants = _normalize_variants(secondary[detail_key], f"secondary.{detail_key}")
    template = select_variant(variants, event_id=event_id, code=f"secondary.{detail_key}")
    return template.format(**facts)


def render_combo(
    cfg: Mapping[str, Any],
    combo_key: str,
    facts: Mapping[str, Any],
    *,
    event_id: Optional[str] = None,
) -> Optional[str]:
    """Render an optional Layer 2 combo template if present in ``cfg['combos']``."""
    combos = cfg.get("combos")
    if not isinstance(combos, Mapping) or combo_key not in combos:
        return None
    variants = _normalize_variants(combos[combo_key], f"combos.{combo_key}")
    template = select_variant(variants, event_id=event_id, code=f"combos.{combo_key}")
    return template.format(**facts)


def get_whynot_template(cfg: Mapping[str, Any], code: str) -> Dict[str, str]:
    """Return ``{'label': ..., 'suggestion': ...}`` for a P5 DropReason *code*."""
    whynot = cfg.get("whynot")
    if not isinstance(whynot, Mapping) or code not in whynot:
        raise KeyError(f"Unknown whynot template code: {code!r}")
    entry = whynot[code]
    if not isinstance(entry, Mapping):
        raise ValueError(f"Invalid whynot entry for {code!r}: expected mapping")
    return {
        "label": str(entry["label"]),
        "suggestion": str(entry["suggestion"]),
    }


# -----------------------------------------------------------------------------
# Validator (§5.3 — all 5 rules)
# -----------------------------------------------------------------------------


def _validate_variant_group(
    *,
    section: str,
    code: str,
    raw_variants: Any,
    sample_facts: Mapping[str, str],
    max_length: int,
    errors: List[str],
) -> Optional[Set[str]]:
    """Validate one template code's variant list and return its placeholder set."""
    fq_code = f"{section}.{code}" if section != "clauses" else code

    if not isinstance(raw_variants, list) or not raw_variants:
        errors.append(
            f"[invalid_variants] {fq_code}: must be a non-empty list of template strings."
        )
        return None

    expected_placeholders: Optional[Set[str]] = None

    for idx, variant in enumerate(raw_variants):
        if not isinstance(variant, str) or not variant.strip():
            errors.append(
                f"[empty_variant] {fq_code}[{idx}]: must be a non-empty string."
            )
            continue

        # Parse placeholders
        try:
            placeholders = extract_placeholders(variant)
        except ValueError as exc:
            errors.append(f"[invalid_placeholder] {fq_code}[{idx}]: {exc}")
            continue

        # Rule 2: identical placeholder set across variants of the same code
        if expected_placeholders is None:
            expected_placeholders = placeholders
        elif placeholders != expected_placeholders:
            errors.append(
                f"[placeholder_mismatch] {fq_code}[{idx}]: placeholders {sorted(placeholders)} "
                f"differ from variant 0 {sorted(expected_placeholders)}."
            )

        # Rule 3: zero hardcoded digits 0-9 outside {...}
        if has_hardcoded_digits(variant):
            errors.append(
                f"[hardcoded_digit] {fq_code}[{idx}]: contains hardcoded digit(s) 0-9 in {variant!r}."
            )

        # Rule 4: render with SAMPLE_FACTS and check <= max_length
        try:
            rendered = variant.format(**sample_facts)
        except KeyError as exc:
            errors.append(
                f"[unknown_placeholder] {fq_code}[{idx}]: placeholder {exc} not in SAMPLE_FACTS."
            )
            continue
        except (ValueError, IndexError) as exc:
            errors.append(f"[format_error] {fq_code}[{idx}]: {exc}")
            continue

        if not rendered.strip():
            errors.append(f"[empty_render] {fq_code}[{idx}]: rendered text is empty.")
        elif len(rendered) > max_length:
            errors.append(
                f"[max_length_exceeded] {fq_code}[{idx}]: rendered length {len(rendered)} "
                f"> {max_length} ({rendered!r})."
            )

    return expected_placeholders


def _resolve_combo_constituents(
    combo_key: str,
    clause_placeholders: Mapping[str, Set[str]],
    secondary_placeholders: Mapping[str, Set[str]],
) -> Tuple[Optional[Set[str]], List[str]]:
    """Resolve constituent codes in a combo key and return their union of placeholders."""
    tokens = [
        tok.strip()
        for tok in _COMBO_SPLIT_RE.split(combo_key)
        if tok.strip() and tok.strip().upper() not in {"NONE", "NULL", "-"}
    ]
    if not tokens:
        return None, [f"empty combo key {combo_key!r}"]

    union_fields: Set[str] = set()
    unknown: List[str] = []
    for tok in tokens:
        if tok in clause_placeholders:
            union_fields |= clause_placeholders[tok]
        elif tok in secondary_placeholders:
            union_fields |= secondary_placeholders[tok]
        elif tok.startswith("secondary.") and tok[len("secondary.") :] in secondary_placeholders:
            union_fields |= secondary_placeholders[tok[len("secondary.") :]]
        elif tok.startswith("BONUS.") and tok[len("BONUS.") :] in secondary_placeholders:
            union_fields |= secondary_placeholders[tok[len("BONUS.") :]]
        else:
            unknown.append(tok)

    if unknown:
        return None, unknown
    return union_fields, []


def validate_templates_config(
    cfg: Mapping[str, Any],
    *,
    max_length: int = DEFAULT_MAX_LENGTH,
    sample_facts: Mapping[str, str] = SAMPLE_FACTS,
) -> List[str]:
    """Validate a loaded template config dict against all 5 rules in §5.3.

    Returns a list of error strings (empty list means 100% valid).
    """
    errors: List[str] = []
    if not isinstance(cfg, Mapping):
        return ["[invalid_root] Template config must be a YAML mapping."]

    # Version check
    version = cfg.get("version")
    if not isinstance(version, str) or not version.strip():
        errors.append("[missing_version] Top-level 'version' must be a non-empty string.")

    # Labels & connectors checks (including zero digits)
    labels = cfg.get("labels")
    if not isinstance(labels, Mapping):
        errors.append("[missing_section] Top-level 'labels' mapping is required.")
    else:
        for group_name, req_keys in REQUIRED_LABEL_KEYS.items():
            group_val = labels.get(group_name)
            if not isinstance(group_val, Mapping):
                errors.append(f"[missing_section] 'labels.{group_name}' mapping is required.")
                continue
            for key in req_keys:
                val = group_val.get(key)
                if not isinstance(val, str) or not val.strip():
                    errors.append(
                        f"[missing_label] labels.{group_name}.{key} must be a non-empty string."
                    )
                elif _DIGIT_RE.search(val):
                    errors.append(
                        f"[hardcoded_digit] labels.{group_name}.{key}: contains digit(s) in {val!r}."
                    )

    connectors = cfg.get("connectors")
    if not isinstance(connectors, Mapping):
        errors.append("[missing_section] Top-level 'connectors' mapping is required.")
    else:
        for key in REQUIRED_CONNECTOR_KEYS:
            val = connectors.get(key)
            if not isinstance(val, str) or not val:
                errors.append(
                    f"[missing_connector] connectors.{key} must be a non-empty string."
                )
            elif _DIGIT_RE.search(val):
                errors.append(
                    f"[hardcoded_digit] connectors.{key}: contains digit(s) in {val!r}."
                )

    # Rule 1 + Rules 2-4: clauses
    clause_placeholders: Dict[str, Set[str]] = {}
    clauses = cfg.get("clauses")
    if not isinstance(clauses, Mapping):
        errors.append("[missing_section] Top-level 'clauses' mapping is required.")
    else:
        for req_code in REQUIRED_CLAUSE_CODES:
            if req_code not in clauses:
                errors.append(f"[missing_code] Missing required clause code: {req_code}")
        for code, raw_variants in clauses.items():
            phs = _validate_variant_group(
                section="clauses",
                code=str(code),
                raw_variants=raw_variants,
                sample_facts=sample_facts,
                max_length=max_length,
                errors=errors,
            )
            if phs is not None:
                clause_placeholders[str(code)] = phs

    # Rule 1 + Rules 2-4: secondary
    secondary_placeholders: Dict[str, Set[str]] = {}
    secondary = cfg.get("secondary")
    if not isinstance(secondary, Mapping):
        errors.append("[missing_section] Top-level 'secondary' mapping is required.")
    else:
        for req_code in REQUIRED_SECONDARY_CODES:
            if req_code not in secondary:
                errors.append(
                    f"[missing_code] Missing required secondary code: secondary.{req_code}"
                )
        for code, raw_variants in secondary.items():
            phs = _validate_variant_group(
                section="secondary",
                code=str(code),
                raw_variants=raw_variants,
                sample_facts=sample_facts,
                max_length=max_length,
                errors=errors,
            )
            if phs is not None:
                secondary_placeholders[str(code)] = phs

    # Rule 1 + Rules 3-4: whynot (all 8 P5 DropReason codes)
    whynot = cfg.get("whynot")
    if not isinstance(whynot, Mapping):
        errors.append("[missing_section] Top-level 'whynot' mapping is required.")
    else:
        for req_code in REQUIRED_WHYNOT_CODES:
            if req_code not in whynot:
                errors.append(
                    f"[missing_code] Missing required whynot code: whynot.{req_code}"
                )
        for code, entry in whynot.items():
            if not isinstance(entry, Mapping):
                errors.append(
                    f"[invalid_whynot] whynot.{code}: must be a mapping with 'label' and 'suggestion'."
                )
                continue
            for field_name in ("label", "suggestion"):
                val = entry.get(field_name)
                if not isinstance(val, str) or not val.strip():
                    errors.append(
                        f"[missing_whynot_field] whynot.{code}.{field_name}: must be a non-empty string."
                    )
                    continue
                if has_hardcoded_digits(val):
                    errors.append(
                        f"[hardcoded_digit] whynot.{code}.{field_name}: contains digit(s) in {val!r}."
                    )
                if len(val) > max_length:
                    errors.append(
                        f"[max_length_exceeded] whynot.{code}.{field_name}: length {len(val)} > {max_length}."
                    )

    # Rule 5: Optional combos (empty by default per D-P8-4a)
    if "combos" in cfg and cfg["combos"] is not None:
        combos = cfg["combos"]
        if not isinstance(combos, Mapping):
            errors.append("[invalid_combos] Top-level 'combos' must be a mapping when present.")
        else:
            for combo_key, raw_entry in combos.items():
                key_str = str(combo_key)
                allowed_placeholders, unknown = _resolve_combo_constituents(
                    key_str, clause_placeholders, secondary_placeholders
                )
                if allowed_placeholders is None:
                    errors.append(
                        f"[invalid_combo_key] combos.{key_str}: unknown constituent code(s) {unknown}."
                    )
                    continue

                variants_list = [raw_entry] if isinstance(raw_entry, str) else raw_entry
                combo_phs = _validate_variant_group(
                    section="combos",
                    code=key_str,
                    raw_variants=variants_list,
                    sample_facts=sample_facts,
                    max_length=max_length,
                    errors=errors,
                )
                if combo_phs is not None and not combo_phs.issubset(allowed_placeholders):
                    extra = sorted(combo_phs - allowed_placeholders)
                    errors.append(
                        f"[combo_placeholder_not_subset] combos.{key_str}: placeholder(s) {extra} "
                        f"not in constituent union {sorted(allowed_placeholders)}."
                    )

    return errors


def load_templates_config(
    path: Optional[Path | str] = None,
    *,
    validate: bool = True,
    max_length: int = DEFAULT_MAX_LENGTH,
) -> Dict[str, Any]:
    """Load and optionally validate ``configs/explain_templates.vi.yaml``."""
    resolved = Path(path) if path is not None else DEFAULT_TEMPLATES_PATH
    if not resolved.is_file():
        raise FileNotFoundError(f"Explain templates file not found: {resolved}")

    raw = yaml.safe_load(resolved.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(
            f"Expected YAML mapping in {resolved}, got {type(raw).__name__}"
        )

    if validate:
        errors = validate_templates_config(raw, max_length=max_length)
        if errors:
            raise TemplateValidationError(errors)

    return raw


# -----------------------------------------------------------------------------
# CLI Entrypoint (`python -m src.recommendation.explain_templates --check`)
# -----------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Validate P8 EXPLAIN Vietnamese templates YAML."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Validate the templates YAML file and exit with code 0 (valid) or 1 (invalid).",
    )
    parser.add_argument(
        "--path",
        type=str,
        default=str(DEFAULT_TEMPLATES_PATH),
        help="Path to explain_templates.vi.yaml",
    )
    parser.add_argument(
        "--max-length",
        type=int,
        default=DEFAULT_MAX_LENGTH,
        help="Maximum allowed rendered string length (default: 240).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    if not args.check:
        parser.print_help()
        return 0

    try:
        cfg = load_templates_config(args.path, validate=False)
    except Exception as exc:
        print(f"ERROR loading {args.path}: {exc}", file=sys.stderr)
        return 1

    errors = validate_templates_config(cfg, max_length=args.max_length)
    if errors:
        print(
            f"FAILED: {args.path} has {len(errors)} validation error(s):",
            file=sys.stderr,
        )
        for err in errors:
            print(f"  - {err}", file=sys.stderr)
        return 1

    print(
        f"OK: {args.path} valid "
        f"(version={cfg.get('version')}, "
        f"clauses={len(cfg.get('clauses', {}))}, "
        f"secondary={len(cfg.get('secondary', {}))}, "
        f"whynot={len(cfg.get('whynot', {}))}, "
        f"combos={len(cfg.get('combos') or {})})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
