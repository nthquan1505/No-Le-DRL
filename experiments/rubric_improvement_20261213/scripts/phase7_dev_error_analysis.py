"""Phase 7: Strict Dev-Only Error Analysis (Cohort 1 & Cohort 2 OOF Predictions).

NEVER reads locked_test_manifest.csv or any test data.
Inspects confusion pairs, per-criterion performance, Rubric V3 vs V2 rescues/breaks,
hub-magnet 3.9/3.10 false positives, and asymmetric E13 vs E33 behavior.
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EXP_DIR = PROJECT_ROOT / "experiments" / "rubric_improvement_20261213"
ARTIFACTS_DIR = EXP_DIR / "artifacts"
DEV_OUT_DIR = ARTIFACTS_DIR / "dev_cv"
OOF_DIR = DEV_OUT_DIR / "oof_predictions"


def analyze_errors(oof_df: pd.DataFrame, gold_df: pd.DataFrame, *, name: str) -> Dict[str, Any]:
    m = gold_df[["record_id", "Ma_Muc", "title"]].merge(
        oof_df, on="record_id", how="inner"
    )
    errs = m[m["top_candidate_criterion_ref"].astype(str) != m["Ma_Muc"].astype(str)].copy()
    conf_pairs = Counter(
        zip(errs["Ma_Muc"].astype(str), errs["top_candidate_criterion_ref"].astype(str))
    )
    print(f"\n=== ERROR ANALYSIS: {name} (N={len(m)}, Correct={len(m)-len(errs)} [{1 - len(errs)/len(m):.1%}], Errors={len(errs)}) ===")
    print("  Top-12 Confusion Pairs (Gold -> Predicted):")
    for (g, p), cnt in conf_pairs.most_common(12):
        print(f"    {g} -> {p}: {cnt}")
    print("  Sample Error Cases (up to 10):")
    for _, r in errs.head(10).iterrows():
        print(
            f"    [{r['record_id']}] Gold={r['Ma_Muc']} Pred={r['top_candidate_criterion_ref']} "
            f"(S={r['sample_top1']}, R={r['rubric_top1']}) | {str(r['title'])[:75]}"
        )
    return {
        "model": name,
        "total": len(m),
        "errors": len(errs),
        "top_confusion_pairs": [
            {"gold": g, "pred": p, "count": int(c)} for (g, p), c in conf_pairs.most_common(15)
        ],
    }


def main() -> None:
    c1_dev = pd.concat(
        [
            pd.read_csv(EXP_DIR / "train_manifest.csv", dtype=str, keep_default_na=False),
            pd.read_csv(EXP_DIR / "dev_manifest.csv", dtype=str, keep_default_na=False),
        ],
        ignore_index=True,
    )
    c2_dev = pd.read_csv(ARTIFACTS_DIR / "cohort2_dev_cv_manifest.csv", dtype=str, keep_default_na=False)

    summaries = []
    for label, oof_file, gold_df in [
        ("C1_F3_B3_rubric_only_V3", "c1_f3_B3_rubric_only_V3.csv", c1_dev),
        ("C1_F3_B1_2branch_hier_V3", "c1_f3_B1_2branch_hier_V3.csv", c1_dev),
        ("C1_F3_B4_flatZF_V3_a65", "c1_f3_B4_flatZF_V3_a65.csv", c1_dev),
        ("C2_B3_rubric_only_V3", "c2_B3_rubric_only_V3.csv", c2_dev),
        ("C2_B1_2branch_hierZF_V3", "c2_B1_2branch_hierZF_V3.csv", c2_dev),
        ("C2_B4_flatZF_V3_a65", "c2_B4_flatZF_V3_a65.csv", c2_dev),
    ]:
        oof = pd.read_csv(OOF_DIR / oof_file, dtype=str, keep_default_na=False)
        summaries.append(analyze_errors(oof, gold_df, name=label))

    # Inspect per-criterion metrics for B3-V2 vs B3-V3 and B0 vs B1/B4 on C1 and C2
    pc = pd.read_csv(DEV_OUT_DIR / "per_criterion_metrics_dev.csv")
    print("\n=== COHORT 2 PER-CRITERION TOP-1 F1 (A0 vs B0-Hier vs B1-HierZF vs B3-V2 vs B3-V3 vs B4-a65) ===")
    c2_pc = pc[pc["dataset"] == "C2_OfficialDevCV_TitleOnly"].copy()
    c2_pc["short_m"] = c2_pc["model_id"].str.replace("C2__", "", regex=False)
    piv = c2_pc.pivot(index="criterion_ref", columns="short_m", values="top1_f1")
    cols_show = [c for c in ["A0_flat_knn", "B0_2branch_hier_V2", "B1_2branch_hierZF_V3", "B4_flatZF_V3_a65", "B3_rubric_only_V2", "B3_rubric_only_V3"] if c in piv.columns]
    sup_map = c2_pc.groupby("criterion_ref")["support"].first()
    piv_out = piv[cols_show].copy()
    piv_out.insert(0, "support", sup_map)
    print(piv_out.round(3).to_string())

    print("\n=== COHORT 1 F3 PER-CRITERION TOP-1 F1 ===")
    c1_pc = pc[pc["dataset"] == "C1_DevCV_F3_Sanitized_Primary"].copy()
    c1_pc["short_m"] = c1_pc["model_id"].str.replace("C1__F3_Sanitized_Primary__", "", regex=False).str.replace("C1__F3__", "", regex=False)
    piv1 = c1_pc.pivot(index="criterion_ref", columns="short_m", values="top1_f1")
    cols1 = [c for c in ["A0_flat_knn", "B0_2branch_hier_V2", "B1_2branch_hier_V3", "B4_flatZF_V3_a65", "B3_rubric_only_V2", "B3_rubric_only_V3"] if c in piv1.columns]
    piv1_out = piv1[cols1].copy()
    piv1_out.insert(0, "support", c1_pc.groupby("criterion_ref")["support"].first())
    print(piv1_out.round(3).to_string())

    (DEV_OUT_DIR / "dev_error_analysis_summary.json").write_text(
        json.dumps(summaries, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    # Also build per_fold_results.csv across all saved OOF prediction files
    import json as _json
    from sklearn.metrics import f1_score as _f1
    fold_rows = []
    for fpath in sorted(OOF_DIR.glob("*.csv")):
        odf = pd.read_csv(fpath, dtype=str, keep_default_na=False)
        is_c2 = fpath.name.startswith("c2_")
        gold_ref = c2_dev if is_c2 else c1_dev
        ds_lbl = "C2_OfficialDevCV" if is_c2 else "C1_DevCV"
        merged = gold_ref[["record_id", "Ma_Muc"]].merge(odf, on="record_id", how="inner")
        for cvf, grp in merged.groupby("cv_fold"):
            yt = grp["Ma_Muc"].astype(str).tolist()
            yp = grp["top_candidate_criterion_ref"].astype(str).tolist()
            obs = sorted(set(yt))
            t1 = sum(1 for a, b in zip(yt, yp) if a == b) / max(1, len(yt))
            t3 = 0
            mrr_s = 0.0
            for _, rr in grp.iterrows():
                c10 = _json.loads(rr["top10_fused_criteria"])
                g = str(rr["Ma_Muc"])
                if g in c10[:3]:
                    t3 += 1
                if g in c10:
                    mrr_s += 1.0 / (c10.index(g) + 1)
            mf1 = float(_f1(yt, yp, labels=obs, average="macro", zero_division=0))
            fold_rows.append(
                {
                    "dataset": ds_lbl,
                    "model_file": fpath.stem,
                    "cv_fold": str(cvf),
                    "n_records": len(grp),
                    "top1_accuracy": round(t1, 6),
                    "top3_accuracy": round(t3 / max(1, len(grp)), 6),
                    "mrr": round(mrr_s / max(1, len(grp)), 6),
                    "macro_f1_observed": round(mf1, 6),
                }
            )
    pd.DataFrame(fold_rows).to_csv(DEV_OUT_DIR / "per_fold_results.csv", index=False, encoding="utf-8-sig")
    print(f"\nSaved per_fold_results.csv ({len(fold_rows)} fold-model rows).")


if __name__ == "__main__":
    main()
