# Final Research Summary

- **Experiment Directory:** `experiments/rubric_improvement_20261213/`
- **Frozen Rubric:** `khtn-drl-rubric-v3.1-improved-leakage-safe` ([`rubric_improved.yaml`](rubric_improved.yaml))
- **Mandatory Acceptance Decision:** **`D. Insufficient evidence — Cannot conclude yet`** ([`rubric_acceptance_decision.md`](rubric_acceptance_decision.md))

---

## Executive Answers to the 9 Research Questions

### 1. Did the Rubric itself become better?
**Yes — semantically and structurally.** Compared with source-first `rubric_v2` (`0` anchors, `11.76%` C1 Dev / `0.00%` Locked Test Rubric-only accuracy), `v3.1` adds crisp operational descriptions, two-sided confusion boundaries (`1.9↔3.5`, `4.3↔4.5`, `1.6↔3.1`), `3.9/3.10` boilerplate exclusions, cleaned `3.3` mobilization cues (`CHG-08`), and `125` balanced train-only provenance-tracked prototypes. This raised standalone Rubric-only Top-1 accuracy (`B3-V3` vs `B3-V2`) in **all four evaluations**: `+24.71 pp` on C1 Dev (`36.47%`), `+26.32 pp` on untouched C1 Locked Test (`26.32%`, `5/19` vs `0/19`), `+12.06 pp` on C2 Dev (`28.42%`), and `+13.43 pp` on C2 Holdout (`27.61%`).

### 2. Is the improvement sufficiently supported by evidence?
**Partially — yes for semantic alignment, no for full deployment.** Paired family-clustered bootstrap tests confirm statistically significant standalone Rubric gains on Dev (`p = 0.00032` C1 Dev, `p < 0.0005` C2 Dev). However, statutory policy evidence is incomplete (`QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020` is expired; `Q-001..Q-017` lack CTSV rulings), semantic review used a single evaluator, `7` criteria remain sparse (`<= 3` Dev families or `0` samples), and untouched real-event Locked Test evidence is underpowered (`N = 19`, `p = 0.0625`).

### 3. Did the improved Rubric improve `2-branch-kNN`?
**On Dev CV and Cohort 2 Historical Holdout: Yes (strongly, when combined with `zero_fill`). On untouched `N=19` Locked Test: No.**
- Eliminating `reweight_available_branch` in favor of `zero_fill` plus `v3.1` boosted `B1_HierZF_V3` over `B0_Hier_V2` by **`+9.12 pp`** (`53.49% -> 62.60%`, C2 Dev), **`+12.69 pp`** (`52.99% -> 65.67%`, `p = 0.0095`, C2 Holdout), and **`+9.41 pp`** (`58.82% -> 68.24%`, C1 Dev `E13`), while reducing `3.9/3.10` false positives from `63–76` down to **`0`**.
- Conversely, on the untouched `N=19` C1 Locked Test, `E13_B1_HierZF_V3` scored **`52.63%`** (`10/19`), trailing `E13_B0_Hier_V2` (`57.89%`, `11/19`), though achieving higher Top-3 (`84.21%`) and `100.0%` selective precision (`4/4` auto-predicted). Uncalibrated flat `min_max` fusion (`B4_FlatZF_V3_a65`) dropped sharply to `42.11%` (`8/19`) on Locked Test `E13`.

### 4. Does `2-branch-kNN` outperform `flat-kNN` (`A0`)?
**No on overall Top-1 accuracy outside C1 Dev `E13`.**
- C2 Dev (`N=746`): `A0` achieves `64.61%` vs `B4_a65` `63.40%` (`-1.21 pp`, `p = 0.391`) and `B1_HierZF_V3` `62.60%`, though `B1/B4` improve Macro-F1 (`0.42–0.43` vs `0.354`).
- C1 Dev (`N=85`, `E13`): `E13_B1_FlatZF_V3` (`70.59%`) and `E13_B1_HierZF_V3` (`68.24%`) beat `E13_A0` (`63.53%`), **but only in Dev CV**.
- C1 Untouched Locked Test (`N=19`, `E13`): `A0` scores **`57.89%` (`11/19`)**, beating `B1_HierZF_V3` (`52.63%`) and `B4_FlatZF_V3_a65` (`42.11%`). *(Under symmetric `E33`, full post descriptions hurt `A0` down to `47.37%` because the Sample index stores title-only vectors.)*

