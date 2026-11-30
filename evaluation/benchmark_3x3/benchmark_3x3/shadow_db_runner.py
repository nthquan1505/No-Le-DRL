"""3x3 Database Shadow Evaluation runner reusing the unchanged production pipeline & full Sample corpus."""

from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.classification.algorithms.algorithm_registry import build_default_registry
from src.classification.data.loaders import (
    ReferenceBranchDataset,
    _normalize_rubric_branch_v2,
    _normalize_rubric_v2,
    load_json_file,
    load_reference_branch,
    load_yaml_file,
)
from src.classification.decision.confidence_handler import ConfidenceAndDecisionHandler
from src.classification.embeddings.event_text_builder import (
    build_classification_profile_text,
    check_event_classifiable,
    extract_activity_format_tokens,
)
from src.classification.retrieval.rubric_retriever import RubricRetriever
from src.classification.retrieval.sample_retriever import SampleRetriever
from src.embedder import create_embedder

from evaluation.benchmark_3x3.benchmark_3x3.cohort import load_rubric_v2_criteria_map
from evaluation.benchmark_3x3.benchmark_3x3.config import (
    LoadedBenchmarkConfig,
    VARIANT_TO_PROFILE,
    canonical_json_sha256,
)
from evaluation.benchmark_3x3.benchmark_3x3.configuration_selection import BENCHMARK_GRID
from evaluation.benchmark_3x3.benchmark_3x3.integrity import load_json, sha256_file
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_overlap import run_sample_database_overlap_audit


QUERY_SERIALIZATION_VERSION = "prod_event_text_builder_v1"

EXPECTED_PART7_SETTINGS: Dict[str, Any] = {
    "algorithm_name": "hierarchical_two_stage_knn",
    "k1": 10,
    "candidate_group_count": 2,
    "stage1_fusion_beta": 0.5,
    "stage1_score_normalization": "min_max",
    "stage1_similarity_weighting": "positive_clip",
    "k2": 10,
    "stage2_fusion_alpha": 0.5,
    "missing_branch_reference_policy": "reweight_available_branch",
    "no_match_max_raw_similarity": 0.70,
    "min_top_raw_similarity_for_predict": 0.78,
    "min_group_margin": 0.05,
    "min_criterion_margin": 0.08,
    "require_branch_agreement_when_both_available": True,
    "boundary_3_1_vs_3_5_margin": 0.18,
    "guard_3_3_requires_mobilization_cue": True,
    "guard_1_9_catch_all_margin": 0.12,
}


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _strip_single_query_prefix(text: str) -> str:
    raw = str(text or "").strip()
    if raw.lower().startswith("query: "):
        return raw[len("query: ") :].strip()
    return raw


def _parse_json_list_safe(val: Any) -> List[str]:
    if isinstance(val, list):
        return [str(x).strip() for x in val if x is not None and str(x).strip()]
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return []
    s = str(val).strip()
    if not s or s.lower() in ("nan", "none", "null"):
        return []
    try:
        parsed = json.loads(s)
        if isinstance(parsed, list):
            return [str(x).strip() for x in parsed if x is not None and str(x).strip()]
    except Exception:
        pass
    return [p.strip() for p in s.split(",") if p.strip()]


def _clean_text_field(val: Any) -> str:
    if val is None or (isinstance(val, float) and pd.isna(val)):
        return ""
    s = str(val).strip()
    return "" if s.lower() in ("nan", "none", "null") else s


