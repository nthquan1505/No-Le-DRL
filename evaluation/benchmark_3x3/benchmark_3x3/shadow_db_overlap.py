"""Evaluation-only overlap audit between scraped DB queries and existing Sample corpus."""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import numpy as np
import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.event_family import (
    _distinctive_tokens,
    _jaccard,
    canonical_edition_stem,
    normalize_title_exact,
)


OVERLAP_CATEGORIES = (
    "EXACT_MATCH",
    "NORMALIZED_MATCH",
    "HIGH_CONFIDENCE_NEAR_DUPLICATE",
    "POSSIBLE_OVERLAP",
    "SAME_SERIES_DIFFERENT_EVENT",
    "NO_DETECTED_OVERLAP",
    "UNKNOWN",
)

_EDITION_MARKER_RE = re.compile(
    r"(?:\b20\d{2}\s*[-–/]\s*20\d{2}\b|\b20\d{2}\b|\blần\s*(?:thứ)?\s*(?:[ivxlcdm]+|\d+)\b|"
    r"\b(?:mùa|season|đợt|kỳ|số|chặng|vòng|khóa)\s*(?:thứ\s*)?(?:[ivxlcdm]+|\d+)\b|"
    r"\btháng\s*\d{1,2}(?:\s*[/\-]\s*\d{2,4})?\b|\bhk\s*[123]\b)",
    re.IGNORECASE,
)


def _extract_edition_markers(text: str) -> Set[str]:
    norm = normalize_title_exact(text)
    return {re.sub(r"\s+", " ", m.group(0)).strip() for m in _EDITION_MARKER_RE.finditer(norm)}


def overlap_category_to_cohort_bucket(category: str) -> str:
    if category == "NO_DETECTED_OVERLAP":
        return "NO_DETECTED_OVERLAP"
    if category in ("EXACT_MATCH", "NORMALIZED_MATCH", "HIGH_CONFIDENCE_NEAR_DUPLICATE"):
        return "EXACT_OR_HIGH_OVERLAP"
    if category == "SAME_SERIES_DIFFERENT_EVENT":
        return "SAME_SERIES_DIFFERENT_EVENT"
    return "UNCERTAIN_OVERLAP"


