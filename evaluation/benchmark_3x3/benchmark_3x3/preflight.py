"""Stage A preflight validation checks before any split or benchmark execution."""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import yaml

from evaluation.benchmark_3x3.benchmark_3x3.config import LoadedBenchmarkConfig
from evaluation.benchmark_3x3.benchmark_3x3.integrity import load_json, sha256_file, verify_production_integrity


@dataclass
class PreflightResult:
    """Structured Stage A preflight check output."""

    passed: bool
    checks: List[Dict[str, Any]] = field(default_factory=list)
    summary: Dict[str, Any] = field(default_factory=dict)

    def add(self, name: str, ok: bool, detail: str) -> None:
        self.checks.append({"name": name, "passed": bool(ok), "detail": detail})
        if not ok:
            self.passed = False

    def to_dict(self) -> Dict[str, Any]:
        return {"passed": self.passed, "checks": self.checks, "summary": self.summary}


def _extract_rubric_criteria_list(rubric_raw: Dict[str, Any]) -> List[Dict[str, Any]]:
    if isinstance(rubric_raw.get("criteria"), list):
        return [c for c in rubric_raw["criteria"] if isinstance(c, dict)]
    if isinstance(rubric_raw.get("items"), dict):
        return [c for c in rubric_raw["items"].values() if isinstance(c, dict)]
    return []


