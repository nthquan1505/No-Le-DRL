"""Production artifact baseline snapshot and byte-for-byte integrity verification."""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


ALLOWED_NEW_PREFIXES = ("evaluation/", "outputs/benchmark_3x3_v2/")


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file without loading large binaries into RAM."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_output(args: List[str], project_root: Path) -> str:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout.strip()
    except Exception:
        return "UNAVAILABLE"


def _git_status_lines(project_root: Path) -> List[str]:
    try:
        proc = subprocess.run(
            ["git", "status", "--short", "-u"],
            cwd=str(project_root),
            capture_output=True,
            text=True,
            check=True,
        )
        return [line.rstrip("\r\n") for line in proc.stdout.splitlines() if line.strip()]
    except Exception:
        return []


def _record_file_entry(rel_path: str, project_root: Path) -> Dict[str, Any]:
    path = project_root / rel_path
    if not path.exists():
        return {"path": rel_path, "exists": False, "size_bytes": None, "sha256": None}
    return {
        "path": rel_path,
        "exists": True,
        "size_bytes": int(path.stat().st_size),
        "sha256": sha256_file(path),
    }


def collect_protected_file_paths(
    project_root: Path,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, List[str]]:
    """Collect categorized relative paths of all protected production files."""
    src_files: List[str] = []
    cls_dir = project_root / "src" / "classification"
    if cls_dir.exists():
        for p in sorted(cls_dir.rglob("*.py")):
            src_files.append(p.relative_to(project_root).as_posix())
    for extra in (
        "src/embedder.py",
        "src/vector_ops.py",
        "src/db_event_adapter.py",
        "database/drl_db_manager.py",
        "app.py",
        "prototype/app.js",
        "prototype/index.html",
        "prototype/styles.css",
    ):
        if (project_root / extra).exists():
            src_files.append(extra)

    config_files: List[str] = []
    for rel in (
        "configs/classification_config.yaml",
        "configs/model_config.py",
        "requirements.txt",
        "pyproject.toml",
    ):
        if (project_root / rel).exists():
            config_files.append(rel)

    paths_cfg = (config or {}).get("paths") or {}
    sample_dataset = str(paths_cfg.get("sample_dataset") or "data/raw/activities_sample.csv")
    sample_metadata = str(paths_cfg.get("sample_metadata") or "data/processed/cls_index/sample_metadata.parquet")
    sample_embeddings = str(paths_cfg.get("sample_embeddings") or "data/processed/cls_index/sample_embeddings.npy")
    sample_files = [
        sample_dataset,
        sample_metadata,
        sample_embeddings,
        "data/processed/cls_index/embedding_config.json",
        "data/raw/rubric.yaml",
    ]

    rubric_files = [
        str(paths_cfg.get("rubric_yaml") or "outputs/rubric_rebuild_v2/rubric_v2.yaml"),
        str(paths_cfg.get("rubric_prototypes") or "outputs/rubric_rebuild_v2/rubric_prototypes_v2.jsonl"),
        str(paths_cfg.get("rubric_embeddings") or "outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy"),
        str(paths_cfg.get("rubric_metadata") or "outputs/rubric_rebuild_v2/rubric_embeddings_metadata_v2.parquet"),
        str(paths_cfg.get("embedding_config") or "outputs/rubric_rebuild_v2/rubric_embedding_config_v2.json"),
        "outputs/rubric_rebuild_v2/sample_branch_integrity_v2.json",
    ]

    shadow_cfg = (config or {}).get("shadow_db") or {}
    db_rel = str(shadow_cfg.get("database_path") or "drl_database.db")
    output_and_db_files: List[str] = []
    for rel in (
        "outputs/classification_events.json",
        "outputs/classification_run_report.md",
        "data/generated/events_query_embeddings.npy",
        "data/generated/events_query_metadata.json",
        "data/generated/events_cls_multivector_embeddings.npz",
        "data/generated/events_cls_multivector_metadata.json",
        "data/generated/events_rec_embeddings.npy",
        "data/generated/events_rec_metadata.json",
        db_rel,
        f"{db_rel}-shm",
        f"{db_rel}-wal",
    ):
        if (project_root / rel).exists():
            output_and_db_files.append(rel)

    return {
        "production_source": sorted(dict.fromkeys(src_files)),
        "production_config": sorted(dict.fromkeys(config_files)),
        "sample_artifacts": sorted(dict.fromkeys(sample_files)),
        "rubric_v2_artifacts": sorted(dict.fromkeys(rubric_files)),
        "preexisting_outputs_and_db": sorted(dict.fromkeys(output_and_db_files)),
    }


