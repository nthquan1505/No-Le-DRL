"""Test 11: Production artifact baseline snapshot & byte-for-byte integrity verification."""

from __future__ import annotations

from pathlib import Path

from evaluation.benchmark_3x3.benchmark_3x3.integrity import (
    collect_production_baseline_snapshot,
    verify_production_integrity,
)


def test_production_integrity_detects_single_byte_tampering(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / "src" / "classification").mkdir(parents=True)
    (repo / "configs").mkdir(parents=True)
    (repo / "data" / "raw").mkdir(parents=True)
    (repo / "data" / "processed" / "cls_index").mkdir(parents=True)
    (repo / "outputs" / "rubric_rebuild_v2").mkdir(parents=True)

    prod_py = repo / "src/classification/sample.py"
    prod_py.write_text("def f():\n    return 1\n", encoding="utf-8")
    (repo / "configs/classification_config.yaml").write_text("config_status: ok\n", encoding="utf-8")

    snap = collect_production_baseline_snapshot(repo)
    ok_res = verify_production_integrity(snap, repo, check_git_status=False)
    assert ok_res["status"] == "PASS"
    assert ok_res["mismatches"] == []

    # Mutate 1 byte in production source -> MUST trigger CRITICAL_INTEGRITY_FAILURE
    prod_py.write_text("def f():\n    return 2\n", encoding="utf-8")
    fail_res = verify_production_integrity(snap, repo, check_git_status=False)
    assert fail_res["status"] == "CRITICAL_INTEGRITY_FAILURE"
    assert len(fail_res["mismatches"]) == 1
    assert fail_res["mismatches"][0]["path"] == "src/classification/sample.py"
