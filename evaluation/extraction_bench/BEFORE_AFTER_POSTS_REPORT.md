# Before vs. After Benchmark on Real Posts (`dev_001_100.json`)

- **Generated at:** `2026-12-01T12:37:53+07:00`
- **Labeled Dataset:** `evaluation/datasets/dev_001_100.json` (**100** Facebook posts from `posts/sample_001..100` labeled via `posts/non_event.txt`: **59 events**, **41 non-events**)
- **Baseline (Before):** commit `4267a86` (`src/utility/extraction/` prior to bugfixes)
- **Current (After):** working tree `src/extraction/` (`HEAD`)
- **Settings:** Offline (`prefilter_only` and full `heuristic` pipeline with `enable_network_geocoding=False`, 0 LLM/API calls)

---

## 1. Classification & Pre-filter Performance (Before vs. After)

### A. Full `ExtractionPipeline` (`--mode heuristic`)

| Metric | Before (`4267a86`) | After (`HEAD`) | Delta |
| :--- | ---: | ---: | ---: |
| **Binary Precision (`is_event`)** | 93.5% | 100.0% | +6.5 pp |
| **Binary Recall (`is_event`)** | 98.3% | 100.0% | +1.7 pp |
| **Binary F1 (`is_event`)** | 95.9% | 100.0% | +4.1 pp |
| **False-Positive Rate (FPR)** | 9.8% | 0.0% | -9.8 pp |
| **4-Class Accuracy** | 95.0% (95/100) | 100.0% (100/100) | +5.0 pp |
| **Confusion (`TP / FP / FN / TN`)** | `58 / 4 / 1 / 37` | `59 / 0 / 0 / 41` | - |
| **Runtime** | `579.7 ms` | `704.6 ms` | - |

### B. Stage-1 Pre-filter Only (`--mode prefilter_only`)

| Metric | Before (`4267a86`) | After (`HEAD`) | Delta |
| :--- | ---: | ---: | ---: |
| **Binary Precision** | 93.5% | 100.0% | +6.5 pp |
| **Binary Recall** | 98.3% | 100.0% | +1.7 pp |
| **Binary F1** | 95.9% | 100.0% | +4.1 pp |
| **False-Positive Rate (FPR)** | 9.8% | 0.0% | -9.8 pp |
| **Confusion (`TP / FP / FN / TN`)** | `58 / 4 / 1 / 37` | `59 / 0 / 0 / 41` | - |
| **Runtime** | `93.7 ms` | `94.9 ms` | - |

---

## 2. Extraction Anomalies & Field Quality (Before vs. After in `heuristic` Mode)

| Anomaly Flag | Before (`4267a86`) | After (`HEAD`) | Delta |
| :--- | ---: | ---: | ---: |
| `cs1_misgeocoded_to_cs2` | 12 | 0 | -12 |
| `false_AI_topic` | 1 | 0 | -1 |
| `reg_end_after_event_start` | 4 | 0 | -4 |

### Field Completeness on Predicted Events (%)

| Field | Before (`4267a86`) | After (`HEAD`) | Delta |
| :--- | ---: | ---: | ---: |
| `title` | 100.0% | 100.0% | +0.0 pp |
| `description` | 100.0% | 100.0% | +0.0 pp |
| `event_start_datetime` | 100.0% | 100.0% | +0.0 pp |
| `reg_start_datetime` | 0.0% | 35.6% | +35.6 pp |
| `reg_end_datetime` | 38.7% | 93.2% | +54.5 pp |
| `location` | 79.0% | 84.7% | +5.7 pp |
| `coordinate` | 61.3% | 64.4% | +3.1 pp |
| `registration_url` | 85.5% | 88.1% | +2.6 pp |
| `fee` | 14.5% | 15.3% | +0.8 pp |
| `award` | 16.1% | 18.6% | +2.5 pp |
| `topic` | 98.4% | 84.7% | -13.7 pp |
| `format` | 98.4% | 100.0% | +1.6 pp |

---

## 3. Exact Per-Post Changes (`4267a86` → `HEAD`)

- **Event/Non-event prediction flips:** 5
- **Coordinate changes (on matched events):** 12
- **Anomaly flag changes (on matched events):** 15
- **Topic tag changes (on matched events):** 42

### Classification Changes

