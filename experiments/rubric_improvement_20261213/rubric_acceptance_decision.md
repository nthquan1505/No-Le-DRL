# Final Rubric Acceptance Decision (Mandatory Section 11 Verdict)

- **Experiment ID:** `rubric_improvement_20261213`
- **Evaluated Rubric Version:** `khtn-drl-rubric-v3.1-improved-leakage-safe`
- **Decision Date:** `2026-12-13`

---

## 1. Overall Acceptance Decision
> **DECISION: `D. Insufficient evidence — Cannot conclude yet`**

This verdict is selected strictly per Section 11 decision rules because multiple decisive validation prerequisites remain unmet across statistical power, institutional policy currency, and real-event generalization:
1. The untouched real-event Locked Test contains only **`N = 19` records (`19` families)** across **`6/18` criteria** (`1` event = `5.26 pp`), leaving `12/18` event-matchable criteria completely unobserved and `14/18` below 2 independent families.
2. Current institutional DRL regulation is unavailable in the workspace (`QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020` is expired), leaving the **Policy Fidelity Hard Gate incomplete** (`Q-001..Q-017` and `3.6/3.11/6.4` unresolved).
3. Paired differences on the untouched `N=19` Locked Test exhibit wide confidence intervals (e.g., `B3-V3 vs B3-V2`: `+26.32 pp`, 95% CI `[+10.53, +47.37]`, `p = 0.0625`; `E13_B4 vs E13_A0`: `-15.79 pp`, 95% CI `[-31.58, 0.00]`).
4. Strong development gains in `2-branch-kNN` (`+9.9` to `+15.3 pp`) did **not** transfer to Top-1 improvement over `A0 flat-kNN` (`57.89%`) or `B0_Hier_V2` (`57.89%`) on the untouched `N=19` real-event Locked Test.
5. Semantic evaluation was conducted by a single evaluator without dual human or CTSV review.

---

## 2. Two Independent Judgments (Section 11.1)

### Judgment 1 — Is the Rubric itself sufficiently good?
**Finding: Substantively improved over `rubric_v2`, conditionally informative for research, but NOT yet validated for autonomous policy use.**
- *What improved:* Adding 125 balanced provenance-tracked anchors, removing `3.9/3.10` boilerplate hubs, purging `3.3` noise (`CHG-08`), and codifying two-sided boundaries lifted standalone Rubric matching (`B3-V3` vs `B3-V2`) across every cohort (`+24.71 pp` C1 Dev, `+26.32 pp` C1 Locked Test, `+12.06 pp` C2 Dev, `+13.43 pp` C2 Holdout).
- *What blocks full validation:* Expired normative baseline (`QĐ 1028/2020`), unresolved policy scope questions (`Q-001..Q-017`), sparse empirical coverage for `7` criteria (`<= 3` Dev families or `0` samples), and single-evaluator assessment.

### Judgment 2 — Does the improved Rubric make the complete model (`2-branch-kNN`) better?
**Finding: Improves `2-branch-kNN` significantly on large title-only cohorts and C1 Dev when paired with `zero_fill`, but fails to outperform `flat-kNN (A0)` or `B0_Hier_V2` on the untouched `N=19` full-post Locked Test.**
- On **Cohort 2 Dev (`N=746`)** and **Cohort 2 Historical Holdout (`N=134`)**: `B1_HierZF_V3` beats `B0_Hier_V2` (`53.49% -> 62.60%` Dev; `52.99% -> 65.67%` Holdout, `p = 0.0095`) with net positive Rubric rescue (`+13` on C2 Dev) and `0` `3.9/3.10` false positives; `B4_flatZF_V3_a65` reaches `63.40%` Dev / `67.91%` Holdout (nearly matching `A0` while boosting Macro-F1).
- On **Cohort 1 Dev (`N=85`, `E13`)**: `E13_B1_FlatZF_V3` reaches `70.59%` vs `E13_B0_FlatZF_V2` `55.29%` (`+15.29 pp`, `p = 0.00235`) and `E13_A0` `63.53%`.
- On **Cohort 1 Untouched Locked Test (`N=19`)**: `E13_B1_HierZF_V3` achieves higher Top-3 (`84.21%`) and `100%` selective precision (`4/4 @ 21.05%` cov), **but Top-1 (`52.63%`, `10/19`) trails `E13_A0` (`57.89%`, `11/19`) and `E13_B0_Hier_V2` (`57.89%`, `11/19`)**, while uncalibrated `min_max` flat fusion (`B1_FlatZF` `31.58%`, `B4` `42.11%`) hurts Sample accuracy (`ECE = 0.3073`).

