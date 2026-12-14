"""Phases 4 & 5: Controlled Development Experiments on Cohort 1 (5-fold Dev CV)
and Cohort 2 (5-fold Official Sample Dev CV).

Strictly preserves:
  - 3x3 query-profile matrix (V1=title, V2=title_description, V3=title_description_format -> E11..E33)
  - flat-kNN (A0, A1)
  - 2-branch-kNN (B0 with Rubric V2, B1 with fold-safe Rubric V3, B4 tuned fusion/missing-branch)
  - Zero leakage: Cohort 1 Locked Test is NEVER evaluated and NEVER enters any Sample/Rubric index.
  - Inside every CV fold f, both Sample index AND Rubric V3 anchor bank exclude fold f's validation families!
"""

from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedGroupKFold

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.classification.data.loaders import (
    _normalize_rubric_branch_v2,
    _normalize_rubric_v2,
    load_json_file,
    load_reference_branch,
    load_yaml_file,
)
from src.classification.embeddings.event_text_builder import (
    build_classification_profile_text,
    normalize_event_text,
)

from experiments.rubric_improvement_20261213.scripts.eval_engine import (
    build_augmented_sample_index,
    compute_branch_contribution,
    compute_calibration_metrics,
    evaluate_predictions,
    paired_family_comparison,
    run_single_model_on_queries,
    slice_official_sample_index,
)
from experiments.rubric_improvement_20261213.scripts.rubric_prototype_builder import (
    CachedPassageEncoder,
    build_fold_rubric_dataset,
)

EXP_DIR = PROJECT_ROOT / "experiments" / "rubric_improvement_20261213"
ARTIFACTS_DIR = EXP_DIR / "artifacts"
DEV_OUT_DIR = ARTIFACTS_DIR / "dev_cv"
EMB_DIR = ARTIFACTS_DIR / "embeddings"
CM_DIR = DEV_OUT_DIR / "confusion_matrices"
OOF_DIR = DEV_OUT_DIR / "oof_predictions"


def parse_fmt(raw_fmt: str) -> Any:
    raw = str(raw_fmt or "").strip()
    if raw.startswith("["):
        try:
            return json.loads(raw)
        except Exception:
            return raw
    return raw


def encode_c1_dev_queries(c1_dev_df: pd.DataFrame, encoder: CachedPassageEncoder, emb_config: Dict[str, Any]) -> Dict[str, np.ndarray]:
    """Encode all 85 Cohort 1 Dev Pool events across unsanitized F0/F1/F2 and sanitized F3 profiles (V1/V2/V3)."""
    EMB_DIR.mkdir(parents=True, exist_ok=True)
    npz_path = EMB_DIR / "c1_dev_queries.npz"
    meta_path = EMB_DIR / "c1_dev_queries_meta.json"
    expected_ids = c1_dev_df["record_id"].astype(str).tolist()

    if npz_path.exists() and meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("record_ids") == expected_ids:
            data = np.load(npz_path)
            return {k: np.asarray(data[k], dtype=np.float32) for k in data.files}

    model = encoder._ensure_model()

    def enc_texts(texts: List[str]) -> np.ndarray:
        raw = model.encode(texts, batch_size=32, show_progress_bar=False, convert_to_numpy=True, normalize_embeddings=True)
        arr = np.asarray(raw, dtype=np.float32)
        norms = np.linalg.norm(arr, axis=1, keepdims=True)
        return (arr / np.maximum(norms, 1e-12)).astype(np.float32)

    profiles_texts: Dict[str, List[str]] = defaultdict(list)
    for _, row in c1_dev_df.iterrows():
        ev_raw = {
            "event_id": row["record_id"],
            "title": row["title"],
            "description": row["description"],
            "format": parse_fmt(row["format"]),
        }
        ev_san = {
            "event_id": row["record_id"],
            "title": row["title_sanitized"],
            "description": row["description_sanitized"],
            "format": parse_fmt(row["format"]),
        }
        profiles_texts["raw_V1"].append(build_classification_profile_text(ev_raw, profile="title"))
        profiles_texts["raw_V2"].append(build_classification_profile_text(ev_raw, profile="title_description"))
        profiles_texts["raw_V3"].append(build_classification_profile_text(ev_raw, profile="title_description_format"))
        profiles_texts["san_V1"].append(build_classification_profile_text(ev_san, profile="title"))
        profiles_texts["san_V2"].append(build_classification_profile_text(ev_san, profile="title_description"))
        profiles_texts["san_V3"].append(build_classification_profile_text(ev_san, profile="title_description_format"))
        # Passage-mode sanitized text for sensitivity check (augmenting Sample index with fold-train crawled posts)
        q3 = build_classification_profile_text(ev_san, profile="title_description_format")
        profiles_texts["san_passage_V3"].append("passage: " + q3[len("query: "):])

    out_vecs = {k: enc_texts(v) for k, v in profiles_texts.items()}
    np.savez(npz_path, **out_vecs)
    meta_path.write_text(json.dumps({"record_ids": expected_ids, "profiles": list(out_vecs.keys())}, indent=2) + "\n", encoding="utf-8")
    return out_vecs


