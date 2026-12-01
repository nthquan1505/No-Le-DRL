"""Thin evaluation-only wrapper calling the unchanged production classification pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List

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
from src.classification.embeddings.event_text_builder import check_event_classifiable
from src.classification.retrieval.rubric_retriever import RubricRetriever
from src.classification.retrieval.sample_retriever import SampleRetriever

from evaluation.benchmark_3x3.benchmark_3x3.config import LoadedBenchmarkConfig, VARIANT_TO_PROFILE
from evaluation.benchmark_3x3.benchmark_3x3.query_builder import (
    assert_queries_contain_no_labels,
    row_to_sanitized_event_dict,
)


class ProductionPipelineEvalAdapter:
    """Calls production retrieval, fusion, and decision modules with Train-only Sample index.

    NOTE: This adapter intentionally replaces ONLY top-level `ClassificationPipeline`
    file/DB loading so `drl_database.db` and the full production Sample index are never read.
    All retrieval, scoring, fusion, boundary guards, and decision logic run unchanged.
    """

    def __init__(
        self,
        loaded_cfg: LoadedBenchmarkConfig,
        *,
        train_sample_embeddings_path: Path,
        train_sample_metadata_path: Path,
    ) -> None:
        self.loaded_cfg = loaded_cfg
        self.prod_cfg = loaded_cfg.production_config
        paths = loaded_cfg.resolved_paths

        self.train_sample_branch: ReferenceBranchDataset = load_reference_branch(
            "sample",
            train_sample_embeddings_path,
            train_sample_metadata_path,
        )
        rubric_raw = load_yaml_file(paths["rubric_yaml"])
        self.embedding_config = load_json_file(paths["embedding_config"])
        self.rubric: Dict[str, Any] = _normalize_rubric_v2(rubric_raw, self.train_sample_branch.metadata)
        rubric_branch_raw = load_reference_branch(
            "rubric",
            paths["rubric_embeddings"],
            paths["rubric_metadata"],
        )
        self.rubric_branch: ReferenceBranchDataset = _normalize_rubric_branch_v2(
            rubric_branch_raw,
            self.rubric,
        )

        self.registry = build_default_registry()
        alg_cfg = self.prod_cfg.get("algorithm") or {}
        self.algorithm_name = str(alg_cfg.get("name") or "")
        if not self.algorithm_name:
            raise ValueError("Missing algorithm.name in production configuration")
        self.base_algorithm_params = dict(alg_cfg.get("params") or {})
        self.decision_config = dict(self.prod_cfg.get("decision") or {})

    def run_queries(
        self,
        *,
        config_id: str,
        sample_variant: str,
        rubric_variant: str,
        queries_df: pd.DataFrame,
        sample_vectors: np.ndarray,
        rubric_vectors: np.ndarray,
    ) -> pd.DataFrame:
        """Execute production Stage 1/2 retrieval + fusion + decision on label-free queries."""
        assert_queries_contain_no_labels(queries_df)
        if len(sample_vectors) != len(queries_df) or len(rubric_vectors) != len(queries_df):
            raise ValueError("Query embeddings row count does not match queries_df length")

        sample_profile = VARIANT_TO_PROFILE[sample_variant]
        rubric_profile = VARIANT_TO_PROFILE[rubric_variant]

        run_params = dict(self.base_algorithm_params)
        run_params["sample_branch_vector"] = sample_profile
        run_params["rubric_branch_vector"] = rubric_profile

        sample_retriever = SampleRetriever(self.train_sample_branch)
        rubric_retriever = RubricRetriever(self.rubric_branch, self.rubric)
        algorithm = self.registry.create(
            self.algorithm_name,
            sample_retriever=sample_retriever,
            rubric_retriever=rubric_retriever,
            rubric_data=self.rubric,
            params=run_params,
        )
        decision_handler = ConfidenceAndDecisionHandler(
            rubric_retriever=rubric_retriever,
            decision_config=self.decision_config,
            max_suggested_candidates=int(run_params.get("max_suggested_candidates", 5)),
        )

        rows: List[Dict[str, Any]] = []
        for idx, qrow in queries_df.reset_index(drop=True).iterrows():
            sanitized_event = row_to_sanitized_event_dict(qrow.to_dict())
            ok, skip_reason = check_event_classifiable(sanitized_event)
            if not ok:
                payload = decision_handler.build_skipped_result(
                    algorithm_name=algorithm.name,
                    skip_reason=str(skip_reason or "skipped_not_event"),
                )
            else:
                s_vec = np.asarray(sample_vectors[idx], dtype=np.float32)
                r_vec = np.asarray(rubric_vectors[idx], dtype=np.float32)
                # Build unique profile map; when sample_profile == rubric_profile, vectors must match or sample+rubric stages use per-stage keys
                vecs_by_profile: Dict[str, np.ndarray] = {
                    sample_profile: s_vec,
                    rubric_profile: r_vec,
                }
                # Ensure distinct per-branch vectors if caller passed distinct arrays under identical profile names
                run_alg = algorithm
                if sample_profile == rubric_profile and not np.array_equal(s_vec, r_vec):
                    stage_params = dict(run_params)
                    # Stage-specific keys require valid CLASSIFICATION_VECTOR_PROFILES, so identical profile uses identical embedding space
                    vecs_by_profile[sample_profile] = s_vec
                prediction = run_alg.classify(
                    s_vec,
                    event_context=sanitized_event,
                    query_vectors_by_profile=vecs_by_profile,
                )
                payload = decision_handler.decide(prediction=prediction, event=sanitized_event)

            rows.append(
                _flatten_prediction_row(
                    config_id=config_id,
                    sample_variant=sample_variant,
                    rubric_variant=rubric_variant,
                    record_id=str(qrow["record_id"]),
                    event_family_id=str(qrow["event_family_id"]),
                    payload=payload,
                )
            )

        return pd.DataFrame(rows)


def _flatten_prediction_row(
    *,
    config_id: str,
    sample_variant: str,
    rubric_variant: str,
    record_id: str,
    event_family_id: str,
    payload: Dict[str, Any],
) -> Dict[str, Any]:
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
    suggested = payload.get("suggested_candidates") or []
    top1_cand = suggested[0] if suggested else {}

    def _top_refs(items: List[Dict[str, Any]], key: str, k: int = 5) -> List[str]:
        return [str(it.get(key)) for it in items[:k] if it.get(key) is not None]

    return {
        "config_id": config_id,
        "sample_variant": sample_variant,
        "rubric_variant": rubric_variant,
        "record_id": record_id,
        "event_family_id": event_family_id,
        "status": str(payload.get("status") or ""),
        "predicted_group_id": payload.get("predicted_group_id"),
        "predicted_criterion_ref": payload.get("predicted_criterion_ref"),
        "top_candidate_group_id": top1_cand.get("group_id"),
        "top_candidate_criterion_ref": top1_cand.get("criterion_ref"),
        "top5_fused_criteria": json.dumps(_top_refs(s2_fused, "criterion_ref", 5), ensure_ascii=False),
        "top5_sample_criteria": json.dumps(_top_refs(s2_sample, "criterion_ref", 5), ensure_ascii=False),
        "top5_rubric_criteria": json.dumps(_top_refs(s2_rubric, "criterion_ref", 5), ensure_ascii=False),
        "stage1_fused_top2_groups": json.dumps(_top_refs(s1_fused, "group_id", 2), ensure_ascii=False),
        "stage1_sample_top2_groups": json.dumps(_top_refs(s1_sample, "group_id", 2), ensure_ascii=False),
        "stage1_rubric_top2_groups": json.dumps(_top_refs(s1_rubric, "group_id", 2), ensure_ascii=False),
        "stage1_fused_top1_group": s1_fused[0].get("group_id") if s1_fused else None,
        "stage2_sample_top1": s2_sample[0].get("criterion_ref") if s2_sample else None,
        "stage2_rubric_top1": s2_rubric[0].get("criterion_ref") if s2_rubric else None,
        "group_margin": conf.get("group_margin"),
        "criterion_margin": conf.get("criterion_margin"),
        "top_group_score": conf.get("top_group_score"),
        "top_criterion_score": conf.get("top_criterion_score"),
        "top_raw_sample_similarity": conf.get("top_raw_sample_similarity"),
        "top_raw_rubric_similarity": conf.get("top_raw_rubric_similarity"),
        "branch_agreement": conf.get("branch_agreement"),
        "review_reasons_json": json.dumps(payload.get("review_reasons") or [], ensure_ascii=False),
    }