def run_preflight(
    loaded_cfg: LoadedBenchmarkConfig,
    *,
    verify_snapshot: bool = True,
) -> PreflightResult:
    """Validate all configured inputs, schemas, alignments, model config, and production reuse."""
    res = PreflightResult(passed=True)
    paths = loaded_cfg.resolved_paths

    required_inputs = (
        "sample_dataset",
        "sample_metadata",
        "sample_embeddings",
        "rubric_yaml",
        "rubric_prototypes",
        "rubric_embeddings",
        "rubric_metadata",
        "embedding_config",
        "production_config",
    )
    missing = [k for k in required_inputs if not paths[k].exists()]
    res.add(
        "required_input_files_exist",
        len(missing) == 0,
        "All configured input paths exist" if not missing else f"Missing: {missing}",
    )
    if missing:
        return res

    # 1. Sample CSV schema & string Ma_Muc check
    cols_cfg = loaded_cfg.raw["dataset"]["columns"]
    csv_df = pd.read_csv(paths["sample_dataset"], dtype=str)
    needed_csv_cols = [cols_cfg["record_id"], cols_cfg["title"], cols_cfg["label"]]
    missing_csv_cols = [c for c in needed_csv_cols if c not in csv_df.columns]
    res.add(
        "sample_dataset_schema",
        len(missing_csv_cols) == 0 and len(csv_df) > 0,
        f"rows={len(csv_df)}, columns={list(csv_df.columns)}, missing={missing_csv_cols}",
    )
    if missing_csv_cols:
        return res

    # 2. Sample embeddings & metadata alignment
    sample_meta = pd.read_parquet(paths["sample_metadata"])
    sample_emb = np.load(paths["sample_embeddings"], mmap_mode="r")
    tol = float(loaded_cfg.raw["benchmark"].get("l2_tolerance", 1e-4))
    emb_norms = np.linalg.norm(sample_emb, axis=1)
    max_sample_norm_err = float(np.max(np.abs(emb_norms - 1.0))) if len(emb_norms) else 0.0
    seq_rows_ok = (
        "embedding_row" in sample_meta.columns
        and (sample_meta["embedding_row"].to_numpy() == np.arange(len(sample_meta))).all()
    )
    res.add(
        "sample_branch_matrix_and_norms",
        len(sample_meta) == sample_emb.shape[0]
        and sample_emb.ndim == 2
        and str(sample_emb.dtype) == "float32"
        and max_sample_norm_err <= tol
        and seq_rows_ok,
        f"shape={tuple(sample_emb.shape)}, dtype={sample_emb.dtype}, max_norm_err={max_sample_norm_err:.3e}, seq_rows={seq_rows_ok}",
    )

    id_col = cols_cfg["record_id"]
    title_col = cols_cfg["title"]
    label_col = cols_cfg["label"]
    csv_by_id = csv_df.set_index(csv_df[id_col].astype(str).str.strip())
    matched = 0
    title_mismatch = 0
    label_mismatch = 0
    meta_id_col = "source_stt" if "source_stt" in sample_meta.columns else "record_id"
    for _, r in sample_meta.iterrows():
        rid = str(r[meta_id_col]).strip()
        if rid in csv_by_id.index:
            matched += 1
            crow = csv_by_id.loc[rid]
            if isinstance(crow, pd.DataFrame):
                crow = crow.iloc[0]
            if str(crow[title_col]).strip() != str(r["event_title"]).strip():
                title_mismatch += 1
            if str(crow[label_col]).strip() != str(r["criterion_ref"]).strip():
                label_mismatch += 1
    res.add(
        "sample_csv_to_embedding_alignment",
        matched == len(sample_meta) and title_mismatch == 0 and label_mismatch == 0,
        f"matched={matched}/{len(sample_meta)} via {meta_id_col}, title_mismatch={title_mismatch}, label_mismatch={label_mismatch}",
    )

    # 3. Rubric v2 artifacts & prototype/embedding alignment
    rubric_raw = yaml.safe_load(paths["rubric_yaml"].read_text(encoding="utf-8"))
    criteria = _extract_rubric_criteria_list(rubric_raw)
    em_true = sum(1 for c in criteria if c.get("event_matchable") is True)
    em_false = sum(1 for c in criteria if c.get("event_matchable") is False)
    em_null = [str(c.get("ref")) for c in criteria if c.get("event_matchable") is None]

    proto_lines = [
        json.loads(line)
        for line in paths["rubric_prototypes"].read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    rubric_meta = pd.read_parquet(paths["rubric_metadata"])
    rubric_emb = np.load(paths["rubric_embeddings"], mmap_mode="r")
    rubric_norms = np.linalg.norm(rubric_emb, axis=1)
    max_rubric_norm_err = float(np.max(np.abs(rubric_norms - 1.0))) if len(rubric_norms) else 0.0
    proto_ids_match = (
        len(proto_lines) == len(rubric_meta) == rubric_emb.shape[0]
        and [str(p["prototype_id"]) for p in proto_lines] == rubric_meta["prototype_id"].astype(str).tolist()
    )
    dim_match = rubric_emb.shape[1] == sample_emb.shape[1]
    res.add(
        "rubric_v2_artifacts_and_compatibility",
        em_true > 0
        and proto_ids_match
        and str(rubric_emb.dtype) == str(sample_emb.dtype) == "float32"
        and dim_match
        and max_rubric_norm_err <= tol,
        f"criteria={len(criteria)} (matchable={em_true}, false={em_false}, null={em_null}), "
        f"rubric_shape={tuple(rubric_emb.shape)}, dim_match={dim_match}, max_norm_err={max_rubric_norm_err:.3e}",
    )

    # 4. Embedding config compatibility
    emb_cfg = json.loads(paths["embedding_config"].read_text(encoding="utf-8"))
    sample_models = (
        sample_meta["embedding_model"].dropna().astype(str).unique().tolist()
        if "embedding_model" in sample_meta.columns
        else []
    )
    model_name = str(emb_cfg.get("model_name") or "")
    model_ok = bool(model_name) and (not sample_models or sample_models == [model_name])
    res.add(
        "embedding_model_compatibility",
        model_ok and int(emb_cfg.get("embedding_dimension", 0)) == int(sample_emb.shape[1]),
        f"model={model_name}@{emb_cfg.get('model_revision')}, dim={emb_cfg.get('embedding_dimension')}, sample_models={sample_models}",
    )

    # 5. Production pipeline reuse imports (without modifying or touching DB)
    required_imports = (
        ("src.classification.retrieval.sample_retriever", "SampleRetriever"),
        ("src.classification.retrieval.rubric_retriever", "RubricRetriever"),
        ("src.classification.algorithms.hierarchical_two_stage_knn", "HierarchicalTwoStageKNN"),
        ("src.classification.algorithms.algorithm_registry", "build_default_registry"),
        ("src.classification.decision.confidence_handler", "ConfidenceAndDecisionHandler"),
        ("src.classification.embeddings.event_text_builder", "build_classification_profile_text"),
        ("src.classification.data.loaders", "ReferenceBranchDataset"),
        ("src.embedder", "create_embedder"),
    )
    import_errors: List[str] = []
    for mod_name, sym_name in required_imports:
        try:
            mod = importlib.import_module(mod_name)
            if not hasattr(mod, sym_name):
                import_errors.append(f"{mod_name}.{sym_name} missing")
        except Exception as exc:
            import_errors.append(f"{mod_name}: {exc}")
    res.add(
        "production_pipeline_imports",
        len(import_errors) == 0,
        "All 8 production symbols importable unchanged" if not import_errors else f"Errors: {import_errors}",
    )

    # 6. Optional baseline integrity check
    snap_path = paths.get("baseline_snapshot_path")
    if verify_snapshot and snap_path is not None and snap_path.exists():
        integrity = verify_production_integrity(load_json(snap_path), loaded_cfg.project_root)
        res.add(
            "production_baseline_integrity",
            integrity["status"] == "PASS",
            f"status={integrity['status']}, checked={integrity['total_checked_files']}, "
            f"mismatches={len(integrity['mismatches'])}, unexpected_git={len(integrity['unexpected_git_changes'])}",
        )

    res.summary = {
        "sample_dataset_sha256": sha256_file(paths["sample_dataset"]),
        "sample_rows": int(len(csv_df)),
        "sample_embeddings_shape": list(sample_emb.shape),
        "rubric_criteria_total": len(criteria),
        "rubric_event_matchable_true": em_true,
        "rubric_event_matchable_false": em_false,
        "rubric_event_matchable_null": em_null,
        "rubric_embeddings_shape": list(rubric_emb.shape),
        "embedding_model": model_name,
        "embedding_revision": emb_cfg.get("model_revision"),
    }
    return res
