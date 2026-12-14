# Rubric Improvement Report (`rubric_v2` → `khtn-drl-rubric-v3.1-improved-leakage-safe`)

- **Experiment ID:** `rubric_improvement_20261213`
- **Baseline Rubric:** `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`khtn-drl-rubric-v2-source-first`, 22 `official_definition` prototypes, 0 anchors)
- **Improved Rubric:** [`rubric_improved.yaml`](rubric_improved.yaml) / [`rubric_improved.json`](rubric_improved.json) (`khtn-drl-rubric-v3.1-improved-leakage-safe`, 125 balanced provenance-tracked anchors)

---

## 1. Initial Weaknesses in Baseline `rubric_v2`
Based on direct code/data inspection and Dev baselines (`B3_rubric_only_V2`, `B0_2branch_hier_V2`):

1. **Zero Real-Event Lexicon Coverage (`0` anchors):** `rubric_v2` relies exclusively on short administrative wording from `res/drl2025.pdf`. As a result, `B3_rubric_only_V2` scored only **`11.76%` Top-1** on Cohort 1 Dev CV (`N=85`), **`0.00%` (`0/19`)** on Cohort 1 Locked Test, and **`16.35%`** on Cohort 2 Dev CV (`N=746`). Everyday terms (`workshop`, `talkshow`, `seminar`, `hackathon`, `VSTEP`, `TOEIC`, `gây quỹ`, `bữa cơm yêu thương`, `minigame`) had weak embedding alignment with legal prose.
2. **Generic Boilerplate Substring Trap (`3.9` and `3.10` Hub Magnets):** Because `3.9` and `3.10` definitions mention university-level institutional bodies (`Trường ĐH KHTN`, `ĐHQG-HCM`) while having 0 historical Sample positives, Stage-2 `reweight_available_branch` routed ambiguous queries toward `3.9/3.10`, causing **`63` false positives** on Cohort 2 Dev (`N=746`) and **`6` FPs** on Cohort 1 Dev (`N=85`).
3. **Lack of Group-Level Operational Phrasing (`C1–C4`):** Stage-1 missed `39/764` gold groups in historical benchmarks when post titles lacked explicit regulatory nouns.
4. **Implicit Confusion Boundaries & Over-broad `3.3` / `format` Noise (uncovered in Dev Error Analysis `v3.0 -> v3.1`):**
   - `1.9` vs `3.5`: Career/skill workshops (`talkshow`, `kỹ năng số`, `AI`) overlap heavily.
   - `4.3` vs `4.5`: Direct volunteer service vs fundraising workshops/book drives overlap.
   - `3.3` Student Mobilization vs general contests/shows (`Sing with FETEL`, scholarships erroneously matched `3.3` via underlying role conventions in Dev).
   - Unfiltered raw `format` strings injected noisy nouns (e.g., `cắm trại` hurting `3.1` precision).

---

## 2. Authoritative Sources & Traceable Provenance Hierarchy
Every Rubric change adheres strictly to:
1. **Level 1 (Normative Policy Reference — Expired MVP Basis):** `res/drl2025.pdf` / `res/drl2025.md` (`QĐ 1028/QĐ-KHTN-CTSV`, `04/09/2020`). Used solely to preserve statutory intent (`POLICY_PDF`, 32 core/boundary/exclusion prototypes). **No rule, point value, or eligibility condition was invented.**
2. **Level 2 (Unresolved Policy Registry):** `outputs/rubric_rebuild_v2/rubric_open_questions_v2.md` (`Q-001` through `Q-017`).
3. **Level 3 (Official Sample GT — Train-Only):** Verified `activities_sample.csv` rows strictly inside the Cohort 2 Dev fold (`OFFICIAL_SAMPLE_VERIFIED`, 50 anchors).
4. **Level 4 (Verified Crawled Full Posts — Train-Only):** Cohort 1 `train_manifest.csv` records that passed canonical URL + identity verification (`STRONG_IDENTITY = 39`, `POTENTIALLY_STRONG_REVIEWED = 4`). Rejected/unverified/conflicting matches (`103` union rows in `suspicious_matches.csv` + `unverified_records.csv`) were **excluded**, and all Cohort 1 Locked Test families were **hard-blocked**.

---

## 3. Summary of Changes (`CHG-01` through `CHG-08`)
Detailed item edits are logged in [`rubric_change_log.md`](rubric_change_log.md):

| Change ID | Target Criteria / Groups | Change Type | Key Modification & Expected Impact | CTSV Confirmation? |
|---|---|---|---|---|
| **CHG-01** | `groups.C1..C4` | `OPERATIONAL_CLARIFICATION` | Added activity-grounded `group_semantic_summary` capturing real post terminology (`seminar, workshop, hackathon, tình nguyện, quyên góp`). | No |
| **CHG-02** | `3.9`, `3.10` | `EXCLUSION_RULE_CANDIDATE` + Anchor Clean | Stripped institutional footer boilerplate (`Trường ĐH KHTN`, `ĐHQG-HCM`) from primary semantic prototypes; added explicit exclusions preventing general announcements from defaulting to `3.9/3.10`. | Recommended (`Q-012`) |
| **CHG-03** | `1.9`, `3.5` | `BOUNDARY` + `INCLUSION` + `EXCLUSION` | Distinguished academic/scientific/career workshops (`1.9`: research methods, thesis/seminar, STEM tools, company visits) from extracurricular soft-skill/club-life/e-sports/minigames (`3.5`). | **Yes (`Q-001, Q-007`)** |
| **CHG-04** | `4.3`, `4.5` | `BOUNDARY` + `EXCLUSION` | Separated hands-on community volunteer service (`4.3`: thăm hỏi, nấu ăn, lao động tình nguyện) from donation/fundraising/charity sales (`4.5`: quyên góp, gây quỹ, bán hàng gây quỹ). | **Yes (`Q-011`)** |
| **CHG-05** | `1.6`, `3.1`, `4.6` | `INCLUSION` + `BOUNDARY` | Added Hackathon/CTF/mock TOEIC-VSTEP operational archetypes to `1.6`; separated civic/historical/cultural/arts quizzes & competitions (`3.1`) from social-policy/BHYT/BHXH law quizzes (`4.6`). | **Yes (`Q-005`)** |
| **CHG-06** | `1.5, 2.2, 2.3, 3.2, 3.3, 3.8, 3.12, 3.13, 4.2, 4.6` | `OPERATIONAL_CLARIFICATION` + Train Anchors | Added policy-grounded descriptions, insufficient-evidence guidance, and train-only empirical exemplars capped at `<= 8` per criterion (`Thanh niên khỏe`, `Chủ nhật đỏ`, `AUN Summer Camp`, `My Jobs`). | Partial (`Q-008, Q-009, Q-012, Q-014`) |
| **CHG-07** | `3.6`, `3.11`, `6.4` | `POLICY_CONFIRMATION_REQUIRED` | Preserved `event_matchable: null` unchanged; explicitly documented unresolved statutory status (`Q-002, Q-003, Q-004`). | **Yes (Hard Gate)** |
| **CHG-08** *(v3.0 → v3.1)* | `3.3` + Anchor Normalization | `DATA_QUALITY` + `ANCHOR_UPDATE` | Triggered after Dev OOF error analysis on `v3.0`: required explicit mobilization/cheering/ceremony cues (`cổ động`, `lễ phát động`, `khai mạc`, `lễ phục`) for `3.3` empirical anchors and removed raw `format` tag substrings from anchor strings. | Reinforces `Q-009` |

---

## 4. Two-Sided Boundary Examples (Verified Dev Records Only)

1. **`1.9` (Academic/Career Seminar) vs `3.5` (Extracurricular Club/Skill/Cultural):**
   - *Belongs to `1.9`:* `CRAWL_CSV_031_DB_031` (`UFAM_0062` — *Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026*) and `CRAWL_CSV_027_DB_027` (`UFAM_0051` — *[WESET x HCMUS] Sinh viên ứng dụng tiếng Anh trong học tập - từ công cụ ngôn ngữ đến lợi thế học thuật*). Reason: direct faculty/academic unit research or academic study-method training.
   - *Belongs to `3.5`:* `CRAWL_CSV_120_DB_123` (`UFAM_0390` — *Workshop “Decode the Silence - Giải mã thế giới không lời”*) and `CRAWL_CSV_142_DB_146` (`UFAM_0476` — *ONLINE QUIZ “SOUTHEAST ASIAN CULTURE”*). Reason: general cultural/life-skill/student-week club activity rather than specialized academic curriculum/research training.
   - *Unresolved edge needing CTSV (`Q-001/Q-007`):* Generic soft-skill or digital-citizenship AI talkshows (`CRAWL_CSV_156_DB_158` in Locked Test stayed genuinely ambiguous between `1.9` and `3.5`).
2. **`4.3` (Direct Volunteer Labor/Action) vs `4.5` (Donation/Fundraising):**
   - *Belongs to `4.3`:* `CRAWL_CSV_177_DB_179` (`UFAM_0678` — *Hoạt động tình nguyện “Vượt nắng”*) and `CRAWL_CSV_185_DB_186` (`UFAM_0729` — *Bữa cơm yêu thương*). Reason: participants contribute direct time and on-site volunteer labor.
   - *Belongs to `4.5`:* `CRAWL_CSV_203_DB_201` (`UFAM_0817` — *Workshop Gây Quỹ - Clay Your Dreams*) and `CRAWL_CSV_204_DB_202` (`UFAM_0824` — *Chương trình quyên góp Tủ sách yêu thương*). Reason: core qualifying mechanism is fundraising proceeds or donating books/items, even when structured like a workshop.
3. **`1.6` (Academic/Professional/Foreign-Language Contest) vs `3.1` (Ideology/Civic/Cultural/Law Contest):**
   - *Belongs to `1.6`:* `CRAWL_CSV_004_DB_004` (`UFAM_0011` — *Asian Hackathon for Green Future 2026*) and `CRAWL_CSV_006_DB_006` (`UFAM_0018` — *Thi thử TOEIC “To TOEIC and Beyond”*).
   - *Belongs to `3.1`:* `CRAWL_CSV_097_DB_100` (`UFAM_0283` — *Cuộc thi trực tuyến Tìm hiểu về cuộc đời và sự nghiệp cách mạng của đồng chí Hồ Tùng Mậu*) and `CRAWL_CSV_103_DB_106` (`UFAM_0294` — *HCMUS: Unlock the Rules 2026*).

---

## 5. Anchor Coverage, Balance & Remaining Gaps
Across the `125` frozen prototypes in [`anchor_bank_train_only.csv`](anchor_bank_train_only.csv):
- **Well-covered (`6` criteria):** `1.6` (11 anchors, 8 families), `1.9` (12, 8), `3.1` (11, 8), `3.5` (12, 8), `4.3` (12, 8), `4.5` (10, 8).
- **Moderately covered (`5` criteria, mostly Sample title-only):** `2.3` (7), `3.2` (9), `3.3` (9), `3.8` (8), `3.12` (9).
- **Sparse (`5` criteria, `<= 3` Dev families):** `1.5` (3), `2.2` (2), `3.13` (2), `4.2` (4), `4.6` (2).
- **Zero empirical positive samples (`2` criteria):** `3.9` (1 core), `3.10` (1 core).
- **Unresolved statutory null (`3` criteria):** `3.6`, `3.11`, `6.4`.

**Empirical Effect of Rubric Improvement (Rubric-Only Branch `B3`, V2 → V3.1):**
- Cohort 1 Dev (`N=85`, `F3`): `11.76%` → **`36.47%`** (`+24.71 pp`, `p = 0.00032`)
- Cohort 1 Locked Test (`N=19`, `F3`): `0.00%` → **`26.32%`** (`+26.32 pp`, `5` rescued / `0` broken, `p = 0.0625`)
- Cohort 2 Dev (`N=746`): `16.35%` → **`28.42%`** (`+12.06 pp`, `p < 0.0005`)
- Cohort 2 Hist Holdout (`N=134`): `14.18%` → **`27.61%`** (`+13.43 pp`, `p = 0.0079`)