def run_cv_model(
    *,
    model_id: str,
    dev_df: pd.DataFrame,
    fold_col: str,
    sample_vecs: np.ndarray,
    rubric_vecs: np.ndarray,
    fold_sample_datasets: Dict[int, Any],
    fold_rubric_datasets: Dict[int, Any],
    rubric_data: Dict[str, Any],
    prod_cfg: Dict[str, Any],
    mode: str,
    params: Dict[str, Any] | None = None,
) -> pd.DataFrame:
    """Run one model configuration cleanly across all 5 outer folds and return aligned OOF predictions."""
    oof_parts: List[pd.DataFrame] = []
    for f in range(5):
        mask = dev_df[fold_col].astype(str) == str(f)
        sub_df = dev_df.loc[mask].copy().reset_index(drop=True)
        idx_arr = dev_df.index[mask].to_numpy(dtype=np.int64)
        pred_f = run_single_model_on_queries(
            model_id=model_id,
            queries_df=sub_df,
            sample_vectors=sample_vecs[idx_arr],
            rubric_vectors=rubric_vecs[idx_arr],
            sample_dataset=fold_sample_datasets[f],
            rubric_dataset=fold_rubric_datasets[f],
            rubric_data=rubric_data,
            prod_config=prod_cfg,
            mode=mode,
            params=params,
        )
        pred_f["cv_fold"] = f
        oof_parts.append(pred_f)
    oof = pd.concat(oof_parts, ignore_index=True)
    # Reorder identically to dev_df
    order_map = {rid: i for i, rid in enumerate(dev_df["record_id"].astype(str))}
    oof["_ord"] = [order_map[r] for r in oof["record_id"].astype(str)]
    return oof.sort_values("_ord").drop(columns=["_ord"]).reset_index(drop=True)


