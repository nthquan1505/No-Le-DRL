"""Evaluation-only query embedding generation and key-addressed caching for Dev/Test."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.integrity import sha256_file
from evaluation.benchmark_3x3.benchmark_3x3.query_builder import assert_queries_contain_no_labels
from src.embedder import create_embedder


_QUERY_PREFIX = "query: "


def _strip_single_query_prefix(text: str) -> str:
    """Strip leading 'query: ' before calling E5Embedder.encode_queries so prefix is never doubled."""
    raw = str(text or "").strip()
    if raw.lower().startswith(_QUERY_PREFIX):
        return raw[len(_QUERY_PREFIX) :].strip()
    return raw


def _cache_paths(cache_dir: Path, partition: str, branch: str, variant: str, cfg_hash: str) -> tuple[Path, Path]:
    stem = f"{partition}_{branch}_{variant}_{cfg_hash[:12]}"
    return cache_dir / f"{stem}.npy", cache_dir / f"{stem}_meta.json"


def generate_or_load_partition_query_vectors(
    *,
    queries_df: pd.DataFrame,
    partition: str,
    branch: str,
    variant: str,
    run_dir: Path,
    embedding_config: Dict[str, Any],
    query_config_hash: str,
    batch_size: int = 32,
    device: str = "cpu",
    l2_tolerance: float = 1e-4,
    embedder: Any = None,
) -> np.ndarray:
    """Load cached or encode Dev/Test query vectors keyed by (record_id, branch, variant, cfg_hash)."""
    assert_queries_contain_no_labels(queries_df)
    text_col = f"query_text_{variant}"
    if text_col not in queries_df.columns:
        raise KeyError(f"Missing {text_col!r} in {partition}_queries.csv")

    record_ids = queries_df["record_id"].astype(str).tolist()
    cache_dir = run_dir / "query_embeddings_cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    npy_path, meta_path = _cache_paths(cache_dir, partition, branch, variant, query_config_hash)

    expected_dim = int(embedding_config.get("embedding_dimension", 384))
    model_name = str(embedding_config.get("model_name") or "intfloat/multilingual-e5-small")

    if npy_path.exists() and meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if (
            meta.get("record_ids") == record_ids
            and meta.get("branch") == branch
            and meta.get("variant") == variant
            and meta.get("query_config_hash") == query_config_hash
            and meta.get("model_name") == model_name
        ):
            cached = np.load(npy_path)
            if cached.shape == (len(record_ids), expected_dim) and str(cached.dtype) == "float32":
                return cached

    # Encode via production E5Embedder (passing unprefixed body so encode_queries adds 'query: ' ONCE)
    raw_bodies = [_strip_single_query_prefix(t) for t in queries_df[text_col].tolist()]
    active_embedder = embedder
    if active_embedder is None:
        active_embedder, _ = create_embedder(model_id=model_name, device=device)

    encoded_rows: List[List[float]] = []
    for start in range(0, len(raw_bodies), max(1, int(batch_size))):
        chunk = raw_bodies[start : start + max(1, int(batch_size))]
        encoded_rows.extend(active_embedder.encode_queries(chunk))

    matrix = np.asarray(encoded_rows, dtype=np.float32)
    if matrix.shape != (len(record_ids), expected_dim):
        raise ValueError(
            f"Encoded matrix shape {matrix.shape} != expected {(len(record_ids), expected_dim)}"
        )
    if len(matrix):
        norms = np.linalg.norm(matrix, axis=1)
        max_norm_err = float(np.max(np.abs(norms - 1.0)))
        if max_norm_err > l2_tolerance:
            raise ValueError(f"Query vectors exceed L2 tolerance: max_err={max_norm_err:.3e}")
    else:
        max_norm_err = 0.0

    np.save(npy_path, matrix)
    meta_payload = {
        "schema_version": "eval-query-embeddings-cache-v1",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "partition": partition,
        "branch": branch,
        "variant": variant,
        "query_config_hash": query_config_hash,
        "model_name": model_name,
        "model_revision": embedding_config.get("model_revision"),
        "dimension": expected_dim,
        "dtype": "float32",
        "l2_max_abs_error": max_norm_err,
        "npy_sha256": sha256_file(npy_path),
        "record_ids": record_ids,
    }
    meta_path.write_text(json.dumps(meta_payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return matrix


def prepare_all_variant_vectors(
    *,
    queries_df: pd.DataFrame,
    partition: str,
    variants: List[str],
    run_dir: Path,
    embedding_config: Dict[str, Any],
    query_config_hash: str,
    batch_size: int = 32,
    device: str = "cpu",
    l2_tolerance: float = 1e-4,
    embedder: Any = None,
) -> Dict[str, Dict[str, np.ndarray]]:
    """Build or load cached embeddings for each requested variant across both branches."""
    out: Dict[str, Dict[str, np.ndarray]] = {"sample": {}, "rubric": {}}
    # Encode once per distinct text series to keep encoding consistent and fast, while saving branch-tagged cache files
    for variant in variants:
        for branch in ("sample", "rubric"):
            out[branch][variant] = generate_or_load_partition_query_vectors(
                queries_df=queries_df,
                partition=partition,
                branch=branch,
                variant=variant,
                run_dir=run_dir,
                embedding_config=embedding_config,
                query_config_hash=query_config_hash,
                batch_size=batch_size,
                device=device,
                l2_tolerance=l2_tolerance,
                embedder=embedder,
            )
    return out