---

## 3. Summary of Required 10 Evidence Points (Section 11.2)
1. **Overall Decision:** `D. Insufficient evidence — Cannot conclude yet`.
2. **Dimension Quality Scores:** Policy fidelity `2/4` (Hard Gate incomplete), Semantic clarity `3/4`, Coverage `2/4`, Anchor reliability `3/4` (Hard Gate passed), Empirical validity `2/4`.
3. **Key Supporting Evidence:** [`rubric_quality_scorecard.csv`](rubric_quality_scorecard.csv), [`artifacts/dev_cv/aggregate_metrics_dev.csv`](artifacts/dev_cv/aggregate_metrics_dev.csv), [`artifacts/locked_test/aggregate_metrics_locked_test.csv`](artifacts/locked_test/aggregate_metrics_locked_test.csv).
4. **Best-Supported Criteria (Research Use Only w/ Review Guard):** `1.6, 1.9, 3.5, 4.3, 4.5`.
5. **Unreliable / Insufficiently Supported Criteria:** `1.5, 2.2, 2.3, 3.1, 3.2, 3.3, 3.8, 3.9, 3.10, 3.12, 3.13, 4.2, 4.6`, plus `null` items `3.6, 3.11, 6.4`.
6. **Remaining Policy Uncertainties:** Current replacement regulation for `QĐ 1028/2020`, `3.6/3.11/6.4` matchability, `1.9 vs 3.5` talkshow boundary (`Q-001/Q-007`), `4.3 vs 4.5` (`Q-011`), `3.3` mobilization scope (`Q-009`), `1.6 vs 3.1` law/social quizzes (`Q-005`).
7. **Data-Quality Limitations:** `166/199` CSV-vs-DB `event_id` mismatches, `2` exact-URL category conflicts, `103` suspicious/unverified crawled rows excluded leaving only `104` eligible full-post rows (`19` in Locked Test), and title-only `sample_embeddings.npy` mismatch against full posts (`-11.76 pp` on `A0` when queried with `V3`).
8. **Model Performance Evidence:** Significant `B3` Rubric gains in all cohorts, architectural fix `zero_fill` removing `63–76` FPs, asymmetric `E13` outperforming symmetric `E33` on `Sample` retrieval, but `N=19` Locked Test Top-1 regression under `min_max` flat fusion.
9. **Generalization Verdict:** Standalone semantic improvements in Rubric descriptions/anchors generalize positively to unseen full-post activities (`0% -> 26.32%`), **whereas complete `2-branch-kNN` fusion gains over `flat-kNN` are NOT yet generalized on untouched real-event posts**.
10. **Conditions Required Before Full Acceptance (`Option A` or `B`):**
    - Replace `QĐ 1028/2020` with current HCMUS CTSV regulation and obtain dual CTSV sign-off on `Q-001..Q-017`.
    - Expand verified full-post Locked Test corpus to **`>= 5` independent families per criterion** (target `>= 100` untouched test families across `15–18` criteria).
    - Replace raw `min_max` flat branch normalization (`B4`) with confidence-gated fusion or preserve `zero_fill` hierarchical margin gating (`B1_HierZF`) alongside length-matched Sample indexing.