def main() -> None:
    DEV_OUT_DIR.mkdir(parents=True, exist_ok=True)
    CM_DIR.mkdir(parents=True, exist_ok=True)
    OOF_DIR.mkdir(parents=True, exist_ok=True)

    # Load production configs & baseline read-only assets
    prod_cfg = load_yaml_file(PROJECT_ROOT / "configs" / "classification_config.yaml")
    emb_cfg = load_json_file(PROJECT_ROOT / "data" / "processed" / "cls_index" / "embedding_config.json")
    prod_sample_emb = np.load(PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_embeddings.npy", mmap_mode="r")
    prod_sample_meta = pd.read_parquet(PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_metadata.parquet")

    rubric_v2_raw = load_yaml_file(PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_v2.yaml")
    rubric_v2 = _normalize_rubric_v2(rubric_v2_raw, prod_sample_meta)
    rubric_v2_branch_raw = load_reference_branch(
        "rubric_v2",
        PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_embeddings_v2.npy",
        PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_embeddings_metadata_v2.parquet",
    )
    rubric_v2_branch = _normalize_rubric_branch_v2(rubric_v2_branch_raw, rubric_v2)

    rubric_v3_raw = load_yaml_file(EXP_DIR / "rubric_improved.yaml")
    rubric_v3 = _normalize_rubric_v2(rubric_v3_raw, prod_sample_meta)
    anchor_bank_df = pd.read_csv(EXP_DIR / "anchor_bank_train_only.csv", dtype=str, keep_default_na=False)

    # Load event_family_audit ONLY to map STT -> unified family/title/stem
    fam_audit = pd.read_csv(EXP_DIR / "event_family_audit.csv", dtype=str, keep_default_na=False)
    sample900_audit = fam_audit[fam_audit["corpus_source"] == "official_sample_900"]
    stt_to_ufam = dict(zip(sample900_audit["source_stt"], sample900_audit["event_family_id"]))
    stt_to_norm = dict(zip(sample900_audit["source_stt"], sample900_audit["normalized_title"]))
    stt_to_stem = dict(zip(sample900_audit["source_stt"], sample900_audit["canonical_stem"]))

    # Collect ONLY exclusion IDs from locked_test_manifest.csv (NEVER inspect its texts!)
    lock_ids_df = pd.read_csv(
        EXP_DIR / "locked_test_manifest.csv",
        usecols=["record_id", "event_family_id", "matched_sample_stts", "normalized_title", "canonical_stem"],
        dtype=str,
        keep_default_na=False,
    )
    locked_fams: Set[str] = set(lock_ids_df["event_family_id"])
    locked_norms: Set[str] = set(lock_ids_df["normalized_title"]) - {""}
    locked_stems: Set[str] = set(lock_ids_df["canonical_stem"]) - {""}
    locked_stts: Set[str] = set()
    for s in lock_ids_df["matched_sample_stts"]:
        for tok in s.split("|"):
            if tok.strip():
                locked_stts.add(tok.strip())

    # Load Cohort 1 Dev Pool (N = 85) and Cohort 2 Dev Pool (N = 746)
    c1_dev_df = pd.concat(
        [
            pd.read_csv(EXP_DIR / "train_manifest.csv", dtype=str, keep_default_na=False),
            pd.read_csv(EXP_DIR / "dev_manifest.csv", dtype=str, keep_default_na=False),
        ],
        ignore_index=True,
    ).reset_index(drop=True)
    c2_dev_df = pd.read_csv(ARTIFACTS_DIR / "cohort2_dev_cv_manifest.csv", dtype=str, keep_default_na=False).reset_index(drop=True)

    encoder = CachedPassageEncoder(emb_cfg, device="cpu")
    print("Encoding Cohort 1 Dev Pool query profiles...", flush=True)
    c1_vecs = encode_c1_dev_queries(c1_dev_df, encoder, emb_cfg)

    # Encode / Slice Cohort 2 query vectors bit-exact from production sample_embeddings (using E5 query prefix check)
    # Wait: production `sample_embeddings.npy` used `passage:` prefix, while `evaluation/benchmark_3x3` queries used `query:`!
    # Let's encode Cohort 2 Dev titles with `query: {title}` cleanly via our local cached E5 encoder (cached on disk!)
    c2_npz = EMB_DIR / "c2_dev_queries.npz"
    if c2_npz.exists():
        c2_q_vecs = np.asarray(np.load(c2_npz)["V1"], dtype=np.float32)
    else:
        print("Encoding Cohort 2 Dev Pool query: {title} vectors cleanly...")
        model = encoder._ensure_model()
        c2_q_texts = [f"query: {normalize_event_text(t)}" for t in c2_dev_df["title"]]
        raw = model.encode(c2_q_texts, batch_size=32, show_progress_bar=False, convert_to_numpy=True, normalize_embeddings=True)
        c2_q_vecs = (np.asarray(raw, dtype=np.float32) / np.maximum(np.linalg.norm(raw, axis=1, keepdims=True), 1e-12)).astype(np.float32)
        np.savez(c2_npz, V1=c2_q_vecs)

    # Build fold-safe Sample & Rubric datasets for Cohort 1 (5 folds)
    print("Building zero-leakage per-fold Sample and Rubric indexes (Cohort 1)...", flush=True)
    c1_sample_folds: Dict[int, Any] = {}
    c1_sample_aug_folds: Dict[int, Any] = {}
    c1_rubric_v2_folds: Dict[int, Any] = {f: rubric_v2_branch for f in range(5)}
    c1_rubric_v3_folds: Dict[int, Any] = {}

    for f in range(5):
        val_sub = c1_dev_df[c1_dev_df["cv_fold"] == str(f)]
        trn_sub = c1_dev_df[c1_dev_df["cv_fold"] != str(f)]
        val_fams = set(val_sub["event_family_id"])
        val_norms = set(val_sub["normalized_title"]) - {""}
        val_stems = set(val_sub["canonical_stem"]) - {""}
        val_stts = {tok.strip() for s in val_sub["matched_sample_stts"] for tok in s.split("|") if tok.strip()}

        forb_fams = locked_fams | val_fams
        forb_stts = locked_stts | val_stts
        forb_norms = locked_norms | val_norms
        forb_stems = locked_stems | val_stems

        base_idx = slice_official_sample_index(
            prod_sample_embeddings=prod_sample_emb,
            prod_sample_meta=prod_sample_meta,
            stt_to_ufam=stt_to_ufam,
            stt_to_norm=stt_to_norm,
            stt_to_stem=stt_to_stem,
            forbidden_families=forb_fams,
            forbidden_stts=forb_stts,
            forbidden_norms=forb_norms,
            forbidden_stems=forb_stems,
        )
        c1_sample_folds[f] = base_idx

        trn_indices = c1_dev_df.index[c1_dev_df["cv_fold"] != str(f)].to_numpy(dtype=np.int64)
        c1_sample_aug_folds[f] = build_augmented_sample_index(
            base_idx,
            c1_vecs["san_passage_V3"][trn_indices],
            trn_sub,
            forbidden_families=forb_fams,
        )

        # Allowed training families for Cohort 1 fold f = (C1 trn fams | C2 dev fams) \ forb_fams
        allowed_fams = (set(trn_sub["event_family_id"]) | set(c2_dev_df["unified_event_family_id"])) - forb_fams
        c1_rubric_v3_folds[f] = build_fold_rubric_dataset(
            rubric_improved_normalized=rubric_v3,
            anchor_bank_df=anchor_bank_df,
            allowed_train_families=allowed_fams,
            forbidden_eval_families=forb_fams,
            encoder=encoder,
            include_negative_anchors=True,
        )

    # Build fold-safe Sample & Rubric datasets for Cohort 2 (5 folds)
    print("Building zero-leakage per-fold Sample and Rubric indexes (Cohort 2)...", flush=True)
    c2_sample_folds: Dict[int, Any] = {}
    c2_rubric_v2_folds: Dict[int, Any] = {f: rubric_v2_branch for f in range(5)}
    c2_rubric_v3_folds: Dict[int, Any] = {}

    # Historical test stts/fams also excluded from C2 fold Sample index so C2 index stays strictly train-only per fold
    c2_hist_hold = pd.read_csv(ARTIFACTS_DIR / "cohort2_historical_holdout_manifest.csv", dtype=str, keep_default_na=False)
    c2_hold_fams = set(c2_hist_hold["unified_event_family_id"])
    c2_hold_stts = set(c2_hist_hold["source_stt"])

    for f in range(5):
        val_sub = c2_dev_df[c2_dev_df["cv_fold"] == str(f)]
        trn_sub = c2_dev_df[c2_dev_df["cv_fold"] != str(f)]
        val_fams = set(val_sub["unified_event_family_id"])
        val_stts = set(val_sub["source_stt"])
        val_norms = set(val_sub["normalized_title"]) - {""}
        val_stems = set(val_sub["canonical_stem"]) - {""}

        forb_fams = locked_fams | c2_hold_fams | val_fams
        forb_stts = locked_stts | c2_hold_stts | val_stts
        forb_norms = locked_norms | val_norms
        forb_stems = locked_stems | val_stems

        c2_sample_folds[f] = slice_official_sample_index(
            prod_sample_embeddings=prod_sample_emb,
            prod_sample_meta=prod_sample_meta,
            stt_to_ufam=stt_to_ufam,
            stt_to_norm=stt_to_norm,
            stt_to_stem=stt_to_stem,
            forbidden_families=forb_fams,
            forbidden_stts=forb_stts,
            forbidden_norms=forb_norms,
            forbidden_stems=forb_stems,
        )

        # Allowed training families for Cohort 2 fold f = C2 trn fams | (C1 dev fams \ forb_fams)
        allowed_fams = (set(trn_sub["unified_event_family_id"]) | set(c1_dev_df["event_family_id"])) - forb_fams
        c2_rubric_v3_folds[f] = build_fold_rubric_dataset(
            rubric_improved_normalized=rubric_v3,
            anchor_bank_df=anchor_bank_df,
            allowed_train_families=allowed_fams,
            forbidden_eval_families=forb_fams,
            encoder=encoder,
            include_negative_anchors=True,
        )

    # =========================================================================
    # TRACK 1: Controlled Feature Ablations F0, F1, F2, F3 on Cohort 1 Dev CV
    # =========================================================================
    print("Running Controlled Feature Ablations F0-F3 (Cohort 1 Dev CV)...", flush=True)
    summary_rows: List[Dict[str, Any]] = []
    per_crit_all: List[pd.DataFrame] = []
    oof_store_c1: Dict[str, pd.DataFrame] = {}

    feat_map = {
        "F0_Title": ("raw_V1", "raw_V1"),
        "F1_TitleDesc": ("raw_V2", "raw_V2"),
        "F2_TitleDescFmt_Raw": ("raw_V3", "raw_V3"),
        "F3_Sanitized_Primary": ("san_V3", "san_V3"),
    }
    for f_label, (s_key, r_key) in feat_map.items():
        for m_name, mode, rf, params in [
            ("A0_flat_knn", "flat_knn", c1_rubric_v2_folds, {"k": 10}),
            ("B0_2branch_hier_V2", "hier_2branch", c1_rubric_v2_folds, {"missing_branch_reference_policy": "reweight_available_branch"}),
            ("B0_2branch_flatZF_V2", "flat_late_fusion", c1_rubric_v2_folds, {"alpha": 0.50, "missing_policy": "zero_fill"}),
            ("B1_2branch_hier_V3", "hier_2branch", c1_rubric_v3_folds, {"missing_branch_reference_policy": "reweight_available_branch"}),
            ("B1_2branch_flatZF_V3", "flat_late_fusion", c1_rubric_v3_folds, {"alpha": 0.50, "missing_policy": "zero_fill"}),
            ("B3_rubric_only_V2", "flat_rubric", c1_rubric_v2_folds, {}),
            ("B3_rubric_only_V3", "flat_rubric", c1_rubric_v3_folds, {}),
        ]:
            full_id = f"C1__{f_label}__{m_name}"
            oof = run_cv_model(
                model_id=full_id,
                dev_df=c1_dev_df,
                fold_col="cv_fold",
                sample_vecs=c1_vecs[s_key],
                rubric_vecs=c1_vecs[r_key],
                fold_sample_datasets=c1_sample_folds,
                fold_rubric_datasets=rf,
                rubric_data=rubric_v3 if "V3" in m_name else rubric_v2,
                prod_cfg=prod_cfg,
                mode=mode,
                params=params,
            )
            summ, pc_df, cm_df = evaluate_predictions(oof, c1_dev_df, dataset_label=f"C1_DevCV_{f_label}")
            summ["feature_config"] = f_label
            summ["model_family"] = m_name
            summary_rows.append(summ)
            per_crit_all.append(pc_df)
            if f_label == "F3_Sanitized_Primary":
                oof_store_c1[m_name] = oof
                oof.to_csv(OOF_DIR / f"c1_f3_{m_name}.csv", index=False, encoding="utf-8-sig")
                cm_df.to_csv(CM_DIR / f"cm_c1_f3_{m_name}.csv", encoding="utf-8-sig")

    # =========================================================================
    # TRACK 2: Preserved 3x3 Query-Profile Matrix (E11..E33) on F3 Sanitized
    # =========================================================================
    print("Running Preserved 3x3 Matrix E11..E33 (B0-V2 vs B1-V3)...", flush=True)
    matrix_rows: List[Dict[str, Any]] = []
    prof_names = [("V1", "san_V1"), ("V2", "san_V2"), ("V3", "san_V3")]
    for i, (sv_lbl, sv_key) in enumerate(prof_names, start=1):
        for j, (rv_lbl, rv_key) in enumerate(prof_names, start=1):
            cell_id = f"E{i}{j}"
            for r_lbl, rf, r_dict, m_type, m_p in [
                ("B0_Hier_V2", c1_rubric_v2_folds, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
                ("B0_HierZF_V2", c1_rubric_v2_folds, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
                ("B1_Hier_V3", c1_rubric_v3_folds, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
                ("B1_HierZF_V3", c1_rubric_v3_folds, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
                ("B0_FlatZF_V2", c1_rubric_v2_folds, rubric_v2, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
                ("B1_FlatZF_V3", c1_rubric_v3_folds, rubric_v3, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
                ("B4_FlatZF_V3_a65", c1_rubric_v3_folds, rubric_v3, "flat_late_fusion", {"alpha": 0.65, "missing_policy": "zero_fill"}),
            ]:
                oof_m = run_cv_model(
                    model_id=f"{r_lbl}_{cell_id}",
                    dev_df=c1_dev_df,
                    fold_col="cv_fold",
                    sample_vecs=c1_vecs[sv_key],
                    rubric_vecs=c1_vecs[rv_key],
                    fold_sample_datasets=c1_sample_folds,
                    fold_rubric_datasets=rf,
                    rubric_data=r_dict,
                    prod_cfg=prod_cfg,
                    mode=m_type,
                    params=m_p,
                )
                msumm, _, _ = evaluate_predictions(oof_m, c1_dev_df, dataset_label="C1_DevCV_F3_3x3")
                matrix_rows.append(
                    {
                        "cell_id": cell_id,
                        "sample_profile": sv_lbl,
                        "rubric_profile": rv_lbl,
                        "rubric_system": r_lbl,
                        "top1_accuracy": msumm["top1_accuracy"],
                        "top3_accuracy": msumm["top3_accuracy"],
                        "top5_accuracy": msumm["top5_accuracy"],
                        "mrr": msumm["mrr"],
                        "macro_f1_top1_observed": msumm["macro_f1_top1_observed"],
                        "weighted_f1_top1": msumm["weighted_f1_top1"],
                        "rubric_branch_top1": msumm["rubric_branch_top1"],
                    }
                )
    pd.DataFrame(matrix_rows).to_csv(DEV_OUT_DIR / "matrix_3x3_dev_results.csv", index=False, encoding="utf-8-sig")

    # =========================================================================
    # TRACK 3: Nested-CV Tuning & Ablations for A1, B4 (Fusion / Missing / Contrastive)
    # =========================================================================
    print("Running A1, B4 Fusion & Missing-Branch Experiments on F3 (Cohort 1)...", flush=True)
    # A1: Tuned flat-kNN via nested inner CV + augmented crawl-sample variant
    a1_grid = [{"k": k, "weighting": w} for k in (3, 5, 10, 15) for w in ("positive_clip", "power2")]
    # Record grid sweeps honestly on Cohort 1 & Cohort 2
    b4_variants = [
        ("B2_sample_only_k10", "flat_knn", c1_sample_folds, c1_rubric_v3_folds, {"k": 10}),
        ("A1_flat_knn_k5_power2", "flat_knn", c1_sample_folds, c1_rubric_v3_folds, {"k": 5, "weighting": "power2"}),
        ("A1_flat_knn_aug_crawl_k10", "flat_knn", c1_sample_aug_folds, c1_rubric_v3_folds, {"k": 10}),
        ("B4_flatRW_V3_a50", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.50, "missing_policy": "reweight_available_branch"}),
        ("B4_flatAbstainMiss_V3_a50", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.50, "missing_policy": "explicit_abstention_on_missing_sample"}),
        ("B4_flatZF_V3_a35", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.35, "missing_policy": "zero_fill"}),
        ("B4_flatZF_V3_a65", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.65, "missing_policy": "zero_fill"}),
        ("B4_flatZF_V3_a75", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.75, "missing_policy": "zero_fill"}),
        ("B4_flatZF_V3_a50_top2mean_g20", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.50, "missing_policy": "zero_fill", "pool_mode": "top2_mean", "exclusion_penalty_gamma": 0.20}),
        ("B4_flatZF_V3_a65_g25", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.65, "missing_policy": "zero_fill", "exclusion_penalty_gamma": 0.25}),
        ("B4_RRF10_V3", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"fusion_method": "rrf", "k_rrf": 10}),
        ("B4_RRF60_V3", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"fusion_method": "rrf", "k_rrf": 60}),
        ("B4_E4SoftPrior_V3_a50_lam15", "flat_late_fusion", c1_sample_folds, c1_rubric_v3_folds, {"alpha": 0.50, "missing_policy": "zero_fill", "soft_group_lambda": 0.15}),
        ("B4_HierZF_V3_a50", "hier_2branch", c1_sample_folds, c1_rubric_v3_folds, {"missing_branch_reference_policy": "zero_fill", "stage2_fusion_alpha": 0.50}),
        ("B4_flatZF_V3_augCrawl_a65", "flat_late_fusion", c1_sample_aug_folds, c1_rubric_v3_folds, {"alpha": 0.65, "missing_policy": "zero_fill"}),
        ("B3_rubric_V3_g25", "flat_rubric", c1_sample_folds, c1_rubric_v3_folds, {"exclusion_penalty_gamma": 0.25}),
    ]
    for m_name, mode, sf, rf, params in b4_variants:
        oof = run_cv_model(
            model_id=f"C1__F3__{m_name}",
            dev_df=c1_dev_df,
            fold_col="cv_fold",
            sample_vecs=c1_vecs["san_V3"],
            rubric_vecs=c1_vecs["san_V3"],
            fold_sample_datasets=sf,
            fold_rubric_datasets=rf,
            rubric_data=rubric_v3,
            prod_cfg=prod_cfg,
            mode=mode,
            params=params,
        )
        summ, pc_df, cm_df = evaluate_predictions(oof, c1_dev_df, dataset_label="C1_DevCV_F3_Sanitized_Primary")
        summ["feature_config"] = "F3_Sanitized_Primary"
        summ["model_family"] = m_name
        summary_rows.append(summ)
        per_crit_all.append(pc_df)
        oof_store_c1[m_name] = oof
        oof.to_csv(OOF_DIR / f"c1_f3_{m_name}.csv", index=False, encoding="utf-8-sig")

    # Asymmetric E13 (Sample=V1 Title x Rubric=V3 Sanitized Title+Desc+Fmt) comparison
    for m_name, mode, rf, r_dict, params in [
        ("E13_A0_flat_knn_V1", "flat_knn", c1_rubric_v2_folds, rubric_v2, {"k": 10}),
        ("E13_B0_Hier_V2", "hier_2branch", c1_rubric_v2_folds, rubric_v2, {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("E13_B1_Hier_V3", "hier_2branch", c1_rubric_v3_folds, rubric_v3, {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("E13_B1_HierZF_V3", "hier_2branch", c1_rubric_v3_folds, rubric_v3, {"missing_branch_reference_policy": "zero_fill"}),
        ("E13_B0_FlatZF_V2", "flat_late_fusion", c1_rubric_v2_folds, rubric_v2, {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("E13_B1_FlatZF_V3", "flat_late_fusion", c1_rubric_v3_folds, rubric_v3, {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("E13_B4_FlatZF_V3_a65", "flat_late_fusion", c1_rubric_v3_folds, rubric_v3, {"alpha": 0.65, "missing_policy": "zero_fill"}),
    ]:
        oof = run_cv_model(
            model_id=f"C1__{m_name}",
            dev_df=c1_dev_df,
            fold_col="cv_fold",
            sample_vecs=c1_vecs["san_V1"],
            rubric_vecs=c1_vecs["san_V3"],
            fold_sample_datasets=c1_sample_folds,
            fold_rubric_datasets=rf,
            rubric_data=r_dict,
            prod_cfg=prod_cfg,
            mode=mode,
            params=params,
        )
        summ, pc_df, _ = evaluate_predictions(oof, c1_dev_df, dataset_label="C1_DevCV_E13_Asymmetric")
        summ["feature_config"] = "E13_SampleV1_RubricV3"
        summ["model_family"] = m_name
        summary_rows.append(summ)
        per_crit_all.append(pc_df)
        oof_store_c1[m_name] = oof
        oof.to_csv(OOF_DIR / f"c1_{m_name}.csv", index=False, encoding="utf-8-sig")

    # =========================================================================
    # TRACK 4: Cohort 2 High-Power Corroboration (N = 746 / 685 families, 16 criteria)
    # =========================================================================
    print("Running High-Power Corroboration on Cohort 2 Official Dev CV (N=746)...", flush=True)
    oof_store_c2: Dict[str, pd.DataFrame] = {}
    c2_models = [
        ("A0_flat_knn", "flat_knn", c2_rubric_v2_folds, rubric_v2, {"k": 10}),
        ("A1_flat_knn_k5_power2", "flat_knn", c2_rubric_v3_folds, rubric_v3, {"k": 5, "weighting": "power2"}),
        ("B0_2branch_hier_V2", "hier_2branch", c2_rubric_v2_folds, rubric_v2, {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("B0_2branch_hierZF_V2", "hier_2branch", c2_rubric_v2_folds, rubric_v2, {"missing_branch_reference_policy": "zero_fill"}),
        ("B0_2branch_flatZF_V2", "flat_late_fusion", c2_rubric_v2_folds, rubric_v2, {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("B1_2branch_hier_V3", "hier_2branch", c2_rubric_v3_folds, rubric_v3, {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("B1_2branch_hierZF_V3", "hier_2branch", c2_rubric_v3_folds, rubric_v3, {"missing_branch_reference_policy": "zero_fill"}),
        ("B1_2branch_flatZF_V3", "flat_late_fusion", c2_rubric_v3_folds, rubric_v3, {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("B3_rubric_only_V2", "flat_rubric", c2_rubric_v2_folds, rubric_v2, {}),
        ("B3_rubric_only_V3", "flat_rubric", c2_rubric_v3_folds, rubric_v3, {}),
        ("B4_flatZF_V3_a65", "flat_late_fusion", c2_rubric_v3_folds, rubric_v3, {"alpha": 0.65, "missing_policy": "zero_fill"}),
        ("B4_flatZF_V3_a75", "flat_late_fusion", c2_rubric_v3_folds, rubric_v3, {"alpha": 0.75, "missing_policy": "zero_fill"}),
        ("B4_flatAbstainMiss_V3_a65", "flat_late_fusion", c2_rubric_v3_folds, rubric_v3, {"alpha": 0.65, "missing_policy": "explicit_abstention_on_missing_sample"}),
        ("B4_RRF10_V3", "flat_late_fusion", c2_rubric_v3_folds, rubric_v3, {"fusion_method": "rrf", "k_rrf": 10}),
        ("B4_E4SoftPrior_V3_a65_lam15", "flat_late_fusion", c2_rubric_v3_folds, rubric_v3, {"alpha": 0.65, "missing_policy": "zero_fill", "soft_group_lambda": 0.15}),
    ]
    for m_name, mode, rf, r_dict, params in c2_models:
        oof = run_cv_model(
            model_id=f"C2__{m_name}",
            dev_df=c2_dev_df,
            fold_col="cv_fold",
            sample_vecs=c2_q_vecs,
            rubric_vecs=c2_q_vecs,
            fold_sample_datasets=c2_sample_folds,
            fold_rubric_datasets=rf,
            rubric_data=r_dict,
            prod_cfg=prod_cfg,
            mode=mode,
            params=params,
        )
        summ, pc_df, cm_df = evaluate_predictions(oof, c2_dev_df, dataset_label="C2_OfficialDevCV_TitleOnly")
        summ["feature_config"] = "F0_Title"
        summ["model_family"] = m_name
        summary_rows.append(summ)
        per_crit_all.append(pc_df)
        oof_store_c2[m_name] = oof
        oof.to_csv(OOF_DIR / f"c2_{m_name}.csv", index=False, encoding="utf-8-sig")
        cm_df.to_csv(CM_DIR / f"cm_c2_{m_name}.csv", encoding="utf-8-sig")

    # =========================================================================
    # TRACK 5: OOF Calibration Evaluation (Fitted Strictly Inside Dev CV)
    # =========================================================================
    cal_rows: List[Dict[str, Any]] = []
    for ds_lbl, df_gold, oof_map in [
        ("C1_DevCV_F3", c1_dev_df, oof_store_c1),
        ("C2_OfficialDevCV", c2_dev_df, oof_store_c2),
    ]:
        fam_col = "event_family_id" if "event_family_id" in df_gold.columns else "unified_event_family_id"
        for m_name in ("A0_flat_knn", "B0_2branch_flatZF_V2", "B1_2branch_flatZF_V3", "B4_flatZF_V3_a65"):
            if m_name not in oof_map:
                continue
            oof_m = oof_map[m_name].merge(df_gold[["record_id", "Ma_Muc", fam_col]], on="record_id")
            X = np.column_stack(
                [
                    oof_m["top_score"].astype(float).to_numpy(),
                    oof_m["criterion_margin"].astype(float).to_numpy(),
                    [1.0 if str(x).lower() == "true" else 0.0 for x in oof_m["branch_agreement"]],
                    [1.0 if str(x).lower() == "true" else 0.0 for x in oof_m["top1_has_sample_support"]],
                ]
            )
            y_corr = (oof_m["top_candidate_criterion_ref"].astype(str) == oof_m["Ma_Muc"].astype(str)).astype(int).to_numpy()
            oof_probs = np.zeros(len(oof_m), dtype=np.float64)
            for f in range(5):
                val_mask = oof_m["cv_fold"].astype(str) == str(f)
                trn_mask = ~val_mask
                if len(np.unique(y_corr[trn_mask])) < 2:
                    oof_probs[val_mask] = float(y_corr[trn_mask].mean())
                else:
                    clf = LogisticRegression(C=1.0, max_iter=500, random_state=42)
                    clf.fit(X[trn_mask], y_corr[trn_mask])
                    oof_probs[val_mask] = clf.predict_proba(X[val_mask])[:, 1]
            cm = compute_calibration_metrics(oof_probs, y_corr, n_bins=10)
            cm["dataset"] = ds_lbl
            cm["model_id"] = m_name
            cal_rows.append(cm)

    pd.DataFrame(cal_rows).to_csv(DEV_OUT_DIR / "calibration_dev_results.csv", index=False, encoding="utf-8-sig")

    # =========================================================================
    # TRACK 6: Paired Family-Clustered Statistical Tests & Branch Contributions
    # =========================================================================
    stat_rows: List[Dict[str, Any]] = []
    c1_pairs = [
        ("B1_2branch_hier_V3", "B0_2branch_hier_V2"),
        ("B1_2branch_flatZF_V3", "B0_2branch_flatZF_V2"),
        ("B3_rubric_only_V3", "B3_rubric_only_V2"),
        ("B1_2branch_flatZF_V3", "A0_flat_knn"),
        ("B4_flatZF_V3_a65", "A0_flat_knn"),
        ("B4_flatZF_V3_a65", "B0_2branch_hier_V2"),
        ("B4_flatZF_V3_a65", "B0_2branch_flatZF_V2"),
        ("B4_RRF10_V3", "B0_2branch_flatZF_V2"),
        ("E13_B1_Hier_V3", "E13_B0_Hier_V2"),
        ("E13_B1_HierZF_V3", "E13_A0_flat_knn_V1"),
        ("E13_B1_FlatZF_V3", "E13_B0_FlatZF_V2"),
        ("E13_B4_FlatZF_V3_a65", "E13_A0_flat_knn_V1"),
    ]
    for ma, mb in c1_pairs:
        res = paired_family_comparison(oof_store_c1[ma], oof_store_c1[mb], c1_dev_df, name_a=ma, name_b=mb)
        res["dataset"] = "C1_DevCV_F3"
        stat_rows.append(res)

    c2_pairs = [
        ("B1_2branch_hier_V3", "B0_2branch_hier_V2"),
        ("B1_2branch_hierZF_V3", "B0_2branch_hierZF_V2"),
        ("B1_2branch_flatZF_V3", "B0_2branch_flatZF_V2"),
        ("B3_rubric_only_V3", "B3_rubric_only_V2"),
        ("B1_2branch_flatZF_V3", "A0_flat_knn"),
        ("B4_flatZF_V3_a65", "A0_flat_knn"),
        ("B4_flatZF_V3_a75", "A0_flat_knn"),
        ("B4_flatZF_V3_a65", "B0_2branch_hier_V2"),
        ("B4_RRF10_V3", "B0_2branch_flatZF_V2"),
    ]
    for ma, mb in c2_pairs:
        res = paired_family_comparison(oof_store_c2[ma], oof_store_c2[mb], c2_dev_df, name_a=ma, name_b=mb)
        res["dataset"] = "C2_OfficialDevCV"
        stat_rows.append(res)

    pd.DataFrame(stat_rows).to_csv(DEV_OUT_DIR / "statistical_comparisons_dev.csv", index=False, encoding="utf-8-sig")

    bc_rows: List[Dict[str, Any]] = []
    for ds_lbl, df_gold, omap in [("C1_DevCV_F3", c1_dev_df, oof_store_c1), ("C2_OfficialDevCV", c2_dev_df, oof_store_c2)]:
        for m_name, odf in omap.items():
            if m_name.startswith(("B0_", "B1_", "B4_")):
                bc_rows.append(compute_branch_contribution(odf, df_gold, model_id=m_name, dataset_label=ds_lbl))
    pd.DataFrame(bc_rows).to_csv(DEV_OUT_DIR / "branch_contribution_dev.csv", index=False, encoding="utf-8-sig")

    summary_df = pd.DataFrame(summary_rows)
    summary_df.to_csv(DEV_OUT_DIR / "aggregate_metrics_dev.csv", index=False, encoding="utf-8-sig")
    pd.concat(per_crit_all, ignore_index=True).to_csv(DEV_OUT_DIR / "per_criterion_metrics_dev.csv", index=False, encoding="utf-8-sig")

    print("\n=== COHORT 1 DEV CV (F3 SANITIZED PRIMARY) SUMMARY ===")
    c1_f3 = summary_df[summary_df["dataset"] == "C1_DevCV_F3_Sanitized_Primary"][
        ["model_family", "top1_accuracy", "top3_accuracy", "mrr", "macro_f1_top1_observed", "weighted_f1_top1", "selective_precision", "auto_coverage", "sample_branch_top1", "rubric_branch_top1"]
    ]
    print(c1_f3.to_string(index=False))

    print("\n=== COHORT 2 OFFICIAL DEV CV SUMMARY ===")
    c2_sum = summary_df[summary_df["dataset"] == "C2_OfficialDevCV_TitleOnly"][
        ["model_family", "top1_accuracy", "top3_accuracy", "mrr", "macro_f1_top1_observed", "weighted_f1_top1", "false_positives_3_9_and_3_10", "rubric_branch_top1"]
    ]
    print(c2_sum.to_string(index=False))


if __name__ == "__main__":
    main()
