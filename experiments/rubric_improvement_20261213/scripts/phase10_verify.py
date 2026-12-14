import hashlib
import re
from pathlib import Path

ROOT = Path(r"c:\Users\Dell\Desktop\HOCTAP\HCMUS\CT\VA DRL\No-Le-DRL")
EXP = ROOT / "experiments" / "rubric_improvement_20261213"
BACKUP = Path(r"C:\Users\Dell\.gemini\antigravity\brain\a23cacb1-943f-4216-8c47-e389b5b570b8\scratch\backup_pre_redesign")

# 1. Verify read-only input hashes against data_inventory.md prefixes
inv_text = (EXP / "data_inventory.md").read_text(encoding="utf-8")
inv_rows = re.findall(r"\|\s*`([^`]+)`\s*\|\s*`([^`]+)`\s*\|[^|]*\|[^|]*\|\s*`([0-9a-f]{16})\.\.\.`", inv_text)
print(f"=== 1. READ-ONLY INPUT HASH CHECK ({len(inv_rows)} files) ===")
all_hash_ok = True
for name, rel_path, expected_prefix in inv_rows:
    fp = ROOT / rel_path
    if not fp.exists():
        print(f"  MISSING: {rel_path}")
        all_hash_ok = False
        continue
    actual = hashlib.sha256(fp.read_bytes()).hexdigest()
    ok = actual.startswith(expected_prefix)
    if not ok:
        all_hash_ok = False
    print(f"  {'OK' if ok else 'MISMATCH'}: {rel_path} ({actual[:16]}... == {expected_prefix}...)")

# 2. Verify required Section 14 deliverables inside EXP root
required_files = [
    # 14.1 Data audit
    "data_inventory.md",
    "source_reconciliation.csv",
    "identity_matching_audit.csv",
    "unverified_records.csv",
    "suspicious_matches.csv",
    "event_family_audit.csv",
    "label_provenance_manifest.csv",
    # 14.2 Dataset splits
    "train_manifest.csv",
    "dev_manifest.csv",
    "locked_test_manifest.csv",
    "split_summary.json",
    "leakage_audit.md",
    # 14.3 Rubric artifacts
    "rubric_improved.yaml",
    "rubric_improved.json",
    "rubric_improved.md",
    "anchor_bank_train_only.csv",
    "anchor_provenance.csv",
    "criterion_coverage.csv",
    "rubric_change_log.md",
    "rubric_validation_report.md",
    "rubric_quality_scorecard.csv",
    "rubric_acceptance_decision.md",
    # 14.4 Model artifacts
    "flat_knn_config.json",
    "two_branch_knn_config.json",
    "experiment_config.json",
    "artifacts/dev_cv/aggregate_metrics_dev.csv",
    "artifacts/dev_cv/per_criterion_metrics_dev.csv",
    "artifacts/dev_cv/matrix_3x3_dev_results.csv",
    "artifacts/dev_cv/statistical_comparisons_dev.csv",
    "artifacts/dev_cv/branch_contribution_dev.csv",
    "artifacts/dev_cv/calibration_dev_results.csv",
    "artifacts/dev_cv/per_fold_results.csv",
    "artifacts/locked_test/freeze_manifest.json",
    "artifacts/locked_test/aggregate_metrics_locked_test.csv",
    "artifacts/locked_test/per_criterion_metrics_locked_test.csv",
    "artifacts/locked_test/matrix_3x3_locked_test.csv",
    "artifacts/locked_test/statistical_comparisons_locked_test.csv",
    "artifacts/locked_test/branch_contribution_locked_test.csv",
    "artifacts/locked_test/calibration_locked_test.csv",
    # 14.5 Research reports
    "rubric_improvement_report.md",
    "model_comparison_report.md",
    "rubric_quality_assessment.md",
    "final_research_summary.md",
]

print(f"\n=== 2. SECTION 14 DELIVERABLES CHECK ({len(required_files)} paths) ===")
all_files_ok = True
for rel in required_files:
    fp = EXP / rel
    exists = fp.exists()
    size = fp.stat().st_size if exists else 0
    ok = exists and size > 0
    if not ok:
        all_files_ok = False
    print(f"  {'OK' if ok else 'FAIL'}: {rel} ({size} bytes)")

# 3. Verify frozen manifest hashes unchanged
print("\n=== 3. FROZEN LOCKED-TEST ARTIFACT HASH CHECK ===")
import json
fm = json.loads((EXP / "artifacts/locked_test/freeze_manifest.json").read_text(encoding="utf-8"))
all_frozen_ok = True
for name, expected_sha in fm["hashes"].items():
    fp = EXP / name
    if not fp.exists():
        fp = EXP / "artifacts/locked_test" / name
    actual_sha = hashlib.sha256(fp.read_bytes()).hexdigest()
    ok = actual_sha == expected_sha
    if not ok:
        all_frozen_ok = False
    print(f"  {'OK' if ok else 'MODIFIED'}: {name} ({actual_sha[:16]}...)")

print("\n=== 4. UI BACKUP CHECK ===")
backup_ok = BACKUP.exists() and any(BACKUP.iterdir())
print(f"  {'OK' if backup_ok else 'MISSING'}: {BACKUP}")

print("\nSUMMARY:", {
    "all_readonly_inputs_intact": all_hash_ok,
    "all_deliverables_present": all_files_ok,
    "all_frozen_hashes_intact": all_frozen_ok,
    "ui_backup_intact": backup_ok,
})
assert all_hash_ok and all_files_ok and all_frozen_ok and backup_ok