def write_sample_and_rubric_inventories(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_dir: Path,
) -> Dict[str, Any]:
    """Inspect and document existing Sample (full corpus) & Rubric v2 artifacts read-only."""
    paths = loaded_cfg.resolved_paths
    emb_cfg = load_json_file(paths["embedding_config"])

    # Sample Branch inventory
    sample_emb = np.load(paths["sample_embeddings"], mmap_mode="r")
    sample_meta = pd.read_parquet(paths["sample_metadata"])
    s_norms = np.linalg.norm(sample_emb, axis=1)
    s_max_norm_err = float(np.max(np.abs(s_norms - 1.0))) if len(s_norms) else 0.0
    seq_ok = bool((sample_meta["embedding_row"].to_numpy() == np.arange(len(sample_meta))).all())
    sample_desc_nonempty = (
        int(sample_meta["event_description"].fillna("").astype(str).str.strip().ne("").sum())
        if "event_description" in sample_meta.columns
        else 0
    )
    sample_prefixes = sorted(
        {
            str(t).split(" ", 1)[0]
            for t in sample_meta.get("embedding_text", pd.Series(dtype=str)).head(50).astype(str)
            if " " in str(t)
        }
    )

    sample_info = {
        "source_csv": str(paths["sample_dataset"]),
        "source_csv_sha256": sha256_file(paths["sample_dataset"]),
        "embeddings_path": str(paths["sample_embeddings"]),
        "embeddings_sha256": sha256_file(paths["sample_embeddings"]),
        "metadata_path": str(paths["sample_metadata"]),
        "metadata_sha256": sha256_file(paths["sample_metadata"]),
        "shape": list(sample_emb.shape),
        "dtype": str(sample_emb.dtype),
        "dimension": int(sample_emb.shape[1]),
        "l2_max_abs_error": s_max_norm_err,
        "order_sequential_0_to_N_minus_1": seq_ok,
        "title_only_verified": sample_desc_nonempty == 0,
        "corpus_prefixes_observed": sample_prefixes,
        "model_name": emb_cfg.get("model_name"),
        "model_revision": emb_cfg.get("model_revision"),
        "distinct_criteria": int(sample_meta["criterion_ref"].astype(str).nunique()),
    }

    s_lines = [
        "# Sample Branch Artifact Inventory (Full Existing Corpus Preserved)",
        "",
        "- **Preservation Rule:** Exact existing Sample title embeddings generated from `data/raw/activities_sample.csv` are reused unchanged without slicing, reordering, expanding, or re-encoding.",
        f"- **Source CSV:** `{sample_info['source_csv']}` (`sha256: {sample_info['source_csv_sha256']}`)",
        f"- **Embeddings Matrix:** `{sample_info['embeddings_path']}` (`sha256: {sample_info['embeddings_sha256']}`)",
        f"- **Metadata Parquet:** `{sample_info['metadata_path']}` (`sha256: {sample_info['metadata_sha256']}`)",
        f"- **Shape / Dtype / Dimension:** `{sample_info['shape']}` / `{sample_info['dtype']}` / `{sample_info['dimension']}`",
        f"- **L2 Normalization Max Abs Error:** `{sample_info['l2_max_abs_error']:.3e}`",
        f"- **Sequential Row Mapping (`0..N-1`):** `{sample_info['order_sequential_0_to_N_minus_1']}`",
        f"- **Title-Only Corpus Confirmed (`event_description` non-empty = {sample_desc_nonempty}):** `{sample_info['title_only_verified']}`",
        f"- **Observed Corpus Prefix:** `{sample_prefixes}` (expected `passage:`)",
        f"- **Model & Revision:** `{sample_info['model_name']}` @ `{sample_info['model_revision']}`",
        f"- **Distinct `criterion_ref` Covered:** `{sample_info['distinct_criteria']}`",
        "",
        "## Per-Criterion Sample Reference Counts",
        "",
        "| `criterion_ref` | Group | Sample Vectors |",
        "|---|---|---:|",
    ]
    for (cref, gid), grp_df in sample_meta.groupby(["criterion_ref", "group_id"], sort=True):
        s_lines.append(f"| `{cref}` | `{gid}` | {len(grp_df)} |")
    (run_dir / "sample_artifact_inventory.md").write_text("\n".join(s_lines) + "\n", encoding="utf-8")

    # Rubric v2 inventory
    rubric_emb = np.load(paths["rubric_embeddings"], mmap_mode="r")
    rubric_meta = pd.read_parquet(paths["rubric_metadata"])
    proto_lines = [
        json.loads(line)
        for line in paths["rubric_prototypes"].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    r_norms = np.linalg.norm(rubric_emb, axis=1)
    r_max_norm_err = float(np.max(np.abs(r_norms - 1.0))) if len(r_norms) else 0.0
    criteria_map = load_rubric_v2_criteria_map(paths["rubric_yaml"])
    proto_ids_aligned = [str(p["prototype_id"]) for p in proto_lines] == rubric_meta["prototype_id"].astype(str).tolist()

    rubric_info = {
        "yaml_path": str(paths["rubric_yaml"]),
        "yaml_sha256": sha256_file(paths["rubric_yaml"]),
        "prototypes_path": str(paths["rubric_prototypes"]),
        "prototypes_sha256": sha256_file(paths["rubric_prototypes"]),
        "embeddings_path": str(paths["rubric_embeddings"]),
        "embeddings_sha256": sha256_file(paths["rubric_embeddings"]),
        "metadata_path": str(paths["rubric_metadata"]),
        "metadata_sha256": sha256_file(paths["rubric_metadata"]),
        "embedding_config_path": str(paths["embedding_config"]),
        "embedding_config_sha256": sha256_file(paths["embedding_config"]),
        "shape": list(rubric_emb.shape),
        "dtype": str(rubric_emb.dtype),
        "dimension": int(rubric_emb.shape[1]),
        "l2_max_abs_error": r_max_norm_err,
        "prototype_count": len(proto_lines),
        "prototype_ids_aligned": proto_ids_aligned,
        "criteria_total": len(criteria_map),
        "event_matchable_true": sum(1 for v in criteria_map.values() if v.get("event_matchable") is True),
        "event_matchable_false": sum(1 for v in criteria_map.values() if v.get("event_matchable") is False),
        "event_matchable_null": sorted(k for k, v in criteria_map.items() if v.get("event_matchable") is None),
        "model_name": emb_cfg.get("model_name"),
        "model_revision": emb_cfg.get("model_revision"),
        "prefixes": emb_cfg.get("prefixes"),
    }

    r_lines = [
        "# Rubric v2 Artifact Inventory (Preserved Unchanged)",
        "",
        f"- **Rubric YAML:** `{rubric_info['yaml_path']}` (`sha256: {rubric_info['yaml_sha256']}`)",
        f"- **Prototypes JSONL:** `{rubric_info['prototypes_path']}` (`sha256: {rubric_info['prototypes_sha256']}`, count={rubric_info['prototype_count']})",
        f"- **Embeddings Matrix:** `{rubric_info['embeddings_path']}` (`sha256: {rubric_info['embeddings_sha256']}`)",
        f"- **Embeddings Metadata:** `{rubric_info['metadata_path']}` (`sha256: {rubric_info['metadata_sha256']}`)",
        f"- **Embedding Config:** `{rubric_info['embedding_config_path']}` (`sha256: {rubric_info['embedding_config_sha256']}`)",
        f"- **Shape / Dtype / Dimension:** `{rubric_info['shape']}` / `{rubric_info['dtype']}` / `{rubric_info['dimension']}`",
        f"- **L2 Max Abs Error:** `{rubric_info['l2_max_abs_error']:.3e}`",
        f"- **Prototype-to-Metadata Row Alignment:** `{rubric_info['prototype_ids_aligned']}`",
        f"- **Model & Revision:** `{rubric_info['model_name']}` @ `{rubric_info['model_revision']}`",
        f"- **Prefixes:** `{rubric_info['prefixes']}`",
        f"- **Criteria Breakdown:** total={rubric_info['criteria_total']}, `event_matchable=true`: {rubric_info['event_matchable_true']}, `false`: {rubric_info['event_matchable_false']}, `null`: `{rubric_info['event_matchable_null']}`",
    ]
    (run_dir / "rubric_artifact_inventory.md").write_text("\n".join(r_lines) + "\n", encoding="utf-8")

    return {"sample": sample_info, "rubric": rubric_info}


def build_shadow_queries_and_completeness(
    *,
    eligible_cohort_df: pd.DataFrame,
    run_dir: Path,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Construct canonical production V1/V2/V3 texts from frozen DB cohort without synthesizing missing values."""
    rows: List[Dict[str, Any]] = []
    for _, r in eligible_cohort_df.reset_index(drop=True).iterrows():
        title = _clean_text_field(r.get("title"))
        desc = _clean_text_field(r.get("description"))
        raw_fmts = _parse_json_list_safe(r.get("format_raw_json"))
        sem_fmts = extract_activity_format_tokens({"format": raw_fmts})
        sanitized = {
            "event_id": str(r["record_id"]),
            "title": title,
            "description": desc,
            "format": raw_fmts,
        }
        v1 = build_classification_profile_text(sanitized, profile="title", query_prefix="query: ")
        v2 = build_classification_profile_text(sanitized, profile="title_description", query_prefix="query: ")
        v3 = build_classification_profile_text(sanitized, profile="title_description_format", query_prefix="query: ")

        # Verify no accidental 'nan'/'None'/'null' injection
        for q_txt in (v1, v2, v3):
            if "Hình thức: nan" in q_txt or "Hình thức: None" in q_txt:
                raise ValueError(f"Null literal leaked into serialized query: {q_txt!r}")

        rows.append(
            {
                "record_id": str(r["record_id"]),
                "event_id": int(r["event_id"]),
                "title": title,
                "description": desc,
                "format_raw_json": json.dumps(raw_fmts, ensure_ascii=False),
                "format_semantic_json": json.dumps(sem_fmts, ensure_ascii=False),
                "has_title": bool(title),
                "has_description": bool(desc),
                "has_raw_format": bool(raw_fmts),
                "has_semantic_format": bool(sem_fmts),
                "has_desc_and_raw_format": bool(desc and raw_fmts),
                "has_desc_and_semantic_format": bool(desc and sem_fmts),
                "query_text_V1": v1,
                "query_text_V2": v2,
                "query_text_V3": v3,
                "hash_V1": _sha256_text(v1),
                "hash_V2": _sha256_text(v2),
                "hash_V3": _sha256_text(v3),
                "v2_differs_from_v1": v2 != v1,
                "v3_differs_from_v2": v3 != v2,
                "all_three_identical": (v1 == v2 == v3),
                "serialization_version": QUERY_SERIALIZATION_VERSION,
            }
        )

    manifest_df = pd.DataFrame(rows)
    manifest_df.to_csv(run_dir / "query_representation_manifest.csv", index=False, encoding="utf-8-sig")

    n = max(1, len(manifest_df))
    stats = {
        "valid_queries": int(len(manifest_df)),
        "with_title": int(manifest_df["has_title"].sum()) if len(manifest_df) else 0,
        "with_description": int(manifest_df["has_description"].sum()) if len(manifest_df) else 0,
        "with_raw_format": int(manifest_df["has_raw_format"].sum()) if len(manifest_df) else 0,
        "with_semantic_format": int(manifest_df["has_semantic_format"].sum()) if len(manifest_df) else 0,
        "with_both_desc_and_raw_format": int(manifest_df["has_desc_and_raw_format"].sum()) if len(manifest_df) else 0,
        "with_both_desc_and_semantic_format": int(manifest_df["has_desc_and_semantic_format"].sum()) if len(manifest_df) else 0,
        "v2_differs_from_v1": int(manifest_df["v2_differs_from_v1"].sum()) if len(manifest_df) else 0,
        "v3_differs_from_v2": int(manifest_df["v3_differs_from_v2"].sum()) if len(manifest_df) else 0,
        "all_three_identical": int(manifest_df["all_three_identical"].sum()) if len(manifest_df) else 0,
    }
    stats["pct_title"] = stats["with_title"] / float(n)
    stats["pct_description"] = stats["with_description"] / float(n)
    stats["pct_raw_format"] = stats["with_raw_format"] / float(n)
    stats["pct_semantic_format"] = stats["with_semantic_format"] / float(n)
    stats["pct_both_desc_and_semantic_format"] = stats["with_both_desc_and_semantic_format"] / float(n)

    # Missing-field pattern summary
    patterns: Dict[str, int] = {}
    for _, mr in manifest_df.iterrows():
        pat = (
            f"title={'Y' if mr['has_title'] else 'N'} | "
            f"desc={'Y' if mr['has_description'] else 'N'} | "
            f"raw_fmt={'Y' if mr['has_raw_format'] else 'N'} | "
            f"sem_fmt={'Y' if mr['has_semantic_format'] else 'N'}"
        )
        patterns[pat] = patterns.get(pat, 0) + 1

    lines = [
        "# Query Field Completeness & Representation Audit",
        "",
        f"- **Canonical Serialization Used:** Production `src/classification/embeddings/event_text_builder.py` (`{QUERY_SERIALIZATION_VERSION}`)",
        "  - `V1 (title)`: `query: {title}`",
        "  - `V2 (title_description)`: `query: {title} {description}`",
        "  - `V3 (title_description_format)`: `query: {title}. Hình thức: {semantic_format}. {description}` (production `extract_activity_format_tokens` filters delivery-only tokens `online`/`offline`/`trực tiếp`/`trực tuyến`)",
        "",
        "## Completeness Summary",
        "",
        "| Metric | Count | Share |",
        "|---|---:|---:|",
        f"| Valid Scraped Queries | {stats['valid_queries']} | 100.0% |",
        f"| With Title | {stats['with_title']} | {stats['pct_title']:.1%} |",
        f"| With Description | {stats['with_description']} | {stats['pct_description']:.1%} |",
        f"| With Raw `format` Array | {stats['with_raw_format']} | {stats['pct_raw_format']:.1%} |",
        f"| With Semantic Activity Format (post delivery-mode filter) | {stats['with_semantic_format']} | {stats['pct_semantic_format']:.1%} |",
        f"| With Both Description & Raw Format | {stats['with_both_desc_and_raw_format']} | {stats['with_both_desc_and_raw_format'] / float(n):.1%} |",
        f"| With Both Description & Semantic Format | {stats['with_both_desc_and_semantic_format']} | {stats['pct_both_desc_and_semantic_format']:.1%} |",
        f"| Records where `V2 != V1` | {stats['v2_differs_from_v1']} | {stats['v2_differs_from_v1'] / float(n):.1%} |",
        f"| Records where `V3 != V2` (includes separator difference even when semantic format empty) | {stats['v3_differs_from_v2']} | {stats['v3_differs_from_v2'] / float(n):.1%} |",
        f"| Records where `V1 == V2 == V3` | {stats['all_three_identical']} | {stats['all_three_identical'] / float(n):.1%} |",
        "",
        "## Missing-Field Pattern Distribution",
        "",
        "| Pattern | Count |",
        "|---|---:|",
    ]
    for pat, cnt in sorted(patterns.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| `{pat}` | {cnt} |")

    delivery_only_cnt = stats["with_raw_format"] - stats["with_semantic_format"]
    if delivery_only_cnt > 0:
        lines.extend(
            [
                "",
                "## Production Format-Filter Note",
                f"- **{delivery_only_cnt} records** had raw `format` containing only delivery-mode tokens (e.g. `online`/`offline`), which production `extract_activity_format_tokens()` intentionally excludes from semantic classification text. For those records, `V3` omits the `Hình thức:` clause and differs from `V2` only by production's `'. '` vs `' '` join separator.",
            ]
        )

    lines.extend(["", "## Sample Serialized Queries (First 3 Records)", ""])
    for _, mr in manifest_df.head(3).iterrows():
        lines.extend(
            [
                f"- **`{mr['record_id']}`**",
                f"  - V1: `{mr['query_text_V1'][:180]}`",
                f"  - V2: `{mr['query_text_V2'][:220]}`",
                f"  - V3: `{mr['query_text_V3'][:240]}`",
            ]
        )

    (run_dir / "query_field_completeness.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_df, stats


def audit_production_config_against_part7(prod_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Compare actual production classification_config.yaml against Part 7 expected values without modifying it."""
    alg = prod_cfg.get("algorithm") or {}
    params = alg.get("params") or {}
    dec = prod_cfg.get("decision") or {}
    actual = {
        "algorithm_name": alg.get("name"),
        "k1": params.get("k1"),
        "candidate_group_count": params.get("candidate_group_count"),
        "stage1_fusion_beta": params.get("stage1_fusion_beta"),
        "stage1_score_normalization": params.get("stage1_score_normalization"),
        "stage1_similarity_weighting": params.get("stage1_similarity_weighting"),
        "k2": params.get("k2"),
        "stage2_fusion_alpha": params.get("stage2_fusion_alpha"),
        "missing_branch_reference_policy": params.get("missing_branch_reference_policy"),
        "no_match_max_raw_similarity": dec.get("no_match_max_raw_similarity"),
        "min_top_raw_similarity_for_predict": dec.get("min_top_raw_similarity_for_predict"),
        "min_group_margin": dec.get("min_group_margin"),
        "min_criterion_margin": dec.get("min_criterion_margin"),
        "require_branch_agreement_when_both_available": dec.get("require_branch_agreement_when_both_available"),
        "boundary_3_1_vs_3_5_margin": dec.get("boundary_3_1_vs_3_5_margin"),
        "guard_3_3_requires_mobilization_cue": dec.get("guard_3_3_requires_mobilization_cue"),
        "guard_1_9_catch_all_margin": dec.get("guard_1_9_catch_all_margin"),
    }
    discrepancies: List[Dict[str, Any]] = []
    for k, exp_v in EXPECTED_PART7_SETTINGS.items():
        if actual.get(k) != exp_v:
            discrepancies.append({"parameter": k, "expected": exp_v, "actual": actual.get(k)})
    return {
        "all_expected_settings_match": len(discrepancies) == 0,
        "discrepancies": discrepancies,
        "actual_settings_used": actual,
    }


def _build_or_load_shadow_query_cache(
    *,
    query_manifest_df: pd.DataFrame,
    branch: str,
    variant: str,
    run_dir: Path,
    source_snapshot_hash: str,
    embedding_config: Dict[str, Any],
    embedding_config_hash: str,
    batch_size: int = 32,
    l2_tolerance: float = 1e-4,
    embedder: Any = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """Build or load one of the 6 isolated query caches (S-V1..S-V3, R-V1..R-V3)."""
    cache_dir = run_dir / "query_embeddings_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    b_tag = "S" if branch == "sample" else "R"
    stem = f"{b_tag}-{variant}_{embedding_config_hash[:12]}"
    npy_path = cache_dir / f"{stem}.npy"
    meta_path = cache_dir / f"{stem}_meta.json"

    record_ids = query_manifest_df["record_id"].astype(str).tolist()
    expected_dim = int(embedding_config.get("embedding_dimension", 384))
    model_name = str(embedding_config.get("model_name") or "intfloat/multilingual-e5-small")

    t0 = time.perf_counter()
    if npy_path.exists() and meta_path.exists():
        meta = load_json(meta_path)
        if (
            meta.get("record_ids") == record_ids
            and meta.get("branch") == branch
            and meta.get("variant") == variant
            and meta.get("source_snapshot_hash") == source_snapshot_hash
            and meta.get("query_serialization_version") == QUERY_SERIALIZATION_VERSION
            and meta.get("embedding_config_hash") == embedding_config_hash
        ):
            cached = np.load(npy_path)
            if cached.shape == (len(record_ids), expected_dim) and str(cached.dtype) == "float32":
                elapsed = time.perf_counter() - t0
                return cached, {
                    "cache_key": f"{b_tag}-{variant}",
                    "cache_hit": True,
                    "elapsed_sec": elapsed,
                    "npy_sha256": meta.get("npy_sha256"),
                }

    raw_bodies = [_strip_single_query_prefix(t) for t in query_manifest_df[f"query_text_{variant}"].tolist()]
    if embedder is None:
        embedder, _ = create_embedder(model_id=model_name, device="cpu")

    encoded: List[List[float]] = []
    for i in range(0, len(raw_bodies), max(1, int(batch_size))):
        encoded.extend(embedder.encode_queries(raw_bodies[i : i + max(1, int(batch_size))]))

    matrix = np.asarray(encoded, dtype=np.float32)
    if matrix.shape != (len(record_ids), expected_dim):
        raise ValueError(f"Query vector shape {matrix.shape} != expected {(len(record_ids), expected_dim)}")
    if len(matrix):
        norms = np.linalg.norm(matrix, axis=1)
        max_err = float(np.max(np.abs(norms - 1.0)))
        if max_err > l2_tolerance:
            raise ValueError(f"Shadow query embeddings exceed L2 tolerance: {max_err:.3e}")
    else:
        max_err = 0.0

    np.save(npy_path, matrix)
    elapsed = time.perf_counter() - t0
    npy_sha = sha256_file(npy_path)
    meta_payload = {
        "schema_version": "shadow-query-cache-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "cache_key": f"{b_tag}-{variant}",
        "branch": branch,
        "variant": variant,
        "source_snapshot_hash": source_snapshot_hash,
        "query_serialization_version": QUERY_SERIALIZATION_VERSION,
        "embedding_config_hash": embedding_config_hash,
        "model_name": model_name,
        "model_revision": embedding_config.get("model_revision"),
        "dimension": expected_dim,
        "dtype": "float32",
        "l2_max_abs_error": max_err,
        "npy_sha256": npy_sha,
        "record_ids": record_ids,
    }
    meta_path.write_text(json.dumps(meta_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return matrix, {
        "cache_key": f"{b_tag}-{variant}",
        "cache_hit": False,
        "elapsed_sec": elapsed,
        "npy_sha256": npy_sha,
    }


def _extract_triggered_guards(review_reasons: List[str]) -> List[str]:
    guards: List[str] = []
    for reason in review_reasons:
        head = str(reason).split(" ", 1)[0].split("(", 1)[0].strip()
        if head:
            guards.append(head)
    return guards


def run_shadow_3x3_matrix(
    *,
    loaded_cfg: LoadedBenchmarkConfig,
    run_dir: Path,
    embedder: Any = None,
) -> Dict[str, Any]:
    """Run all 9 configurations (E11..E33) on the frozen DB snapshot using full Sample corpus + Rubric v2."""
    snap_manifest = load_json(run_dir / "database_snapshot_manifest.json")
    source_snapshot_hash = str(snap_manifest["frozen_snapshot_sha256"])

    cohort_df = pd.read_csv(run_dir / "database_query_cohort.csv", dtype=str, keep_default_na=False)
    eligible_df = cohort_df[cohort_df["eligible_for_shadow"].str.lower() == "true"].copy().reset_index(drop=True)
    query_manifest_df = pd.read_csv(run_dir / "query_representation_manifest.csv", dtype=str, keep_default_na=False)

    paths = loaded_cfg.resolved_paths
    prod_cfg = loaded_cfg.production_config
    emb_cfg = load_json_file(paths["embedding_config"])
    emb_cfg_hash = sha256_file(paths["embedding_config"])

    # Record fixed production config + Part 7 discrepancy check
    part7_audit = audit_production_config_against_part7(prod_cfg)
    bench_cfg_payload = {
        "schema_version": "db-shadow-configurations-v1",
        "source_snapshot_sha256": source_snapshot_hash,
        "production_config_sha256": sha256_file(paths["production_config"]),
        "retrieval_config_hash": loaded_cfg.retrieval_config_hash,
        "query_serialization_version": QUERY_SERIALIZATION_VERSION,
        "part7_parameter_verification": part7_audit,
        "fixed_algorithm": (prod_cfg.get("algorithm") or {}).get("name"),
        "fixed_algorithm_params": (prod_cfg.get("algorithm") or {}).get("params"),
        "fixed_decision_config": prod_cfg.get("decision"),
        "configurations": [
            {
                "config_id": cid,
                "sample_variant": sv,
                "rubric_variant": rv,
                "sample_profile": VARIANT_TO_PROFILE[sv],
                "rubric_profile": VARIANT_TO_PROFILE[rv],
            }
            for cid, sv, rv in BENCHMARK_GRID
        ],
    }
    (run_dir / "benchmark_configurations.json").write_text(
        json.dumps(bench_cfg_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )

    # Load full existing Sample corpus & Rubric v2 read-only (ZERO slicing, ZERO re-encoding)
    sample_branch: ReferenceBranchDataset = load_reference_branch(
        "sample", paths["sample_embeddings"], paths["sample_metadata"]
    )
    rubric_raw = load_yaml_file(paths["rubric_yaml"])
    rubric = _normalize_rubric_v2(rubric_raw, sample_branch.metadata)
    rubric_branch_raw = load_reference_branch(
        "rubric", paths["rubric_embeddings"], paths["rubric_metadata"]
    )
    rubric_branch: ReferenceBranchDataset = _normalize_rubric_branch_v2(rubric_branch_raw, rubric)

    # Instantiate ONE shared E5Embedder (unless injected) and build/load all 6 query caches
    bm_cfg = loaded_cfg.raw["benchmark"]
    shared_embedder = embedder
    if shared_embedder is None:
        shared_embedder, _ = create_embedder(
            model_id=str(emb_cfg.get("model_name") or "intfloat/multilingual-e5-small"),
            device=str(bm_cfg.get("embedding_device", "cpu")),
        )

    vectors: Dict[str, Dict[str, np.ndarray]] = {"sample": {}, "rubric": {}}
    cache_logs: List[Dict[str, Any]] = []
    # Encode each variant once in memory if cache misses, while persisting all 6 required branch+variant caches cleanly
    for variant in ("V1", "V2", "V3"):
        for branch in ("sample", "rubric"):
            mat, cinfo = _build_or_load_shadow_query_cache(
                query_manifest_df=query_manifest_df,
                branch=branch,
                variant=variant,
                run_dir=run_dir,
                source_snapshot_hash=source_snapshot_hash,
                embedding_config=emb_cfg,
                embedding_config_hash=emb_cfg_hash,
                batch_size=int(bm_cfg.get("embedding_batch_size", 32)),
                l2_tolerance=float(bm_cfg.get("l2_tolerance", 1e-4)),
                embedder=shared_embedder,
            )
            vectors[branch][variant] = mat
            cache_logs.append(cinfo)

    # Run Sample-vs-Database overlap audit with S-V1 embeddings (no Sample modification!)
    sh_cfg = loaded_cfg.raw.get("shadow_db") or {}
    overlap_df = run_sample_database_overlap_audit(
        eligible_cohort_df=eligible_df,
        sample_metadata_path=paths["sample_metadata"],
        sample_embeddings_path=paths["sample_embeddings"],
        run_dir=run_dir,
        db_v1_embeddings=vectors["sample"]["V1"],
        near_dup_ratio=float(sh_cfg.get("overlap_near_dup_ratio", 0.85)),
        near_dup_jaccard=float(sh_cfg.get("overlap_near_dup_jaccard", 0.70)),
        possible_ratio=float(sh_cfg.get("overlap_possible_ratio", 0.72)),
        possible_jaccard=float(sh_cfg.get("overlap_possible_jaccard", 0.50)),
        cosine_near_threshold=float(sh_cfg.get("overlap_cosine_near_threshold", 0.96)),
        cosine_possible_threshold=float(sh_cfg.get("overlap_cosine_possible_threshold", 0.90)),
    )
    overlap_by_rid = overlap_df.set_index("record_id").to_dict("index")

    # Execute all 9 configs using unchanged production retrievers, fusion, and decision handler
    registry = build_default_registry()
    alg_cfg = prod_cfg.get("algorithm") or {}
    alg_name = str(alg_cfg.get("name") or "")
    base_params = dict(alg_cfg.get("params") or {})
    dec_cfg = dict(prod_cfg.get("decision") or {})

    all_pred_rows: List[Dict[str, Any]] = []
    runtime_rows: List[Dict[str, Any]] = []

    emb_total_sec = sum(float(c["elapsed_sec"]) for c in cache_logs)
    cache_hits = sum(1 for c in cache_logs if c["cache_hit"])
    cache_hit_rate = cache_hits / float(len(cache_logs)) if cache_logs else 0.0

    for cfg_id, s_var, r_var in BENCHMARK_GRID:
        s_prof = VARIANT_TO_PROFILE[s_var]
        r_prof = VARIANT_TO_PROFILE[r_var]
        run_params = dict(base_params)
        run_params["sample_branch_vector"] = s_prof
        run_params["rubric_branch_vector"] = r_prof

        sample_retriever = SampleRetriever(sample_branch)
        rubric_retriever = RubricRetriever(rubric_branch, rubric)
        algorithm = registry.create(
            alg_name,
            sample_retriever=sample_retriever,
            rubric_retriever=rubric_retriever,
            rubric_data=rubric,
            params=run_params,
        )
        decision_handler = ConfidenceAndDecisionHandler(
            rubric_retriever=rubric_retriever,
            decision_config=dec_cfg,
            max_suggested_candidates=int(run_params.get("max_suggested_candidates", 5)),
        )

        s_mat = vectors["sample"][s_var]
        r_mat = vectors["rubric"][r_var]
        per_query_ms: List[float] = []
        cfg_t0 = time.perf_counter()

        for idx, qrow in query_manifest_df.reset_index(drop=True).iterrows():
            rid = str(qrow["record_id"])
            sanitized_event = {
                "event_id": rid,
                "title": _clean_text_field(qrow.get("title")),
                "description": _clean_text_field(qrow.get("description")),
                "format": _parse_json_list_safe(qrow.get("format_raw_json")),
            }
            q_t0 = time.perf_counter()
            ok, skip_reason = check_event_classifiable(sanitized_event)
            if not ok:
                payload = decision_handler.build_skipped_result(
                    algorithm_name=algorithm.name,
                    skip_reason=str(skip_reason or "skipped_not_event"),
                )
            else:
                s_vec = np.asarray(s_mat[idx], dtype=np.float32)
                r_vec = np.asarray(r_mat[idx], dtype=np.float32)
                vecs_by_prof = {s_prof: s_vec, r_prof: r_vec}
                prediction = algorithm.classify(
                    s_vec,
                    event_context=sanitized_event,
                    query_vectors_by_profile=vecs_by_prof,
                )
                payload = decision_handler.decide(prediction=prediction, event=sanitized_event)
            q_ms = (time.perf_counter() - q_t0) * 1000.0
            per_query_ms.append(q_ms)

            scores = payload.get("scores") or {}
            s1 = scores.get("stage1") or {}
            s2 = scores.get("stage2") or {}
            s1_fused = s1.get("fused") or []
            s1_sample = s1.get("sample") or []
            s1_rubric = s1.get("rubric") or []
            s2_fused = s2.get("fused") or []
            s2_sample = s2.get("sample") or []
            s2_rubric = s2.get("rubric") or []
            conf = payload.get("confidence") or {}
            sugg = payload.get("suggested_candidates") or []
            top1 = sugg[0] if sugg else {}
            reasons = list(payload.get("review_reasons") or [])
            ov = overlap_by_rid.get(rid) or {}

            top_raw_sample = conf.get("top_raw_sample_similarity")
            top_raw_rubric = conf.get("top_raw_rubric_similarity")
            raw_vals = [float(x) for x in (top_raw_sample, top_raw_rubric) if x is not None]
            best_raw = max(raw_vals) if raw_vals else None

            missing_branches_top1 = list(top1.get("missing_branches") or [])
            all_pred_rows.append(
                {
                    "record_id": rid,
                    "event_id": int(qrow["event_id"]),
                    "config_id": cfg_id,
                    "sample_variant": s_var,
                    "rubric_variant": r_var,
                    "sample_query_hash": str(qrow[f"hash_{s_var}"]),
                    "rubric_query_hash": str(qrow[f"hash_{r_var}"]),
                    "overlap_category": str(ov.get("overlap_category") or "UNKNOWN"),
                    "overlap_cohort": str(ov.get("overlap_cohort") or "UNCERTAIN_OVERLAP"),
                    "matched_sample_criterion_ref": str(ov.get("matched_sample_criterion_ref") or ""),
                    "status": str(payload.get("status") or ""),
                    "predicted_group_id": payload.get("predicted_group_id"),
                    "predicted_criterion_ref": payload.get("predicted_criterion_ref"),
                    "top_candidate_group_id": top1.get("group_id"),
                    "top_candidate_criterion_ref": top1.get("criterion_ref"),
                    "top_candidate_missing_branches": json.dumps(missing_branches_top1, ensure_ascii=False),
                    "top_candidate_sample_evidence_status": top1.get("sample_evidence_status"),
                    "top_candidate_rubric_evidence_status": top1.get("rubric_evidence_status"),
                    "stage1_selected_top2_groups": json.dumps(
                        [str(g.get("group_id")) for g in s1_fused[:2] if g.get("group_id")], ensure_ascii=False
                    ),
                    "stage1_fused_top1_group": s1_fused[0].get("group_id") if s1_fused else None,
                    "stage1_sample_top1_group": s1_sample[0].get("group_id") if s1_sample else None,
                    "stage1_rubric_top1_group": s1_rubric[0].get("group_id") if s1_rubric else None,
                    "stage1_candidates_json": json.dumps(s1_fused, ensure_ascii=False),
                    "stage2_top5_fused_criteria": json.dumps(
                        [str(c.get("criterion_ref")) for c in s2_fused[:5] if c.get("criterion_ref")], ensure_ascii=False
                    ),
                    "stage2_sample_top1": s2_sample[0].get("criterion_ref") if s2_sample else None,
                    "stage2_sample_top1_group": s2_sample[0].get("group_id") if s2_sample else None,
                    "stage2_rubric_top1": s2_rubric[0].get("criterion_ref") if s2_rubric else None,
                    "stage2_rubric_top1_group": s2_rubric[0].get("group_id") if s2_rubric else None,
                    "sample_candidates_json": json.dumps(s2_sample[:5], ensure_ascii=False),
                    "rubric_candidates_json": json.dumps(s2_rubric[:5], ensure_ascii=False),
                    "stage2_fused_json": json.dumps(s2_fused[:5], ensure_ascii=False),
                    "top_raw_similarity": best_raw,
                    "top_raw_sample_similarity": top_raw_sample,
                    "top_raw_rubric_similarity": top_raw_rubric,
                    "top_group_score": conf.get("top_group_score"),
                    "top_criterion_score": conf.get("top_criterion_score"),
                    "group_margin": conf.get("group_margin"),
                    "criterion_margin": conf.get("criterion_margin"),
                    "branch_agreement": conf.get("branch_agreement"),
                    "guards_triggered_json": json.dumps(_extract_triggered_guards(reasons), ensure_ascii=False),
                    "review_reasons_json": json.dumps(reasons, ensure_ascii=False),
                    "runtime_ms": round(float(q_ms), 4),
                }
            )

        cfg_total_sec = time.perf_counter() - cfg_t0
        arr_ms = np.asarray(per_query_ms, dtype=np.float64) if per_query_ms else np.asarray([0.0])
        runtime_rows.append(
            {
                "config_id": cfg_id,
                "sample_variant": s_var,
                "rubric_variant": r_var,
                "query_count": len(per_query_ms),
                "retrieval_fusion_total_sec": round(cfg_total_sec, 4),
                "mean_ms_per_query": round(float(np.mean(arr_ms)), 4),
                "median_ms_per_query": round(float(np.median(arr_ms)), 4),
                "p95_ms_per_query": round(float(np.percentile(arr_ms, 95)), 4),
                "embedding_generation_total_sec": round(emb_total_sec, 4),
                "query_cache_hit_rate": round(cache_hit_rate, 4),
            }
        )

    preds_df = pd.DataFrame(all_pred_rows)
    preds_df.to_parquet(run_dir / "predictions_all_runs.parquet", index=False)
    runtime_df = pd.DataFrame(runtime_rows)
    runtime_df.to_csv(run_dir / "runtime_metrics.csv", index=False, encoding="utf-8-sig")

    return {
        "query_count": int(len(query_manifest_df)),
        "configurations_executed": len(BENCHMARK_GRID),
        "sample_corpus_rows_used": int(len(sample_branch.metadata)),
        "rubric_prototypes_used": int(len(rubric_branch.metadata)),
        "embedding_total_sec": round(emb_total_sec, 4),
        "query_cache_hit_rate": round(cache_hit_rate, 4),
        "cache_logs": cache_logs,
        "part7_parameter_verification": part7_audit,
    }