| Sample | GT Event? | Before | After | Pre-filter Reason (After) | Headline |
| :--- | :---: | :--- | :--- | :--- | :--- |
| `sample_030` | `False` | `created` (heuristic_fallback (qualified:moderate_keywords_with_schedule_or_link (count=2))) | `ignored` | `disqualified:admin_survey_or_fundraising_booth (dong gop y kien - hien ke)` | 📢📢📢 ĐÓNG GÓP Ý KIẾN - HIẾN KẾ XÂY DỰNG NHÀ TRƯỜNG NĂM HỌC 2026 - 2027 📢📢📢 |
| `sample_033` | `False` | `created` (heuristic_fallback (qualified:keyword_density (count=3))) | `ignored` | `disqualified:admin_survey_or_fundraising_booth (khao sat nguyen vong ket nap dang)` | 📢 KHẢO SÁT NGUYỆN VỌNG KẾT NẠP ĐẢNG VIÊN NĂM HỌC 2026 – 2027 🇻🇳 |
| `sample_074` | `True` | `ignored` (disqualified:corporate_job_posting) | `created` | `heuristic_fallback (qualified:strong_event_signal (link dang ky))` | 🕊 [HƯỞNG ỨNG TUẦN LỄ “SINH VIÊN THÀNH PHỐ VƯƠN MÌNH THỜI ĐẠI SỐ”] 🕊 |
| `sample_084` | `False` | `created` (heuristic_fallback (qualified:strong_event_signal (hoat dong tinh nguyen))) | `ignored` | `disqualified:admin_survey_or_fundraising_booth (gian hang gay quy)` | GKYT6 \| GIAN HÀNG GÂY QUỸ CHO HOẠT ĐỘNG TÌNH NGUYỆN - “GẮN KẾT YÊU THƯƠNG” - LẦN 6 |
| `sample_096` | `False` | `created` (heuristic_fallback (qualified:keyword_density (count=4))) | `ignored` | `disqualified:companion_faq_post (giai dap tron ven trong tung buc anh)` | 🌌 CẨM NANG TINH TÚ \| TUYỂN NHÂN SỰ ĐOÀN - HỘI KHOA SINH HỌC - CÔNG NGHỆ SINH HỌC NĂM 2026 |

### Coordinate Changes (`geocoder.py` fixes on CS1 `227 Nguyễn Văn Cừ`, online events, etc.)

| Sample | Location | Before Coord | After Coord |
| :--- | :--- | :--- | :--- |
| `sample_007` | Trường Đại học Khoa học tự nhiên, ĐHQG-HCM - Cơ sở 227 Nguyễn Văn Cừ, Phường Chợ Quán, TP.HCM (Phòng cụ thể sẽ thông báo sau) | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_008` | Phòng I.23 - Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_031` | Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM (Địa điểm cụ thể sẽ gửi qua email người đăng ký) | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_034` | Hội trường I - Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_057` | Phòng I.71, Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_061` | Hội trường I, cơ sở 227 Nguyễn Văn Cừ, Phường Chợ Quán, Thành phố Hồ Chí Minh | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_073` | Phòng I.71 - Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_083` | Giảng đường 1 - Trường Đại học Khoa học tự nhiên, ĐHQG-HCM (Cơ sở 227 Nguyễn Văn Cừ, Phường Chợ Quán, TPHCM) | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_088` | GĐ.1, I.34 và I.35 - Cơ sở 227 Nguyễn Văn Cừ, Phường Chợ Quán, TP.HCM | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_089` | Phòng I.71, cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM (Phòng cụ thể sẽ thông báo qua email đăng kí) | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_090` | Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM (Phòng cụ thể sẽ thông báo sau qua email người đăng ký) | `10.875809,106.799178` | `10.762622,106.682172` |
| `sample_091` | Phòng I.71, Cơ sở 227 Nguyễn Văn Cừ, phường Chợ Quán, Tp.HCM | `10.875809,106.799178` | `10.762622,106.682172` |

### Anomaly Flag Changes

