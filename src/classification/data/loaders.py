"""Loaders for classification inputs, reference embeddings, rubric, and config."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
import yaml

from src.db_event_adapter import (
    compute_events_fingerprint,
    db_row_to_classification_event,
    fetch_events_from_db,
)


@dataclass(frozen=True)
class ReferenceBranchDataset:
    """Immutable container for one independent reference branch (Sample or Rubric)."""

    branch_name: str
    embeddings: np.ndarray
    metadata: pd.DataFrame
    embeddings_path: Path
    metadata_path: Path


@dataclass(frozen=True)
class LoadedAssets:
    """All validated read-only inputs required to run event classification."""

    config: Dict[str, Any]
    events: List[Dict[str, Any]]
    events_path: Path
    events_sha256: str
    rubric: Dict[str, Any]
    rubric_path: Path
    embedding_config: Dict[str, Any]
    embedding_config_path: Path
    sample_branch: ReferenceBranchDataset
    rubric_branch: ReferenceBranchDataset
    source_mode: str = "json"


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_yaml_file(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Required YAML file not found: {path}")
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Expected YAML mapping in {path}, got {type(data).__name__}")
    return data


def load_json_file(path: Path) -> Any:
    if not path.exists():
        raise FileNotFoundError(f"Required JSON file not found: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_classification_config(config_path: Path) -> Dict[str, Any]:
    return load_yaml_file(config_path)


def load_events(events_path: Path) -> List[Dict[str, Any]]:
    data = load_json_file(events_path)
    if not isinstance(data, list):
        raise ValueError(f"Expected JSON array in {events_path}, got {type(data).__name__}")
    for idx, rec in enumerate(data):
        if not isinstance(rec, dict):
            raise ValueError(f"Event record at index {idx} in {events_path} is not a JSON object.")
    return data


def load_reference_branch(
    branch_name: str,
    embeddings_path: Path,
    metadata_path: Path,
) -> ReferenceBranchDataset:
    if not embeddings_path.exists():
        raise FileNotFoundError(
            f"Missing {branch_name} embeddings file: {embeddings_path}. "
            "Do not substitute another dataset."
        )
    if not metadata_path.exists():
        raise FileNotFoundError(
            f"Missing {branch_name} metadata parquet file: {metadata_path}. "
            "Do not substitute another dataset."
        )
    # Load read-only via mmap and copy/view as float32 read-only array
    embeddings = np.load(embeddings_path, mmap_mode="r")
    metadata = pd.read_parquet(metadata_path)
    return ReferenceBranchDataset(
        branch_name=branch_name,
        embeddings=embeddings,
        metadata=metadata,
        embeddings_path=embeddings_path,
        metadata_path=metadata_path,
    )


def load_events_from_database(
    *,
    db: Any = None,
    db_path: Optional[Path] = None,
    only_unclassified: bool = False,
    exclude_cancelled: bool = True,
) -> Tuple[List[Dict[str, Any]], str, Path]:
    """Load scraped events from `drl_database.db` (`events` table) via `DRLDatabaseManager`."""
    rows = fetch_events_from_db(
        db=db,
        db_path=db_path,
        only_unclassified=only_unclassified,
        exclude_cancelled=exclude_cancelled,
    )
    events = [db_row_to_classification_event(r) for r in rows]
    fingerprint = compute_events_fingerprint(events)
    resolved_db_path = (
        Path(db.db_path)
        if db is not None and hasattr(db, "db_path")
        else (Path(db_path) if db_path is not None else Path("drl_database.db"))
    )
    return events, fingerprint, resolved_db_path


def _normalize_rubric_v2(
    rubric: Dict[str, Any],
    sample_metadata: pd.DataFrame,
) -> Dict[str, Any]:
    """Adapt source-first `rubric_v2.yaml` (`groups: list`, `criteria: list`) to internal v1 dict contract.

    Leaves legacy `rubric.yaml` (already having `items: dict` and `groups: dict`) completely untouched.
    """
    if isinstance(rubric.get("items"), dict) and isinstance(rubric.get("groups"), dict):
        return rubric
    if not isinstance(rubric.get("criteria"), list):
        return rubric

    # Reuse canonical criterion_keys from sample_metadata when available so Sample & Rubric align 1:1
    sample_ref_to_key: Dict[str, str] = {}
    if "criterion_ref" in sample_metadata.columns and "criterion_key" in sample_metadata.columns:
        for ref_v, key_v in zip(sample_metadata["criterion_ref"], sample_metadata["criterion_key"]):
            if not pd.isna(ref_v) and not pd.isna(key_v):
                sample_ref_to_key.setdefault(str(ref_v).strip(), str(key_v).strip())

    groups_dict: Dict[str, Dict[str, Any]] = {}
    for g in rubric.get("groups") or []:
        if not isinstance(g, dict):
            continue
        gref = str(g.get("group_ref") or "").strip()
        if not gref:
            continue
        groups_dict[gref] = {
            "name": str(g.get("official_name") or gref),
            "official_group_code": g.get("official_group_code"),
            "max": g.get("max_points"),
            "sign": g.get("sign", "positive"),
            "tieu_chi": [tc.get("tieu_chi_ref") for tc in (g.get("tieu_chi") or []) if isinstance(tc, dict)],
        }

    items_dict: Dict[str, Dict[str, Any]] = {}
    for c in rubric.get("criteria") or []:
        if not isinstance(c, dict) or "ref" not in c:
            continue
        ref = str(c["ref"]).strip()
        gref = str(c.get("group_ref") or "").strip()
        ckey = sample_ref_to_key.get(ref) or f"{gref}.item_{ref.replace('.', '_')}"
        unc = c.get("uncertainty") if isinstance(c.get("uncertainty"), dict) else {}
        unc_notes = list(unc.get("notes") or [])
        if unc.get("status") not in (None, "resolved") and not unc_notes:
            unc_notes = [f"status={unc.get('status')}"]
        items_dict[ckey] = {
            "ref": ref,
            "group": gref,
            "tieu_chi": c.get("tieu_chi_ref"),
            "name": str(c.get("official_name") or c.get("official_text") or ref),
            "official_text": str(c.get("official_text") or ""),
            "kind": "event" if c.get("event_matchable") is True else "non_event",
            "event_matchable": c.get("event_matchable"),
            "mvp_scope": "recommend" if c.get("event_matchable") is True else None,
            "anchors_status": "official_definition",
            "scope_note": c.get("plain_language_summary") or c.get("matchability_rationale"),
            "uncertain": unc_notes,
            "uncertainty_status": unc.get("status"),
            "open_question_refs": list(unc.get("open_question_refs") or []),
            "keywords": [],
            "inclusion_rules": list(c.get("inclusion_rules") or []),
            "exclusion_rules": list(c.get("exclusion_rules") or []),
            "confusable_with": [],
            "evidence_summary": c.get("evidence_summary") or {},
        }

    norm_open_questions: List[Dict[str, Any]] = []
    for q in rubric.get("open_questions") or []:
        if not isinstance(q, dict):
            continue
        summary = str(q.get("summary") or q.get("question") or q.get("topic") or "")
        affected = [str(a).strip() for a in (q.get("affected") or []) if a is not None]
        norm_open_questions.append(
            {
                "id": str(q.get("id") or ""),
                "priority": q.get("priority"),
                "affected": affected,
                "topic": str(q.get("topic") or summary),
                "question": str(q.get("question") or summary),
            }
        )

    out = dict(rubric)
    out["groups"] = groups_dict
    out["items"] = items_dict
    out["open_questions"] = norm_open_questions
    return out


def _normalize_rubric_branch_v2(
    rubric_branch: ReferenceBranchDataset,
    normalized_rubric: Dict[str, Any],
) -> ReferenceBranchDataset:
    """Enrich `rubric_embeddings_metadata_v2.parquet` in-memory with `criterion_key` & `anchor_status`."""
    df = rubric_branch.metadata
    needs_enrich = any(
        col not in df.columns
        for col in ("criterion_key", "anchor_status", "criterion_anchors_status", "is_positive_target", "has_uncertain")
    )
    if not needs_enrich:
        return rubric_branch

    ref_to_key: Dict[str, str] = {}
    ref_to_unc: Dict[str, bool] = {}
    for k, item in (normalized_rubric.get("items") or {}).items():
        if isinstance(item, dict) and "ref" in item:
            ref = str(item["ref"]).strip()
            ref_to_key[ref] = k
            ref_to_unc[ref] = bool(item.get("uncertain")) or (
                item.get("uncertainty_status") not in (None, "resolved")
            )

    df_copy = df.copy()
    if "criterion_key" not in df_copy.columns:
        df_copy["criterion_key"] = [
            ref_to_key.get(str(r).strip()) if (r is not None and not pd.isna(r)) else None
            for r in df_copy["criterion_ref"]
        ]
    if "anchor_status" not in df_copy.columns:
        if "source_support" in df_copy.columns:
            df_copy["anchor_status"] = df_copy["source_support"].astype(str)
        else:
            df_copy["anchor_status"] = "official_definition"
    if "criterion_anchors_status" not in df_copy.columns:
        df_copy["criterion_anchors_status"] = "official_definition"
    if "is_positive_target" not in df_copy.columns:
        df_copy["is_positive_target"] = df_copy["group_id"].astype(str) != "P"
    if "has_uncertain" not in df_copy.columns:
        df_copy["has_uncertain"] = [
            ref_to_unc.get(str(r).strip(), False) if (r is not None and not pd.isna(r)) else False
            for r in df_copy["criterion_ref"]
        ]

    return ReferenceBranchDataset(
        branch_name=rubric_branch.branch_name,
        embeddings=rubric_branch.embeddings,
        metadata=df_copy,
        embeddings_path=rubric_branch.embeddings_path,
        metadata_path=rubric_branch.metadata_path,
    )


def load_all_assets(
    config_path: Path,
    project_root: Path | None = None,
    *,
    input_source_override: Optional[str] = None,
    db: Any = None,
    db_path_override: Optional[Path] = None,
    only_unclassified: Optional[bool] = None,
    exclude_cancelled: Optional[bool] = None,
) -> LoadedAssets:
    """Load all required input files (or SQLite DB events) using classification_config.yaml."""
    root = project_root if project_root is not None else Path.cwd()
    config = load_classification_config(config_path)
    paths_cfg = config.get("paths") or {}
    source_cfg = config.get("input_source") or {}

    def resolve(key: str, default: Optional[str] = None) -> Path:
        raw = paths_cfg.get(key, default)
        if not raw:
            raise ValueError(f"Missing required path key 'paths.{key}' in {config_path}")
        p = Path(raw)
        return p if p.is_absolute() else root / p

    source_mode = str(input_source_override or source_cfg.get("mode", "json")).strip().lower()
    if source_mode not in ("json", "database"):
        raise ValueError(f"Unsupported input_source mode {source_mode!r}. Expected 'database' or 'json'.")

    rubric_path = resolve("rubric_yaml")
    emb_cfg_path = resolve("embedding_config")
    sample_emb_path = resolve("sample_embeddings")
    sample_meta_path = resolve("sample_metadata")
    rubric_emb_path = resolve("rubric_embeddings")
    rubric_meta_path = resolve("rubric_metadata")

    if source_mode == "database":
        resolved_db_path = (
            Path(db_path_override)
            if db_path_override is not None
            else resolve("db_path", default="drl_database.db")
        )
        only_uncls = (
            bool(only_unclassified)
            if only_unclassified is not None
            else bool(source_cfg.get("only_unclassified", False))
        )
        excl_cancel = (
            bool(exclude_cancelled)
            if exclude_cancelled is not None
            else bool(source_cfg.get("exclude_cancelled", True))
        )
        events, events_sha256, events_path = load_events_from_database(
            db=db,
            db_path=resolved_db_path,
            only_unclassified=only_uncls,
            exclude_cancelled=excl_cancel,
        )
    else:
        events_path = resolve("events_json")
        events = load_events(events_path)
        events_sha256 = sha256_file(events_path)

    rubric_raw = load_yaml_file(rubric_path)
    embedding_config = load_json_file(emb_cfg_path)
    if not isinstance(embedding_config, dict):
        raise ValueError(f"Expected JSON object in {emb_cfg_path}")

    sample_branch = load_reference_branch("sample", sample_emb_path, sample_meta_path)
    rubric = _normalize_rubric_v2(rubric_raw, sample_branch.metadata)
    rubric_branch_raw = load_reference_branch("rubric", rubric_emb_path, rubric_meta_path)
    rubric_branch = _normalize_rubric_branch_v2(rubric_branch_raw, rubric)

    return LoadedAssets(
        config=config,
        events=events,
        events_path=events_path,
        events_sha256=events_sha256,
        rubric=rubric,
        rubric_path=rubric_path,
        embedding_config=embedding_config,
        embedding_config_path=emb_cfg_path,
        sample_branch=sample_branch,
        rubric_branch=rubric_branch,
        source_mode=source_mode,
    )