### 5. Does the Rubric branch provide complementary value?
**Yes — selectively when gated (`HierZF`), whereas ungated flat fusion (`min_max`) can break strong Sample predictions.**
- On C2 Dev (`N=746`), `B1_HierZF_V3` rescued **`41`** Sample errors while breaking `28` (**net `+13`**, reversing `B0_V2` net harm).
- On C1 Locked Test, `B1_HierZF_V3` rescued `1` Sample error (`CRAWL_CSV_141_DB_145`) and reached `84.21%` Top-3 & `100%` precision when `Sample+Rubric` agreed, while `B3_V3` uniquely recovered `4.3` on `CRAWL_CSV_189_DB_190`. However, uncalibrated flat `min_max` scaling amplified weak Rubric logits to override correct Sample predictions (`0` rescued vs `3–4` broken).

### 6. Which criteria remain unreliable?
- **Statutorily blocked (`null`):** `3.6, 3.11, 6.4`.
- **Zero empirical positives (`0` Sample / Dev rows):** `3.9, 3.10`.
- **Severely sparse (`<= 3` Dev families):** `1.5, 2.2, 3.13, 4.2, 4.6`.
- **High boundary/convention instability:** `3.1`, `3.2`, `3.3` (mobilization vs regular participation), and the `1.9 ↔ 3.5` talkshow/workshop frontier.

### 7. Is the test genuinely leakage-free?
**Yes for Cohort 1 Untouched Locked Test (`N=19`) and nested CV folds; No for Cohort 2 Historical Holdout (`N=134`).**
- `locked_test_manifest.csv` (`19` families) was quarantined prior to Rubric drafting, with programmatic verification confirming **zero overlap** across `event_family_id`, `record_id`, canonical URLs, Sample STTs, normalized titles, and stems against both `anchor_bank_train_only.csv` and Cohort 1/2 Dev indices.
- `C2 Historical Holdout` (`N=134`) is explicitly flagged `HISTORICALLY_OBSERVED_NOT_INDEPENDENT` and excluded from unbiased generalization claims.

### 8. What is the final Rubric acceptance decision?
**`D. Insufficient evidence — Cannot conclude yet`** ([`rubric_acceptance_decision.md`](rubric_acceptance_decision.md)). Score summary (`0–4`): Policy fidelity `2` *(Hard Gate Incomplete)*, Semantic clarity `3`, Coverage `2`, Anchor reliability `3` *(Hard Gate Passed)*, Empirical validity `2`.

### 9. Recommended Next Development Iteration
1. **Regulatory & CTSV Alignment:** Secure current active HCMUS DRL regulation (replacing expired `QĐ 1028/2020`) and obtain CTSV rulings on `Q-001..Q-017` (`3.5` scope, `3.6/3.11/6.4`, `1.9↔3.5`, `4.3↔4.5`, `3.3`).
2. **Real-Event Corpus & Coverage Expansion:** Collect and double-verify (`>= 2` annotators) `>= 100` additional full-post crawled events targeting underrepresented criteria (`1.5, 2.2, 2.3, 3.1, 3.2, 3.3, 3.8, 3.9, 3.10, 3.12, 3.13, 4.2, 4.6`) for a statistically powered untouched Locked Test.
3. **Architecture & Representation Fix:** Build a multi-view (`V1` + `V3_san`) Sample index so full posts do not suffer `-11.76 pp` embedding shift against title-only Sample vectors, keep `zero_fill` in production config, and replace raw `min_max` flat fusion with softmax/temperature-scaled fusion guarded by branch confidence.
