from pathlib import Path
import pandas as pd

EXP = Path(r"c:\Users\Dell\Desktop\HOCTAP\HCMUS\CT\VA DRL\No-Le-DRL\experiments\rubric_improvement_20261213")

lines = []
lines.append("=== C1 DEV PER CRITERION (E13) ===")
pc = pd.read_csv(EXP / "artifacts/dev_cv/per_criterion_metrics_dev.csv")
sub_pc1 = pc[(pc["dataset"] == "C1_DevCV_E13_Asymmetric") & (pc["support"] > 0) & pc["model_id"].isin([
    "C1_E13__E13_A0_flat_knn_V1", "C1_E13__E13_B0_Hier_V2", "C1_E13__E13_B1_HierZF_V3", "C1_E13__E13_B1_FlatZF_V3", "C1_E13__E13_B4_FlatZF_V3_a65"
])]
lines.append(sub_pc1[["model_id", "criterion_ref", "support", "top1_hits", "top1_precision", "top1_recall", "top1_f1", "auto_coverage"]].to_string(index=False))

lines.append("\n=== C2 DEV PER CRITERION ===")
sub_pc2 = pc[(pc["dataset"] == "C2_OfficialDevCV_TitleOnly") & (pc["support"] > 0) & pc["model_id"].isin([
    "C2__A0_flat_knn", "C2__B0_2branch_hier_V2", "C2__B1_2branch_hierZF_V3", "C2__B4_flatZF_V3_a65"
])]
lines.append(sub_pc2[["model_id", "criterion_ref", "support", "top1_hits", "top1_precision", "top1_recall", "top1_f1", "auto_coverage"]].to_string(index=False))

lines.append("\n=== LOCKED TEST EVENT-BY-EVENT COMPARISON (N=19) ===")
lt_dir = EXP / "artifacts/locked_test/predictions"
a0 = pd.read_csv(lt_dir / "C1_LockedTest_F3_E13__E13_A0_flat_knn_V1.csv")
b0 = pd.read_csv(lt_dir / "C1_LockedTest_F3_E13__E13_B0_Hier_V2.csv")
b1h = pd.read_csv(lt_dir / "C1_LockedTest_F3_E13__E13_B1_HierZF_V3.csv")
b4 = pd.read_csv(lt_dir / "C1_LockedTest_F3_E13__E13_B4_FlatZF_V3_a65.csv")
b3v2 = pd.read_csv(lt_dir / "C1_LockedTest_F3_E33__B3_rubric_only_V2.csv")
b3v3 = pd.read_csv(lt_dir / "C1_LockedTest_F3_E33__B3_rubric_only_V3.csv")
lt_man = pd.read_csv(EXP / "locked_test_manifest.csv")
merged = lt_man[["record_id", "event_family_id", "Ma_Muc", "explicit_drl_leakage_flag", "title"]].copy()
merged["A0_V1"] = a0["top_candidate_criterion_ref"]
merged["B0_V2"] = b0["top_candidate_criterion_ref"]
merged["B1_V3H"] = b1h["top_candidate_criterion_ref"]
merged["B1_Dec"] = b1h["status"]
merged["B4_V3F"] = b4["top_candidate_criterion_ref"]
merged["B3_V2"] = b3v2["top_candidate_criterion_ref"]
merged["B3_V3"] = b3v3["top_candidate_criterion_ref"]
merged["title"] = merged["title"].str[:38]
lines.append(merged.to_string(index=False))

lines.append("\n=== ANCHOR & BOUNDARY EXAMPLES BY CRITERION ===")
ab = pd.read_csv(EXP / "anchor_bank_train_only.csv")
for crit in sorted(ab["criterion_code"].astype(str).unique()):
    sub = ab[(ab["criterion_code"].astype(str) == crit) & (ab["anchor_type"].isin(["boundary_example", "exclusion_example", "typical_example"]))][["anchor_id", "anchor_type", "source_record_id", "source_event_family_id", "identity_verification_status", "anchor_text"]].head(4)
    if len(sub) > 0:
        lines.append(f"\nCriterion {crit} anchors:")
        for _, r in sub.iterrows():
            lines.append(f"  {r['anchor_id']} [{r['anchor_type']}] {r['source_record_id']} ({r['source_event_family_id']}, {r['identity_verification_status']}): {str(r['anchor_text'])[:100]}")

out = "\n".join(lines)
print(out[:7000])
if len(out) > 7000:
    print("\n--- PART 2 ---\n")
    print(out[7000:15000])
if len(out) > 15000:
    print("\n--- PART 3 ---\n")
    print(out[15000:])