def run_sample_database_overlap_audit(
    *,
    eligible_cohort_df: pd.DataFrame,
    sample_metadata_path: Path,
    sample_embeddings_path: Path,
    run_dir: Path,
    db_v1_embeddings: Optional[np.ndarray] = None,
    near_dup_ratio: float = 0.85,
    near_dup_jaccard: float = 0.70,
    possible_ratio: float = 0.72,
    possible_jaccard: float = 0.50,
    cosine_near_threshold: float = 0.96,
    cosine_possible_threshold: float = 0.90,
) -> pd.DataFrame:
    """Classify each DB query against the full existing Sample corpus without modifying Sample."""
    sample_meta = pd.read_parquet(sample_metadata_path).reset_index(drop=True)
    sample_emb = np.load(sample_embeddings_path, mmap_mode="r")

    sample_titles_raw = [str(t or "").strip() for t in sample_meta["event_title"]]
    sample_titles_norm = [normalize_title_exact(t) for t in sample_titles_raw]
    sample_stems = [canonical_edition_stem(t) for t in sample_titles_raw]
    sample_tokens = [_distinctive_tokens(s) for s in sample_stems]
    sample_editions = [_extract_edition_markers(t) for t in sample_titles_raw]

    raw_index: Dict[str, List[int]] = {}
    norm_index: Dict[str, List[int]] = {}
    stem_index: Dict[str, List[int]] = {}
    for idx in range(len(sample_meta)):
        if sample_titles_raw[idx]:
            raw_index.setdefault(sample_titles_raw[idx], []).append(idx)
        if sample_titles_norm[idx]:
            norm_index.setdefault(sample_titles_norm[idx], []).append(idx)
        if sample_stems[idx] and len(sample_stems[idx]) >= 6:
            stem_index.setdefault(sample_stems[idx], []).append(idx)

    # Precompute title cosine matrix if db_v1_embeddings provided
    sim_matrix: Optional[np.ndarray] = None
    if db_v1_embeddings is not None and len(db_v1_embeddings) == len(eligible_cohort_df):
        sim_matrix = np.asarray(db_v1_embeddings, dtype=np.float32) @ np.asarray(sample_emb, dtype=np.float32).T

    audit_rows: List[Dict[str, Any]] = []
    for q_idx, qrow in eligible_cohort_df.reset_index(drop=True).iterrows():
        q_title = str(qrow.get("title") or "").strip()
        q_norm = normalize_title_exact(q_title)
        q_stem = canonical_edition_stem(q_title)
        q_toks = _distinctive_tokens(q_stem)
        q_eds = _extract_edition_markers(q_title)

        if not q_title or not q_norm:
            audit_rows.append(
                {
                    "record_id": str(qrow["record_id"]),
                    "event_id": int(qrow["event_id"]),
                    "db_title": q_title,
                    "overlap_category": "UNKNOWN",
                    "overlap_cohort": "UNCERTAIN_OVERLAP",
                    "matched_sample_id": "",
                    "matched_sample_title": "",
                    "matched_sample_criterion_ref": "",
                    "lexical_ratio": 0.0,
                    "token_jaccard": 0.0,
                    "title_cosine": None,
                    "evidence": "empty_title",
                }
            )
            continue

        # Best cosine match from Sample corpus
        best_cos_idx = -1
        best_cos_val: Optional[float] = None
        if sim_matrix is not None and sim_matrix.shape[1] > 0:
            best_cos_idx = int(np.argmax(sim_matrix[q_idx]))
            best_cos_val = float(sim_matrix[q_idx, best_cos_idx])

        category = "NO_DETECTED_OVERLAP"
        matched_idx = best_cos_idx
        best_ratio = 0.0
        best_jacc = 0.0
        evidence = "no_exact_stem_lexical_or_cosine_match"

        # 1. Exact stripped title match
        if q_title in raw_index:
            matched_idx = raw_index[q_title][0]
            category = "EXACT_MATCH"
            best_ratio = 1.0
            best_jacc = 1.0
            evidence = "exact_title_string_match"
        # 2. Exact normalized title match
        elif q_norm in norm_index:
            matched_idx = norm_index[q_norm][0]
            category = "NORMALIZED_MATCH"
            best_ratio = 1.0
            best_jacc = 1.0
            evidence = "exact_normalized_title_match"
        # 3. Same canonical edition-stripped stem
        elif q_stem in stem_index and len(q_toks) >= 2:
            matched_idx = stem_index[q_stem][0]
            s_eds = sample_editions[matched_idx]
            best_ratio = SequenceMatcher(None, q_norm, sample_titles_norm[matched_idx]).ratio()
            best_jacc = _jaccard(q_toks, sample_tokens[matched_idx])
            if q_eds and s_eds and q_eds != s_eds:
                category = "SAME_SERIES_DIFFERENT_EVENT"
                evidence = f"same_canonical_stem_different_edition (db={sorted(q_eds)}, sample={sorted(s_eds)})"
            else:
                category = "HIGH_CONFIDENCE_NEAR_DUPLICATE"
                evidence = f"same_canonical_stem ({q_stem[:60]})"
        else:
            # 4. Lexical scan across Sample stems
            lex_best_idx = -1
            lex_best_score: Tuple[float, float] = (0.0, 0.0)
            for s_idx in range(len(sample_meta)):
                if not q_toks or not sample_tokens[s_idx]:
                    continue
                # Quick overlap filter
                if not (q_toks & sample_tokens[s_idx]):
                    continue
                jacc = _jaccard(q_toks, sample_tokens[s_idx])
                if jacc < 0.35:
                    continue
                ratio = SequenceMatcher(None, q_stem, sample_stems[s_idx]).ratio()
                if (ratio, jacc) > lex_best_score:
                    lex_best_score = (ratio, jacc)
                    lex_best_idx = s_idx

            best_ratio, best_jacc = lex_best_score
            if lex_best_idx >= 0:
                s_eds = sample_editions[lex_best_idx]
                if best_ratio >= near_dup_ratio and best_jacc >= near_dup_jaccard:
                    matched_idx = lex_best_idx
                    if q_eds and s_eds and q_eds != s_eds:
                        category = "SAME_SERIES_DIFFERENT_EVENT"
                        evidence = f"high_lexical_different_edition (ratio={best_ratio:.3f}, jacc={best_jacc:.3f})"
                    else:
                        category = "HIGH_CONFIDENCE_NEAR_DUPLICATE"
                        evidence = f"high_lexical_near_duplicate (ratio={best_ratio:.3f}, jacc={best_jacc:.3f})"
                elif best_ratio >= possible_ratio and best_jacc >= possible_jaccard:
                    matched_idx = lex_best_idx
                    if q_eds and s_eds and q_eds != s_eds and best_jacc >= 0.65:
                        category = "SAME_SERIES_DIFFERENT_EVENT"
                        evidence = f"moderate_lexical_different_edition (ratio={best_ratio:.3f}, jacc={best_jacc:.3f})"
                    else:
                        category = "POSSIBLE_OVERLAP"
                        evidence = f"moderate_lexical_overlap (ratio={best_ratio:.3f}, jacc={best_jacc:.3f})"

            # 5. Cosine check if still NO_DETECTED_OVERLAP
            if category == "NO_DETECTED_OVERLAP" and best_cos_idx >= 0 and best_cos_val is not None:
                cos_jacc = _jaccard(q_toks, sample_tokens[best_cos_idx])
                cos_ratio = SequenceMatcher(None, q_stem, sample_stems[best_cos_idx]).ratio()
                if best_cos_val >= cosine_near_threshold and cos_jacc >= 0.50:
                    matched_idx = best_cos_idx
                    best_ratio, best_jacc = cos_ratio, cos_jacc
                    s_eds = sample_editions[best_cos_idx]
                    if q_eds and s_eds and q_eds != s_eds:
                        category = "SAME_SERIES_DIFFERENT_EVENT"
                        evidence = f"high_cosine_different_edition (cos={best_cos_val:.4f}, jacc={cos_jacc:.3f})"
                    else:
                        category = "HIGH_CONFIDENCE_NEAR_DUPLICATE"
                        evidence = f"high_cosine_and_tokens (cos={best_cos_val:.4f}, jacc={cos_jacc:.3f})"
                elif best_cos_val >= cosine_possible_threshold and cos_jacc >= 0.25:
                    matched_idx = best_cos_idx
                    best_ratio, best_jacc = cos_ratio, cos_jacc
                    category = "POSSIBLE_OVERLAP"
                    evidence = f"high_cosine_possible_overlap (cos={best_cos_val:.4f}, jacc={cos_jacc:.3f})"

        matched_cos = (
            float(sim_matrix[q_idx, matched_idx])
            if (sim_matrix is not None and matched_idx >= 0)
            else best_cos_val
        )
        m_row = sample_meta.iloc[matched_idx] if matched_idx >= 0 else None
        audit_rows.append(
            {
                "record_id": str(qrow["record_id"]),
                "event_id": int(qrow["event_id"]),
                "db_title": q_title,
                "overlap_category": category,
                "overlap_cohort": overlap_category_to_cohort_bucket(category),
                "matched_sample_id": str(m_row["sample_id"]) if m_row is not None else "",
                "matched_sample_title": str(m_row["event_title"]) if m_row is not None else "",
                "matched_sample_criterion_ref": str(m_row["criterion_ref"]) if m_row is not None else "",
                "lexical_ratio": round(float(best_ratio), 4),
                "token_jaccard": round(float(best_jacc), 4),
                "title_cosine": round(float(matched_cos), 4) if matched_cos is not None else None,
                "evidence": evidence,
            }
        )

    audit_df = pd.DataFrame(audit_rows)
    audit_df.to_csv(run_dir / "sample_database_overlap_audit.csv", index=False, encoding="utf-8-sig")

    # Write summary markdown
    total = max(1, len(audit_df))
    cat_counts = audit_df["overlap_category"].value_counts().to_dict() if len(audit_df) else {}
    cohort_counts = audit_df["overlap_cohort"].value_counts().to_dict() if len(audit_df) else {}
    lines = [
        "# Sample Corpus vs Database Queries Overlap Audit",
        "",
        f"- **Total Eligible Database Queries Audited:** {len(audit_df)}",
        f"- **Reference Sample Corpus Size:** {len(sample_meta)} (preserved unchanged; zero records removed)",
        "",
        "## Relationship Category Breakdown",
        "",
        "| Overlap Category | Count | Share | Cohort Bucket |",
        "|---|---:|---:|---|",
    ]
    for cat in OVERLAP_CATEGORIES:
        cnt = int(cat_counts.get(cat, 0))
        lines.append(
            f"| `{cat}` | {cnt} | {cnt / float(total):.1%} | `{overlap_category_to_cohort_bucket(cat)}` |"
        )

    lines.extend(
        [
            "",
            "## Evaluation Cohort Summary",
            "",
            "| Cohort Bucket | Count | Share | Interpretation |",
            "|---|---:|---:|---|",
            f"| `NO_DETECTED_OVERLAP` | {int(cohort_counts.get('NO_DETECTED_OVERLAP', 0))} | {int(cohort_counts.get('NO_DETECTED_OVERLAP', 0)) / float(total):.1%} | Appears unseen relative to current Sample corpus |",
            f"| `EXACT_OR_HIGH_OVERLAP` | {int(cohort_counts.get('EXACT_OR_HIGH_OVERLAP', 0))} | {int(cohort_counts.get('EXACT_OR_HIGH_OVERLAP', 0)) / float(total):.1%} | Retrieves known Sample evidence (not clean unseen generalization) |",
            f"| `SAME_SERIES_DIFFERENT_EVENT` | {int(cohort_counts.get('SAME_SERIES_DIFFERENT_EVENT', 0))} | {int(cohort_counts.get('SAME_SERIES_DIFFERENT_EVENT', 0)) / float(total):.1%} | Distinct edition/year of recurring HCMUS activity series |",
            f"| `UNCERTAIN_OVERLAP` | {int(cohort_counts.get('UNCERTAIN_OVERLAP', 0))} | {int(cohort_counts.get('UNCERTAIN_OVERLAP', 0)) / float(total):.1%} | Moderate lexical/semantic similarity; requires review |",
            "",
            "## Representative Overlapping / Series Examples",
            "",
        ]
    )
    non_zero = audit_df[audit_df["overlap_category"] != "NO_DETECTED_OVERLAP"].head(20)
    if len(non_zero) == 0:
        lines.append("- None detected.")
    else:
        lines.append("| Record ID | Category | DB Title | Closest Sample Title | Sample Ref | Cosine | Evidence |")
        lines.append("|---|---|---|---|---|---:|---|")
        for _, r in non_zero.iterrows():
            cos_txt = f"{float(r['title_cosine']):.4f}" if r["title_cosine"] is not None and not pd.isna(r["title_cosine"]) else "-"
            lines.append(
                f"| `{r['record_id']}` | `{r['overlap_category']}` | {r['db_title']} | "
                f"{r['matched_sample_title']} | `{r['matched_sample_criterion_ref']}` | {cos_txt} | {r['evidence']} |"
            )

    (run_dir / "sample_database_overlap_summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return audit_df
