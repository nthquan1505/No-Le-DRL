"""Configuration loading, strict path resolution, and fixed production settings extraction."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


VARIANT_TO_PROFILE: Dict[str, str] = {
    "V1": "title",
    "V2": "title_description",
    "V3": "title_description_format",
}

FORBIDDEN_OUTPUT_PREFIXES = (
    "src/",
    "configs/",
    "data/",
    "outputs/rubric_rebuild_v2/",
    "res/",
)


@dataclass(frozen=True)
class LoadedBenchmarkConfig:
    """Validated benchmark configuration bound to a concrete project root."""

    config_path: Path
    project_root: Path
    raw: Dict[str, Any]
    resolved_paths: Dict[str, Path]
    production_config: Dict[str, Any]
    query_config_hash: str
    retrieval_config_hash: str


def canonical_json_sha256(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def resolve_project_path(raw_path: str | Path, project_root: Path) -> Path:
    p = Path(raw_path)
    return (p if p.is_absolute() else project_root / p).resolve()


def _validate_output_root(output_root: Path, project_root: Path) -> None:
    try:
        rel = output_root.resolve().relative_to(project_root.resolve()).as_posix().rstrip("/") + "/"
    except ValueError:
        return
    for forbidden in FORBIDDEN_OUTPUT_PREFIXES:
        if rel.startswith(forbidden):
            raise ValueError(
                f"Unsafe output_root {rel!r}: must not point inside production directory {forbidden!r}."
            )


def load_benchmark_config(
    config_path: Path,
    *,
    project_root: Optional[Path] = None,
) -> LoadedBenchmarkConfig:
    """Load and strictly validate benchmark configuration and linked production settings."""
    cfg_path = Path(config_path).resolve()
    if not cfg_path.exists():
        raise FileNotFoundError(f"Benchmark config file not found: {cfg_path}")

    root = Path(project_root).resolve() if project_root is not None else Path.cwd().resolve()
    raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected YAML mapping in {cfg_path}")

    required_sections = ("project", "paths", "dataset", "split", "query_variants", "benchmark", "integrity")
    for sec in required_sections:
        if sec not in raw or not isinstance(raw[sec], dict if sec != "query_variants" else list):
            raise ValueError(f"Missing or invalid config section {sec!r} in {cfg_path}")

    paths_cfg = raw["paths"]
    required_path_keys = (
        "sample_dataset",
        "sample_metadata",
        "sample_embeddings",
        "rubric_yaml",
        "rubric_prototypes",
        "rubric_embeddings",
        "rubric_metadata",
        "embedding_config",
        "production_config",
        "output_root",
    )
    resolved_paths: Dict[str, Path] = {}
    for key in required_path_keys:
        val = paths_cfg.get(key)
        if not val or not isinstance(val, str):
            raise ValueError(f"Missing required path key 'paths.{key}' in {cfg_path}")
        resolved_paths[key] = resolve_project_path(val, root)

    for optional_key in ("baseline_snapshot_path", "pipeline_inventory_path"):
        if paths_cfg.get(optional_key):
            resolved_paths[optional_key] = resolve_project_path(str(paths_cfg[optional_key]), root)

    _validate_output_root(resolved_paths["output_root"], root)

    shadow_cfg = raw.get("shadow_db") or {}
    if shadow_cfg:
        if shadow_cfg.get("database_path"):
            resolved_paths["shadow_database"] = resolve_project_path(str(shadow_cfg["database_path"]), root)
        shadow_out_raw = str(shadow_cfg.get("output_root") or "outputs/benchmark_3x3_v2/db_shadow/runs")
        resolved_paths["shadow_output_root"] = resolve_project_path(shadow_out_raw, root)
        _validate_output_root(resolved_paths["shadow_output_root"], root)
    else:
        resolved_paths["shadow_output_root"] = resolve_project_path("outputs/benchmark_3x3_v2/db_shadow/runs", root)

    # Validate split ratios
    split_cfg = raw["split"]
    ratio_sum = float(split_cfg["train_ratio"]) + float(split_cfg["dev_ratio"]) + float(split_cfg["test_ratio"])
    if abs(ratio_sum - 1.0) > 1e-6:
        raise ValueError(f"Split ratios must sum to 1.0, got {ratio_sum:.6f}")

    variants = list(raw["query_variants"])
    if variants != ["V1", "V2", "V3"]:
        raise ValueError(f"query_variants must be ['V1', 'V2', 'V3'], got {variants!r}")

    prod_cfg_path = resolved_paths["production_config"]
    if not prod_cfg_path.exists():
        raise FileNotFoundError(
            f"Configured production_config does not exist: {prod_cfg_path}. "
            "Refusing to fall back to defaults."
        )
    prod_cfg = yaml.safe_load(prod_cfg_path.read_text(encoding="utf-8"))
    if not isinstance(prod_cfg, dict):
        raise ValueError(f"Invalid production YAML in {prod_cfg_path}")

    query_cfg_hash = canonical_json_sha256(
        {
            "query_variants": variants,
            "variant_to_profile": VARIANT_TO_PROFILE,
            "dataset_columns": raw["dataset"].get("columns"),
            "embedding_device": raw["benchmark"].get("embedding_device", "cpu"),
            "l2_tolerance": raw["benchmark"].get("l2_tolerance", 1e-4),
        }
    )
    retrieval_cfg_hash = canonical_json_sha256(
        {
            "algorithm": prod_cfg.get("algorithm"),
            "decision": prod_cfg.get("decision"),
            "embedding_profiles": (prod_cfg.get("embedding") or {}).get("classification_profiles"),
        }
    )

    return LoadedBenchmarkConfig(
        config_path=cfg_path,
        project_root=root,
        raw=raw,
        resolved_paths=resolved_paths,
        production_config=prod_cfg,
        query_config_hash=query_cfg_hash,
        retrieval_config_hash=retrieval_cfg_hash,
    )


def get_run_dir(loaded_cfg: LoadedBenchmarkConfig, run_id: str) -> Path:
    if not run_id or any(c in run_id for c in ("/", "\\", "..")):
        raise ValueError(f"Invalid run_id {run_id!r}")
    return loaded_cfg.resolved_paths["output_root"] / run_id


def get_shadow_run_dir(loaded_cfg: LoadedBenchmarkConfig, run_id: str) -> Path:
    if not run_id or any(c in run_id for c in ("/", "\\", "..")):
        raise ValueError(f"Invalid run_id {run_id!r}")
    return loaded_cfg.resolved_paths["shadow_output_root"] / run_id


def resolve_shadow_database_path(loaded_cfg: LoadedBenchmarkConfig) -> Path:
    """Resolve active database path from shadow_db config or production classification_config.yaml."""
    if "shadow_database" in loaded_cfg.resolved_paths:
        return loaded_cfg.resolved_paths["shadow_database"]
    prod_db = ((loaded_cfg.production_config.get("paths") or {}).get("db_path")) or "drl_database.db"
    return resolve_project_path(str(prod_db), loaded_cfg.project_root)