| Sample | Before Anomalies | After Anomalies | Title |
| :--- | :--- | :--- | :--- |
| `sample_007` | `cs1_misgeocoded_to_cs2` | `-` | Đăng ký tham gia Trường hè "FIT@HCMUS Summer School on Intelligent Agents and Agentic AI" năm 2026 |
| `sample_008` | `cs1_misgeocoded_to_cs2` | `-` | Đăng ký tham gia Seminar on Legal AI Beyond the Demo: Building systems that work in practice |
| `sample_009` | `reg_end_after_event_start` | `-` | BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ 💥 |
| `sample_016` | `reg_end_after_event_start` | `-` | Cơ hội như lá mùa thu, |
| `sample_031` | `cs1_misgeocoded_to_cs2` | `-` | Đăng ký tham gia Seminar Facility Location Games, from Origin to Recent Development |
| `sample_034` | `cs1_misgeocoded_to_cs2, reg_end_after_event_start` | `-` | Đăng ký tham gia Buổi giới thiệu về các chương trình học bổng trường Đại học Quốc gia Seoul (Hàn Quốc) dành cho Sinh viên Việt Nam |
| `sample_048` | `reg_end_after_event_start` | `-` | BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ 💥 |
| `sample_057` | `cs1_misgeocoded_to_cs2` | `-` | Đăng ký tham gia Seminar The Composer’s Dilemma: Between Familiarity and Novelty |
| `sample_061` | `cs1_misgeocoded_to_cs2` | `-` | TALKSHOW “INNOVATE YOUR FUTURE” |
| `sample_073` | `cs1_misgeocoded_to_cs2` | `-` | Đăng kí tham gia Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 |
| `sample_083` | `cs1_misgeocoded_to_cs2` | `-` | WORKSHOP QUẢN LÝ CUỘC SỐNG HIỆU QUẢ |
| `sample_088` | `cs1_misgeocoded_to_cs2` | `-` | Thân mời các bạn cùng dành thời gian tham dự Hội nghị Khoa học lần thứ XV của Trường Đại học Khoa học tự nhiên, ĐHQG-HCM năm 2026. Sự kiện hai năm một lần này là một cuộc gặp gỡ quan trọng của các nhà khoa học, giảng viên và sinh viên để trình bày, thảo luận và trao đổi những kết quả nghiên cứu mới |
| `sample_089` | `cs1_misgeocoded_to_cs2` | `-` | FIT.HCMUS thân mời các bạn tham gia Seminar “Human-AI Hybrid System in Algorithmic Trading: Introduction and Bachelor Thesis Topics” do TS. Lê Trung Hoàng (host), Anh Nguyễn An Dân và Anh Tạ Quang Khôi (đơn vị Algotrade) trình bày với thông tin như sau |
| `sample_090` | `cs1_misgeocoded_to_cs2` | `-` | FIT.HCMUS thân mời các bạn tham gia  Buổi giới thiệu về các chương trình PhD và hoạt động nghiên cứu của Nanyang Technological University (NTU), Singapore do Đoàn Giáo sư của NTU trình bày với thông tin như sau |
| `sample_091` | `cs1_misgeocoded_to_cs2` | `-` | FIT.HCMUS thân mời các bạn tham gia Mini-course “Introduction to Multiagent Learning” do GS. Trần Thanh Long từ Trường Đại học Warwick (Vương quốc Anh) trình bày, với thông tin như sau |

---

## 4. Remaining Misclassifications & Anomalies in Current `HEAD` (`0` FP/FN, `0` anomalous rows)

---

## 5. Unlabeled Corpus Shift (`posts/sample_101.txt .. sample_250.txt`, 150 posts)

> Note: `posts/non_event.txt` stops at sample `99`, so `sample_101..250` have **no ground-truth labels**. This section shows pre-filter acceptance/rejection volume shift only.

| Metric | Before (`4267a86`) | After (`HEAD`) | Delta |
| :--- | ---: | ---: | ---: |
| Passed Pre-filter (`is_candidate=True`) | 94 / 150 | 95 / 150 | +1 |
| Rejected (`is_candidate=False`) | 56 / 150 | 55 / 150 | -1 |

### Posts newly rejected by `HEAD` on `101..250` (1)

| Sample | Reason | Headline |
| :--- | :--- | :--- |
| `sample_123` | `disqualified:recap_or_congrats (dat giai ba)` | 🕊️ Tuổi trẻ Bách khoa với Tuần lễ “Vươn cánh bồ câu trắng - Đồng hành cùng sinh viên” năm  |

### Posts newly accepted by `HEAD` on `101..250` (2)

| Sample | Old Reject Reason | Headline |
| :--- | :--- | :--- |
| `sample_102` | `disqualified:scholarship_dossier_without_live_session` | 🌿 NGÀY HỘI TRUYỀN THỐNG KHOA MÔI TRƯỜNG 2026 💚 |
| `sample_134` | `disqualified:scholarship_dossier_without_live_session` | 📢 [THI THỬ TOEIC] THI THỬ, TRẢI NGHIỆM THẬT |
