"""Phases 8 & 9: Artifact Freeze and Single Untouched Locked Test Evaluation.

Phase 8 (Freeze):
  - Writes frozen configs directly under experiments/rubric_improvement_20261213/:
      flat_knn_config.json
      two_branch_knn_config.json
      experiment_config.json
      freeze_manifest.json
  - Builds frozen Rubric v3.1 embeddings strictly from Development Pool families ONLY
    (asserting 0 overlap with locked_test_manifest.csv families).
  - Slices frozen Sample embeddings bit-exact excluding ALL Locked Test families/STTs/titles/stems.
  - Fits frozen Logistic confidence calibrator strictly on Dev OOF outputs.

Phase 9 (Single Final Evaluation):
  - Evaluates the frozen system ONCE on locked_test_manifest.csv (N=19 / 19 families),
    including F0-F3 feature ablations, full 3x3 matrix (E11..E33), E13 asymmetric comparison,
    calibration metrics, paired family-clustered bootstrap, and branch contribution analysis.
  - Runs ONE frozen secondary consistency check on artifacts/cohort2_historical_holdout_manifest.csv
    (N=134, explicitly marked HISTORICALLY_OBSERVED_NOT_INDEPENDENT).
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Set

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.classification.data.loaders import (
    _normalize_rubric_branch_v2,
    _normalize_rubric_v2,
    load_json_file,
    load_reference_branch,
    load_yaml_file,
    sha256_file,
)
from src.classification.embeddings.event_text_builder import (
    build_classification_profile_text,
    normalize_event_text,
)

from experiments.rubric_improvement_20261213.scripts.eval_engine import (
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
LOCK_OUT_DIR = ARTIFACTS_DIR / "locked_test"
CM_LOCK_DIR = LOCK_OUT_DIR / "confusion_matrices"
PRED_LOCK_DIR = LOCK_OUT_DIR / "predictions"
EMB_DIR = ARTIFACTS_DIR / "embeddings"
RANDOM_SEED = 42


def parse_fmt(raw_fmt: str) -> Any:
    raw = str(raw_fmt or "").strip()
    if raw.startswith("["):
        try:
            return json.loads(raw)
        except Exception:
            return raw
    return raw


def fit_dev_calibrator(dev_oof_path: Path, dev_gold_df: pd.DataFrame) -> LogisticRegression:
    oof_df = pd.read_csv(dev_oof_path, dtype=str, keep_default_na=False)
    m = oof_df.merge(dev_gold_df[["record_id", "Ma_Muc"]], on="record_id", how="inner")
    X = np.column_stack(
        [
            m["top_score"].astype(float).to_numpy(),
            m["criterion_margin"].astype(float).to_numpy(),
            [1.0 if str(x).lower() == "true" else 0.0 for x in m["branch_agreement"]],
            [1.0 if str(x).lower() == "true" else 0.0 for x in m["top1_has_sample_support"]],
        ]
    )
    y = (m["top_candidate_criterion_ref"].astype(str) == m["Ma_Muc"].astype(str)).astype(int).to_numpy()
    clf = LogisticRegression(C=1.0, max_iter=500, random_state=RANDOM_SEED)
    clf.fit(X, y)
    return clf


def main() -> None:
    LOCK_OUT_DIR.mkdir(parents=True, exist_ok=True)
    CM_LOCK_DIR.mkdir(parents=True, exist_ok=True)
    PRED_LOCK_DIR.mkdir(parents=True, exist_ok=True)

    # =========================================================================
    # PHASE 8: FREEZE ALL ARTIFACTS BEFORE LOADING LOCKED TEST TEXTS
    # =========================================================================
    prod_cfg = load_yaml_file(PROJECT_ROOT / "configs" / "classification_config.yaml")
    emb_cfg = load_json_file(PROJECT_ROOT / "data" / "processed" / "cls_index" / "embedding_config.json")
    prod_sample_emb = np.load(PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_embeddings.npy", mmap_mode="r")
    prod_sample_meta = pd.read_parquet(PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_metadata.parquet")

    rubric_v2_raw = load_yaml_file(PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_v2.yaml")
    rubric_v2 = _normalize_rubric_v2(rubric_v2_raw, prod_sample_meta)
    rubric_v2_branch = _normalize_rubric_branch_v2(
        load_reference_branch(
            "rubric_v2",
            PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_embeddings_v2.npy",
            PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_embeddings_metadata_v2.parquet",
        ),
        rubric_v2,
    )

    rubric_v3_raw = load_yaml_file(EXP_DIR / "rubric_improved.yaml")
    rubric_v3 = _normalize_rubric_v2(rubric_v3_raw, prod_sample_meta)
    anchor_bank_df = pd.read_csv(EXP_DIR / "anchor_bank_train_only.csv", dtype=str, keep_default_na=False)

    # Load Dev manifests and ONLY exclusion IDs of Locked Test & Historical Holdout for freezing
    c1_dev_df = pd.concat(
        [
            pd.read_csv(EXP_DIR / "train_manifest.csv", dtype=str, keep_default_na=False),
            pd.read_csv(EXP_DIR / "dev_manifest.csv", dtype=str, keep_default_na=False),
        ],
        ignore_index=True,
    )
    c2_dev_df = pd.read_csv(ARTIFACTS_DIR / "cohort2_dev_cv_manifest.csv", dtype=str, keep_default_na=False)
    c2_hist_hold = pd.read_csv(ARTIFACTS_DIR / "cohort2_historical_holdout_manifest.csv", dtype=str, keep_default_na=False)

    lock_ids_df = pd.read_csv(
        EXP_DIR / "locked_test_manifest.csv",
        usecols=["record_id", "event_family_id", "matched_sample_stts", "normalized_title", "canonical_stem"],
        dtype=str,
        keep_default_na=False,
    )
    locked_fams: Set[str] = set(lock_ids_df["event_family_id"])
    locked_norms: Set[str] = set(lock_ids_df["normalized_title"]) - {""}
    locked_stems: Set[str] = set(lock_ids_df["canonical_stem"]) - {""}
    locked_stts: Set[str] = {tok.strip() for s in lock_ids_df["matched_sample_stts"] for tok in s.split("|") if tok.strip()}

    c2_hold_fams = set(c2_hist_hold["unified_event_family_id"])
    c2_hold_stts = set(c2_hist_hold["source_stt"])
    c2_hold_norms = set(c2_hist_hold["normalized_title"]) - {""}
    c2_hold_stems = set(c2_hist_hold["canonical_stem"]) - {""}

    fam_audit = pd.read_csv(EXP_DIR / "event_family_audit.csv", dtype=str, keep_default_na=False)
    sample900_audit = fam_audit[fam_audit["corpus_source"] == "official_sample_900"]
    stt_to_ufam = dict(zip(sample900_audit["source_stt"], sample900_audit["event_family_id"]))
    stt_to_norm = dict(zip(sample900_audit["source_stt"], sample900_audit["normalized_title"]))
    stt_to_stem = dict(zip(sample900_audit["source_stt"], sample900_audit["canonical_stem"]))

    # Freeze Dev-only Sample index (for C1 Locked Test: excludes C1 Locked Test families/STTs/titles)
    frozen_c1_sample = slice_official_sample_index(
        prod_sample_embeddings=prod_sample_emb,
        prod_sample_meta=prod_sample_meta,
        stt_to_ufam=stt_to_ufam,
        stt_to_norm=stt_to_norm,
        stt_to_stem=stt_to_stem,
        forbidden_families=locked_fams,
        forbidden_stts=locked_stts,
        forbidden_norms=locked_norms,
        forbidden_stems=locked_stems,
    )

    # Freeze Dev-only Sample index for C2 Historical Holdout check (excludes BOTH C1 Locked Test and C2 Hist Holdout)
    frozen_c2_sample = slice_official_sample_index(
        prod_sample_embeddings=prod_sample_emb,
        prod_sample_meta=prod_sample_meta,
        stt_to_ufam=stt_to_ufam,
        stt_to_norm=stt_to_norm,
        stt_to_stem=stt_to_stem,
        forbidden_families=locked_fams | c2_hold_fams,
        forbidden_stts=locked_stts | c2_hold_stts,
        forbidden_norms=locked_norms | c2_hold_norms,
        forbidden_stems=locked_stems | c2_hold_stems,
    )

    # Freeze Dev-only Rubric v3.1 embeddings (strictly Dev Pool families; 0 Locked Test, 0 Hist Holdout)
    encoder = CachedPassageEncoder(emb_cfg, device="cpu")
    allowed_dev_fams = (set(c1_dev_df["event_family_id"]) | set(c2_dev_df["unified_event_family_id"])) - (locked_fams | c2_hold_fams)
    frozen_rubric_v3 = build_fold_rubric_dataset(
        rubric_improved_normalized=rubric_v3,
        anchor_bank_df=anchor_bank_df,
        allowed_train_families=allowed_dev_fams,
        forbidden_eval_families=locked_fams | c2_hold_fams,
        encoder=encoder,
        include_negative_anchors=True,
    )
    np.save(LOCK_OUT_DIR / "frozen_rubric_v3_embeddings.npy", np.asarray(frozen_rubric_v3.embeddings, dtype=np.float32))
    frozen_rubric_v3.metadata.to_parquet(LOCK_OUT_DIR / "frozen_rubric_v3_metadata.parquet", index=False)

    # Fit Dev-only calibrators BEFORE Locked Test evaluation
    cal_c1_b4 = fit_dev_calibrator(DEV_OUT_DIR / "oof_predictions" / "c1_E13_B4_FlatZF_V3_a65.csv", c1_dev_df)
    cal_c1_a0 = fit_dev_calibrator(DEV_OUT_DIR / "oof_predictions" / "c1_E13_A0_flat_knn_V1.csv", c1_dev_df)
    cal_c2_b4 = fit_dev_calibrator(DEV_OUT_DIR / "oof_predictions" / "c2_B4_flatZF_V3_a65.csv", c2_dev_df)
    cal_c2_a0 = fit_dev_calibrator(DEV_OUT_DIR / "oof_predictions" / "c2_A0_flat_knn.csv", c2_dev_df)

    # Save frozen configuration files at root of experiments/rubric_improvement_20261213/
    flat_cfg = {
        "schema_version": "frozen-flat-knn-config-v1",
        "frozen_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "selection_basis": "5-fold StratifiedGroupKFold on Dev Pool ONLY",
        "A0_baseline": {"k": 10, "weighting": "positive_clip", "query_profile": "title (V1) vs title_description_format (V3_san)"},
        "A1_tuned": {"k": 5, "weighting": "power2", "note": "Tied A0 Top-1 on C2 (64.61%), higher Macro-F1 (0.399 vs 0.354) but lower Top-3; trailed slightly on C1 F3."},
        "decision_thresholds": {"no_match_max_raw": 0.70, "min_raw_for_predict": 0.78, "min_margin_for_predict": 0.08},
    }
    two_branch_cfg = {
        "schema_version": "frozen-two-branch-knn-config-v1",
        "frozen_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "selection_basis": "5-fold StratifiedGroupKFold on Dev Pool ONLY + E13 3x3 matrix evaluation",
        "B0_previous_rubric": {
            "rubric_version": rubric_v2_raw["meta"]["version"],
            "hier_params": {"k1": 10, "k2": 10, "candidate_group_count": 2, "stage1_fusion_beta": 0.50, "stage2_fusion_alpha": 0.50, "missing_branch_reference_policy": "reweight_available_branch"},
            "flat_params": {"k": 10, "weighting": "positive_clip", "alpha": 0.50, "fusion_method": "weighted", "missing_policy": "zero_fill"},
        },
        "B1_improved_rubric": {
            "rubric_version": rubric_v3_raw["meta"]["version"],
            "hier_params": {"k1": 10, "k2": 10, "candidate_group_count": 2, "stage1_fusion_beta": 0.50, "stage2_fusion_alpha": 0.50, "missing_branch_reference_policy": "zero_fill (HierZF) & reweight (Hier)"},
            "flat_params": {"k": 10, "weighting": "positive_clip", "alpha": 0.50, "fusion_method": "weighted", "missing_policy": "zero_fill"},
        },
        "B4_winner": {
            "architecture": "flat_late_fusion (E3A)",
            "matrix_cell_real_events": "E13 (sample_branch=V1_title_sanitized, rubric_branch=V3_title_description_format_sanitized)",
            "k": 10,
            "weighting": "positive_clip",
            "alpha": 0.65,
            "fusion_method": "weighted",
            "missing_policy": "zero_fill",
            "pool_mode": "max",
            "exclusion_penalty_gamma": 0.0,
            "calibrator_c1_e13_coef": cal_c1_b4.coef_[0].tolist(),
            "calibrator_c1_e13_intercept": float(cal_c1_b4.intercept_[0]),
            "calibrator_c2_coef": cal_c2_b4.coef_[0].tolist(),
            "calibrator_c2_intercept": float(cal_c2_b4.intercept_[0]),
        },
    }
    exp_cfg = {
        "schema_version": "frozen-experiment-config-v1",
        "experiment_id": "rubric_improvement_20261213",
        "random_seed": RANDOM_SEED,
        "embedding_model": emb_cfg["model_name"],
        "embedding_revision": emb_cfg["model_revision"],
        "embedding_dimension": emb_cfg["embedding_dimension"],
        "primary_feature_config": "F3_Sanitized (explicit DRL codes & point promises stripped)",
        "preserved_3x3_matrix": ["V1: title", "V2: title_description", "V3: title_description_format"],
        "preserved_models": ["flat-kNN (A0/A1)", "2-branch-kNN Hierarchical (E0)", "2-branch-kNN Flat Late Fusion (E3A/B4)"],
    }

    (EXP_DIR / "flat_knn_config.json").write_text(json.dumps(flat_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (EXP_DIR / "two_branch_knn_config.json").write_text(json.dumps(two_branch_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (EXP_DIR / "experiment_config.json").write_text(json.dumps(exp_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    try:
        git_commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=str(PROJECT_ROOT), text=True).strip()
    except Exception:
        git_commit = "unknown"

    freeze_manifest = {
        "schema_version": "freeze-manifest-v1",
        "frozen_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "git_commit": git_commit,
        "random_seed": RANDOM_SEED,
        "rubric_v3_version": rubric_v3_raw["meta"]["version"],
        "frozen_rubric_v3_prototype_count": int(len(frozen_rubric_v3.metadata)),
        "frozen_c1_sample_count": int(len(frozen_c1_sample.metadata)),
        "frozen_c2_sample_count": int(len(frozen_c2_sample.metadata)),
        "locked_test_excluded_families_count": len(locked_fams),
        "hashes": {
            "rubric_improved.yaml": sha256_file(EXP_DIR / "rubric_improved.yaml"),
            "rubric_improved.json": sha256_file(EXP_DIR / "rubric_improved.json"),
            "anchor_bank_train_only.csv": sha256_file(EXP_DIR / "anchor_bank_train_only.csv"),
            "train_manifest.csv": sha256_file(EXP_DIR / "train_manifest.csv"),
            "dev_manifest.csv": sha256_file(EXP_DIR / "dev_manifest.csv"),
            "locked_test_manifest.csv": sha256_file(EXP_DIR / "locked_test_manifest.csv"),
            "flat_knn_config.json": sha256_file(EXP_DIR / "flat_knn_config.json"),
            "two_branch_knn_config.json": sha256_file(EXP_DIR / "two_branch_knn_config.json"),
            "experiment_config.json": sha256_file(EXP_DIR / "experiment_config.json"),
            "frozen_rubric_v3_embeddings.npy": sha256_file(LOCK_OUT_DIR / "frozen_rubric_v3_embeddings.npy"),
        },
        "train_record_ids": c1_dev_df["record_id"].tolist(),
        "locked_test_record_ids": lock_ids_df["record_id"].tolist(),
    }
    (LOCK_OUT_DIR / "freeze_manifest.json").write_text(json.dumps(freeze_manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("PHASE 8 FREEZE COMPLETE. Running single Locked Test pass...", flush=True)

    # =========================================================================
    # PHASE 9: SINGLE UNTOUCHED LOCKED TEST RUN (NO RE-TUNING ALLOWED AFTER THIS)
    # =========================================================================
    test_c1_df = pd.read_csv(EXP_DIR / "locked_test_manifest.csv", dtype=str, keep_default_na=False).reset_index(drop=True)
    model = encoder._ensure_model()

    def enc_queries(texts: List[str]) -> np.ndarray:
        raw = model.encode(texts, batch_size=32, show_progress_bar=False, convert_to_numpy=True, normalize_embeddings=True)
        arr = np.asarray(raw, dtype=np.float32)
        return (arr / np.maximum(np.linalg.norm(arr, axis=1, keepdims=True), 1e-12)).astype(np.float32)

    test_vecs: Dict[str, np.ndarray] = {}
    for pname, use_san, prof in [
        ("raw_V1", False, "title"),
        ("raw_V2", False, "title_description"),
        ("raw_V3", False, "title_description_format"),
        ("san_V1", True, "title"),
        ("san_V2", True, "title_description"),
        ("san_V3", True, "title_description_format"),
    ]:
        txts = []
        for _, r in test_c1_df.iterrows():
            ev = {
                "event_id": r["record_id"],
                "title": r["title_sanitized"] if use_san else r["title"],
                "description": r["description_sanitized"] if use_san else r["description"],
                "format": parse_fmt(r["format"]),
            }
            txts.append(build_classification_profile_text(ev, profile=prof))
        test_vecs[pname] = enc_queries(txts)

    c2_hold_vecs = enc_queries([f"query: {normalize_event_text(t)}" for t in c2_hist_hold["title"]])

    lock_summary_rows: List[Dict[str, Any]] = []
    lock_pc_rows: List[pd.DataFrame] = []
    lock_preds: Dict[str, pd.DataFrame] = {}

    # 1. Feature Ablations F0..F3 + Primary E33 & Asymmetric E13 on Locked Test
    eval_specs = [
        # (dataset_tag, feature_cfg, model_name, s_key, r_key, r_branch, r_dict, mode, params)
        ("F0_Title", "F0_Title", "A0_flat_knn", "raw_V1", "raw_V1", rubric_v2_branch, rubric_v2, "flat_knn", {"k": 10}),
        ("F0_Title", "F0_Title", "B0_2branch_hier_V2", "raw_V1", "raw_V1", rubric_v2_branch, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("F0_Title", "F0_Title", "B1_2branch_hierZF_V3", "raw_V1", "raw_V1", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
        ("F0_Title", "F0_Title", "B3_rubric_only_V2", "raw_V1", "raw_V1", rubric_v2_branch, rubric_v2, "flat_rubric", {}),
        ("F0_Title", "F0_Title", "B3_rubric_only_V3", "raw_V1", "raw_V1", frozen_rubric_v3, rubric_v3, "flat_rubric", {}),

        ("F2_Raw", "F2_Raw", "B3_rubric_only_V3", "raw_V3", "raw_V3", frozen_rubric_v3, rubric_v3, "flat_rubric", {}),
        ("F2_Raw", "F2_Raw", "E13_B4_FlatZF_V3_a65", "raw_V1", "raw_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.65, "missing_policy": "zero_fill"}),

        # F3 Primary E33 (V3_san x V3_san)
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "A0_flat_knn", "san_V3", "san_V3", rubric_v2_branch, rubric_v2, "flat_knn", {"k": 10}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "A1_flat_knn_k5_power2", "san_V3", "san_V3", rubric_v2_branch, rubric_v2, "flat_knn", {"k": 5, "weighting": "power2"}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B0_2branch_hier_V2", "san_V3", "san_V3", rubric_v2_branch, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B0_2branch_flatZF_V2", "san_V3", "san_V3", rubric_v2_branch, rubric_v2, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B1_2branch_hier_V3", "san_V3", "san_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B1_2branch_hierZF_V3", "san_V3", "san_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B1_2branch_flatZF_V3", "san_V3", "san_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B3_rubric_only_V2", "san_V3", "san_V3", rubric_v2_branch, rubric_v2, "flat_rubric", {}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B3_rubric_only_V3", "san_V3", "san_V3", frozen_rubric_v3, rubric_v3, "flat_rubric", {}),
        ("C1_LockedTest_F3_E33", "F3_Sanitized", "B4_flatZF_V3_a65", "san_V3", "san_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.65, "missing_policy": "zero_fill"}),

        # F3 Primary Asymmetric E13 (Sample=V1_san x Rubric=V3_san) — Dev-selected winner config
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_A0_flat_knn_V1", "san_V1", "san_V3", rubric_v2_branch, rubric_v2, "flat_knn", {"k": 10}),
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_B0_Hier_V2", "san_V1", "san_V3", rubric_v2_branch, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_B0_FlatZF_V2", "san_V1", "san_V3", rubric_v2_branch, rubric_v2, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_B1_Hier_V3", "san_V1", "san_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_B1_HierZF_V3", "san_V1", "san_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_B1_FlatZF_V3", "san_V1", "san_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("C1_LockedTest_F3_E13", "F3_E13_Asymmetric", "E13_B4_FlatZF_V3_a65", "san_V1", "san_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.65, "missing_policy": "zero_fill"}),
    ]

    for ds_tag, f_cfg, m_name, sk, rk, rb, rdict, mode, params in eval_specs:
        cal = cal_c1_b4 if "FlatZF_V3_a65" in m_name else (cal_c1_a0 if m_name.startswith(("A0", "E13_A0")) else None)
        pdf = run_single_model_on_queries(
            model_id=f"{ds_tag}__{m_name}",
            queries_df=test_c1_df,
            sample_vectors=test_vecs[sk],
            rubric_vectors=test_vecs[rk],
            sample_dataset=frozen_c1_sample,
            rubric_dataset=rb,
            rubric_data=rdict,
            prod_config=prod_cfg,
            mode=mode,
            params=params,
            calibrator=cal,
        )
        summ, pc_df, cm_df = evaluate_predictions(pdf, test_c1_df, dataset_label=ds_tag)
        summ["feature_config"] = f_cfg
        summ["model_family"] = m_name
        lock_summary_rows.append(summ)
        lock_pc_rows.append(pc_df)
        if ds_tag in {"C1_LockedTest_F3_E33", "C1_LockedTest_F3_E13"}:
            key_name = f"{ds_tag}__{m_name}"
            lock_preds[key_name] = pdf
            pdf.to_csv(PRED_LOCK_DIR / f"{key_name}.csv", index=False, encoding="utf-8-sig")
            cm_df.to_csv(CM_LOCK_DIR / f"cm_{key_name}.csv", encoding="utf-8-sig")

    # 2. Full 3x3 Matrix on Locked Test (F3 Sanitized)
    m3_rows: List[Dict[str, Any]] = []
    for i, sv_lbl in enumerate(("V1", "V2", "V3"), start=1):
        for j, rv_lbl in enumerate(("V1", "V2", "V3"), start=1):
            cid = f"E{i}{j}"
            for r_lbl, rb, rdict, mode, params in [
                ("B0_Hier_V2", rubric_v2_branch, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
                ("B1_HierZF_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
                ("B0_FlatZF_V2", rubric_v2_branch, rubric_v2, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
                ("B1_FlatZF_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
                ("B4_FlatZF_V3_a65", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.65, "missing_policy": "zero_fill"}),
            ]:
                pdf_m = run_single_model_on_queries(
                    model_id=f"{r_lbl}_{cid}",
                    queries_df=test_c1_df,
                    sample_vectors=test_vecs[f"san_{sv_lbl}"],
                    rubric_vectors=test_vecs[f"san_{rv_lbl}"],
                    sample_dataset=frozen_c1_sample,
                    rubric_dataset=rb,
                    rubric_data=rdict,
                    prod_config=prod_cfg,
                    mode=mode,
                    params=params,
                )
                msumm, _, _ = evaluate_predictions(pdf_m, test_c1_df, dataset_label="C1_LockedTest_3x3")
                m3_rows.append(
                    {
                        "cell_id": cid,
                        "sample_profile": sv_lbl,
                        "rubric_profile": rv_lbl,
                        "rubric_system": r_lbl,
                        "top1_accuracy": msumm["top1_accuracy"],
                        "top3_accuracy": msumm["top3_accuracy"],
                        "mrr": msumm["mrr"],
                        "macro_f1_top1_observed": msumm["macro_f1_top1_observed"],
                        "weighted_f1_top1": msumm["weighted_f1_top1"],
                        "rubric_branch_top1": msumm["rubric_branch_top1"],
                    }
                )
    pd.DataFrame(m3_rows).to_csv(LOCK_OUT_DIR / "matrix_3x3_locked_test.csv", index=False, encoding="utf-8-sig")

    # 3. Secondary Consistency Check on Cohort 2 Historical Holdout (N=134) — HISTORICALLY_OBSERVED_NOT_INDEPENDENT
    c2_hold_preds: Dict[str, pd.DataFrame] = {}
    for m_name, rb, rdict, mode, params in [
        ("A0_flat_knn", rubric_v2_branch, rubric_v2, "flat_knn", {"k": 10}),
        ("A1_flat_knn_k5_power2", rubric_v2_branch, rubric_v2, "flat_knn", {"k": 5, "weighting": "power2"}),
        ("B0_2branch_hier_V2", rubric_v2_branch, rubric_v2, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("B0_2branch_flatZF_V2", rubric_v2_branch, rubric_v2, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("B1_2branch_hier_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "reweight_available_branch"}),
        ("B1_2branch_hierZF_V3", frozen_rubric_v3, rubric_v3, "hier_2branch", {"missing_branch_reference_policy": "zero_fill"}),
        ("B1_2branch_flatZF_V3", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.50, "missing_policy": "zero_fill"}),
        ("B3_rubric_only_V2", rubric_v2_branch, rubric_v2, "flat_rubric", {}),
        ("B3_rubric_only_V3", frozen_rubric_v3, rubric_v3, "flat_rubric", {}),
        ("B4_flatZF_V3_a65", frozen_rubric_v3, rubric_v3, "flat_late_fusion", {"alpha": 0.65, "missing_policy": "zero_fill"}),
    ]:
        cal = cal_c2_b4 if m_name == "B4_flatZF_V3_a65" else (cal_c2_a0 if m_name == "A0_flat_knn" else None)
        pdf = run_single_model_on_queries(
            model_id=f"C2_HistHoldout__{m_name}",
            queries_df=c2_hist_hold,
            sample_vectors=c2_hold_vecs,
            rubric_vectors=c2_hold_vecs,
            sample_dataset=frozen_c2_sample,
            rubric_dataset=rb,
            rubric_data=rdict,
            prod_config=prod_cfg,
            mode=mode,
            params=params,
            calibrator=cal,
        )
        summ, pc_df, cm_df = evaluate_predictions(pdf, c2_hist_hold, dataset_label="C2_HistoricalHoldout_NOT_INDEPENDENT")
        summ["feature_config"] = "F0_Title"
        summ["model_family"] = m_name
        lock_summary_rows.append(summ)
        lock_pc_rows.append(pc_df)
        c2_hold_preds[m_name] = pdf
        pdf.to_csv(PRED_LOCK_DIR / f"C2_HistHoldout__{m_name}.csv", index=False, encoding="utf-8-sig")

    # 4. Calibration Evaluation on Locked Test (using Dev-fitted calibrators ONLY!)
    cal_lock_rows: List[Dict[str, Any]] = []
    for ds_lbl, gold_df, p_df in [
        ("C1_LockedTest_E13", test_c1_df, lock_preds["C1_LockedTest_F3_E13__E13_B4_FlatZF_V3_a65"]),
        ("C1_LockedTest_E13", test_c1_df, lock_preds["C1_LockedTest_F3_E13__E13_A0_flat_knn_V1"]),
        ("C2_HistoricalHoldout", c2_hist_hold, c2_hold_preds["B4_flatZF_V3_a65"]),
        ("C2_HistoricalHoldout", c2_hist_hold, c2_hold_preds["A0_flat_knn"]),
    ]:
        merged = p_df.merge(gold_df[["record_id", "Ma_Muc"]], on="record_id")
        probs = merged["calibrated_prob"].astype(float).to_numpy()
        corr = (merged["top_candidate_criterion_ref"].astype(str) == merged["Ma_Muc"].astype(str)).astype(int).to_numpy()
        cm = compute_calibration_metrics(probs, corr, n_bins=10)
        cm["dataset"] = ds_lbl
        cm["model_id"] = str(p_df["model_id"].iloc[0])
        cal_lock_rows.append(cm)
    pd.DataFrame(cal_lock_rows).to_csv(LOCK_OUT_DIR / "calibration_locked_test.csv", index=False, encoding="utf-8-sig")

    # 5. Statistical Comparisons & Branch Contributions on Locked Test & C2 Holdout
    stat_lock = []
    for ka, kb, ds in [
        ("C1_LockedTest_F3_E33__B3_rubric_only_V3", "C1_LockedTest_F3_E33__B3_rubric_only_V2", "C1_LockedTest_F3_E33"),
        ("C1_LockedTest_F3_E33__B1_2branch_hierZF_V3", "C1_LockedTest_F3_E33__B0_2branch_hier_V2", "C1_LockedTest_F3_E33"),
        ("C1_LockedTest_F3_E33__B1_2branch_flatZF_V3", "C1_LockedTest_F3_E33__B0_2branch_flatZF_V2", "C1_LockedTest_F3_E33"),
        ("C1_LockedTest_F3_E13__E13_B1_HierZF_V3", "C1_LockedTest_F3_E13__E13_B0_Hier_V2", "C1_LockedTest_F3_E13"),
        ("C1_LockedTest_F3_E13__E13_B1_FlatZF_V3", "C1_LockedTest_F3_E13__E13_B0_FlatZF_V2", "C1_LockedTest_F3_E13"),
        ("C1_LockedTest_F3_E13__E13_B4_FlatZF_V3_a65", "C1_LockedTest_F3_E13__E13_A0_flat_knn_V1", "C1_LockedTest_F3_E13"),
    ]:
        res = paired_family_comparison(lock_preds[ka], lock_preds[kb], test_c1_df, name_a=ka.split("__")[-1], name_b=kb.split("__")[-1])
        res["dataset"] = ds
        stat_lock.append(res)

    for ka, kb in [
        ("B3_rubric_only_V3", "B3_rubric_only_V2"),
        ("B1_2branch_hierZF_V3", "B0_2branch_hier_V2"),
        ("B1_2branch_flatZF_V3", "B0_2branch_flatZF_V2"),
        ("B4_flatZF_V3_a65", "A0_flat_knn"),
        ("B4_flatZF_V3_a65", "B0_2branch_hier_V2"),
    ]:
        res = paired_family_comparison(c2_hold_preds[ka], c2_hold_preds[kb], c2_hist_hold, name_a=ka, name_b=kb)
        res["dataset"] = "C2_HistHoldout_NOT_INDEPENDENT"
        stat_lock.append(res)
    pd.DataFrame(stat_lock).to_csv(LOCK_OUT_DIR / "statistical_comparisons_locked_test.csv", index=False, encoding="utf-8-sig")

    bc_lock = []
    for k, pdf in lock_preds.items():
        if "B0_" in k or "B1_" in k or "B4_" in k:
            ds_t, m_n = k.split("__", 1)
            bc_lock.append(compute_branch_contribution(pdf, test_c1_df, model_id=m_n, dataset_label=ds_t))
    for m_n, pdf in c2_hold_preds.items():
        if m_n.startswith(("B0_", "B1_", "B4_")):
            bc_lock.append(compute_branch_contribution(pdf, c2_hist_hold, model_id=m_n, dataset_label="C2_HistHoldout_NOT_INDEPENDENT"))
    pd.DataFrame(bc_lock).to_csv(LOCK_OUT_DIR / "branch_contribution_locked_test.csv", index=False, encoding="utf-8-sig")

    lock_sum_df = pd.DataFrame(lock_summary_rows)
    lock_sum_df.to_csv(LOCK_OUT_DIR / "aggregate_metrics_locked_test.csv", index=False, encoding="utf-8-sig")
    pd.concat(lock_pc_rows, ignore_index=True).to_csv(LOCK_OUT_DIR / "per_criterion_metrics_locked_test.csv", index=False, encoding="utf-8-sig")

    print("\n=== COHORT 1 UNTOUCHED LOCKED TEST (N=19 / 19 FAMILIES) ===")
    c1_view = lock_sum_df[lock_sum_df["dataset"].isin(["C1_LockedTest_F3_E33", "C1_LockedTest_F3_E13"])][
        ["dataset", "model_family", "top1_accuracy", "top3_accuracy", "mrr", "macro_f1_top1_observed", "weighted_f1_top1", "selective_precision", "auto_coverage", "rubric_branch_top1"]
    ]
    print(c1_view.to_string(index=False))

    print("\n=== COHORT 2 HISTORICAL HOLDOUT (N=134, NOT INDEPENDENT) ===")
    c2_view = lock_sum_df[lock_sum_df["dataset"] == "C2_HistoricalHoldout_NOT_INDEPENDENT"][
        ["model_family", "top1_accuracy", "top3_accuracy", "mrr", "macro_f1_top1_observed", "weighted_f1_top1", "false_positives_3_9_and_3_10", "rubric_branch_top1"]
    ]
    print(c2_view.to_string(index=False))


if __name__ == "__main__":
    main()