def collect_production_baseline_snapshot(
    project_root: Path,
    config: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Capture Git metadata and SHA-256 hashes of all protected production artifacts."""
    root = Path(project_root).resolve()
    categorized = collect_protected_file_paths(root, config=config)

    categories_payload: Dict[str, Dict[str, Dict[str, Any]]] = {}
    flat_hashes: Dict[str, Dict[str, Any]] = {}
    for category, rel_paths in categorized.items():
        cat_map: Dict[str, Dict[str, Any]] = {}
        for rel in rel_paths:
            entry = _record_file_entry(rel, root)
            cat_map[rel] = entry
            flat_hashes[rel] = entry
        categories_payload[category] = cat_map

    return {
        "schema_version": "production-baseline-snapshot-v1",
        "captured_at_utc": datetime.now(timezone.utc).isoformat(),
        "project_root": str(root),
        "git": {
            "commit": _git_output(["rev-parse", "HEAD"], root),
            "branch": _git_output(["rev-parse", "--abbrev-ref", "HEAD"], root),
            "status_short": _git_status_lines(root),
        },
        "categories": categories_payload,
        "protected_files": flat_hashes,
        "total_protected_files": len(flat_hashes),
    }


def _parse_git_status_path(status_line: str) -> str:
    text = status_line[3:] if len(status_line) > 3 else status_line
    text = text.strip()
    if " -> " in text:
        text = text.split(" -> ", 1)[1].strip()
    if text.startswith('"') and text.endswith('"'):
        text = text[1:-1]
    return text.replace("\\", "/")


def verify_production_integrity(
    baseline_snapshot: Dict[str, Any],
    project_root: Path,
    *,
    allowed_new_prefixes: tuple[str, ...] = ALLOWED_NEW_PREFIXES,
    check_git_status: bool = True,
) -> Dict[str, Any]:
    """Compare current protected files and Git state against baseline snapshot byte-for-byte."""
    root = Path(project_root).resolve()
    protected = baseline_snapshot.get("protected_files") or {}
    mismatches: List[Dict[str, Any]] = []
    verified_files: Dict[str, Dict[str, Any]] = {}

    for rel_path, expected in protected.items():
        current = _record_file_entry(rel_path, root)
        matches = (
            current["exists"] == expected["exists"]
            and current["size_bytes"] == expected["size_bytes"]
            and current["sha256"] == expected["sha256"]
        )
        verified_files[rel_path] = {
            "expected_sha256": expected.get("sha256"),
            "current_sha256": current.get("sha256"),
            "expected_size": expected.get("size_bytes"),
            "current_size": current.get("size_bytes"),
            "matches": matches,
        }
        if not matches:
            mismatches.append(
                {
                    "path": rel_path,
                    "reason": "file_missing" if not current["exists"] else "hash_or_size_mismatch",
                    "expected_sha256": expected.get("sha256"),
                    "current_sha256": current.get("sha256"),
                }
            )

    baseline_git = baseline_snapshot.get("git") or {}
    current_commit = _git_output(["rev-parse", "HEAD"], root) if check_git_status else baseline_git.get("commit")
    current_branch = _git_output(["rev-parse", "--abbrev-ref", "HEAD"], root) if check_git_status else baseline_git.get("branch")
    current_status = _git_status_lines(root) if check_git_status else list(baseline_git.get("status_short") or [])

    baseline_status_set = set(baseline_git.get("status_short") or [])
    unexpected_git_changes: List[str] = []
    if check_git_status and baseline_git.get("commit") not in (None, "UNAVAILABLE"):
        for line in current_status:
            if line in baseline_status_set:
                continue
            rel = _parse_git_status_path(line)
            if any(rel.startswith(prefix) for prefix in allowed_new_prefixes):
                continue
            unexpected_git_changes.append(line)

        # Also check if any baseline dirty file reverted/changed its git status unexpectedly
        current_status_set = set(current_status)
        for old_line in baseline_status_set:
            if old_line not in current_status_set:
                unexpected_git_changes.append(f"CHANGED_FROM_BASELINE: {old_line}")

    git_head_ok = (not check_git_status) or (
        current_commit == baseline_git.get("commit") and current_branch == baseline_git.get("branch")
    )
    all_ok = (len(mismatches) == 0) and (len(unexpected_git_changes) == 0) and git_head_ok

    return {
        "schema_version": "production-integrity-verification-v1",
        "verified_at_utc": datetime.now(timezone.utc).isoformat(),
        "status": "PASS" if all_ok else "CRITICAL_INTEGRITY_FAILURE",
        "all_protected_files_match": len(mismatches) == 0,
        "git_head_unchanged": git_head_ok,
        "unexpected_git_changes": unexpected_git_changes,
        "mismatches": mismatches,
        "total_checked_files": len(protected),
        "git": {
            "baseline_commit": baseline_git.get("commit"),
            "current_commit": current_commit,
            "baseline_branch": baseline_git.get("branch"),
            "current_branch": current_branch,
            "current_status_short": current_status,
        },
        "verified_files": verified_files,
    }


def write_json(path: Path, payload: Dict[str, Any]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def load_json(path: Path) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))
