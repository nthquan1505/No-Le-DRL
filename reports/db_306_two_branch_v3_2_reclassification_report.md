# Báo Cáo Phân Loại Lại `drl_database.db` Mới (`N = 306`) — Baseline Two-Branch + Rubric v3.2 + Reranker

> **File báo cáo duy nhất:** `reports/db_306_two_branch_v3_2_reclassification_report.md`  
> **Thời điểm chạy (UTC):** `2026-12-14T17:57:51.781020+00:00` | **Thời gian xử lý:** `62.94s`  
> **Database đầu vào:** `drl_database.db` (`2,244,608` B, `SHA-256: 469e3a7acb33eacf6315c58873e34bb9e1fbca1b9d6b1053828e863f172d0f24`, `306` hoạt động hợp lệ)  
> **Rubric v3.2:** `khtn-drl-rubric-v3.2-owner-refined` (`SHA-256: 2372bf676b1411aba6c2d6b40f71ac110feeea2a1afe92b4672aa39e86d2dac8`, `12` tiêu chí `event_matchable: true` thuộc `C1–C4`)  
> **Sample Branch:** `sample_embeddings.npy` lọc theo `12` tiêu chí `event_matchable: true` của Rubric v3.2 (`908 -> 879` vector hợp lệ; giữ nguyên cấu hình `configs/classification_config.yaml` và chạy hoàn toàn read-only trên WAL-safe SQLite snapshot).

## 1. Tóm tắt kết quả & So sánh Trước / Two-Branch / Reranker / Only-Rubric (`N = 306`)

| Phương án / Cấu hình | Sample Vector | Rubric Vector | `PREDICTED` | `NEEDS_REVIEW` | `NO_MATCH` | Branch Agree | Trùng DB cũ (`N=148`) | Giải quyết `NULL` (`N=158`) |
|---|---|---|---:|---:|---:|---:|---:|---:|
| **TRƯỚC phân loại lại (`events.category`)** | — | — | `148` có nhãn (`48.37%`) | `158` `NULL` (`51.63%`) | `0` | — | — | — |
| **Two-Branch `E22_PROD` Baseline (Reranker OFF)** | `V2` (`title+desc`) | `V2` (`title+desc`) | **135** (44.12%) | **171** (55.88%) | 0 | 169/306 (55.23%) | **124/148** (83.78%) | **37/158** (23.42%) |
| **Two-Branch `E22_PROD` + Reranker (scaled)** | `V2` (`title+desc`) | `V2` (`title+desc`) | **135** (44.12%) | **171** (55.88%) | 0 | 169/306 (55.23%) | **126/148** (85.14%) | **37/158** (23.42%) |
| Two-Branch `E13_REC` Baseline (Reranker OFF) | `V1` (`title`) | `V3` (`title+desc+fmt`) | **127** (41.50%) | **179** (58.50%) | 0 | 152/306 (49.67%) | **110/148** (74.32%) | **43/158** (27.22%) |
| Two-Branch `E13_REC` + Reranker (scaled) | `V1` (`title`) | `V3` (`title+desc+fmt`) | **127** (41.50%) | **179** (58.50%) | 0 | 152/306 (49.67%) | **111/148** (75.00%) | **43/158** (27.22%) |
| Two-Branch `E33_FULL` Baseline (Reranker OFF) | `V3` | `V3` | **138** (45.10%) | **168** (54.90%) | 0 | 170/306 (55.56%) | **124/148** (83.78%) | **42/158** (26.58%) |
| Two-Branch `E33_FULL` + Reranker (scaled) | `V3` | `V3` | **138** (45.10%) | **168** (54.90%) | 0 | 170/306 (55.56%) | **125/148** (84.46%) | **42/158** (26.58%) |
| *Ref: `E13` Sample chưa lọc v3.2 (908 dòng)* | `V1` | `V3` | **130** (42.48%) | **176** (57.52%) | 0 | 153/306 (50.00%) | **111/148** (75.00%) | **47/158** (29.75%) |
| *Đối chứng: Only-Rubric v3.2 Baseline (Reranker OFF)* | *Không dùng* | `Q3` (`V3`) | `60` (`19.61%`) | `245` (`80.07%`) | `1` (`0.33%`) | — | `104/148` (`70.27%`) | `25/158` (`15.82%`) |
| *Đối chứng: Only-Rubric v3.2 + Reranker (ON)* | *Không dùng* | `Q3` (`V3`) | `67` (`21.90%`) | `238` (`77.78%`) | `1` (`0.33%`) | — | `104/148` (`70.27%`) | `27/158` (`17.09%`) |

**4 phát hiện cốt lõi từ phép so sánh:**
1. **Độ phủ `PREDICTED` tăng hơn gấp đôi so với Only-Rubric:** Cấu hình mặc định `E22_PROD` đạt **`135/306` (`44.12%`) `PREDICTED`** (cao nhất ở `E33`: `138/306` = `45.10%`), và đạt đồng thuận Top-1 với nhãn DB cũ tới **`124/148` (`83.78%`)** (`126/148` = `85.14%` sau reranker), trong đó **`96` ca khớp nguyên ở trạng thái `PREDICTED`**.
2. **Giải quyết mới từ nhóm `158` ca đang `NULL`:** `E22_PROD` tự động phân loại được **`37/158` (`23.42%`)** hoạt động mới đang `NULL` (`E33`: `42/158`, `E13`: `43/158`).
3. **Lỗ hổng lớn của Two-Branch so với Only-Rubric v3.2:** Two-Branch ghi nhận **`0` `NO_MATCH`** — cụ thể sự kiện `id=352` (*TUẦN SINH HOẠT CÔNG DÂN ĐẦU KHÓA*, hoạt động bắt buộc non-event theo `Q-002`) vẫn bị kéo Top-1 sang **`3.3`** và đưa vào `NEEDS_REVIEW` thay vì `NO_MATCH`. Ngoài ra, **`70/306` (`22.88%`)** sự kiện ở `E22` bị kéo Top-1 về `3.3` (do min-max amplification ở nhánh Sample/Rubric), tất cả đều bị `criterion_3_3_missing_explicit_mobilization_cue` chặn lại.
4. **Vì sao phải lọc Sample branch cho v3.2 (`908 -> 879`):** Ở `E13_UNFILTERED_SAMPLE` (`908` dòng cũ), nhánh Sample vẫn kéo **`5` sự kiện** lên Top-1 thuộc mục đã loại khỏi v3.2 (`3.6`: 4, `3.12`: 1). Việc lọc Sample theo `12` tiêu chí v3.2 loại bỏ hoàn toàn tình trạng này (`0` hit ngoài phạm vi).

## 2. Đối chiếu phân bố Tiêu chí Trước & Sau Classification (`N = 306`)

| Tiêu chí | Nhãn DB cũ (`N=148`) | `E22` Base Top-1 (`306`) | `E22` Rerank Top-1 (`306`) | **`E22` `PREDICTED` (`135`)** | `E13` Base Top-1 (`306`) | `E13` Rerank Top-1 (`306`) | `E13` `PREDICTED` (`127`) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `1.6` | 8 | 23 | 23 | **14** | 24 | 24 | 11 |
| `1.9` | 98 | 105 | 105 | **84** | 98 | 98 | 75 |
| `2.3` | 1 | 4 | 4 | **3** | 3 | 3 | 1 |
| `3.1` | 1 | 7 | 6 | **1** | 5 | 4 | 0 |
| `3.2` | 0 | 2 | 2 | **0** | 4 | 4 | 2 |
| `3.3` | 0 | 70 | 70 | **0** | 48 | 48 | 0 |
| `3.5` | 20 | 60 | 61 | **21** | 82 | 84 | 26 |
| `3.8` | 0 | 3 | 3 | **1** | 3 | 3 | 2 |
| `4.2` | 0 | 1 | 1 | **1** | 1 | 1 | 1 |
| `4.3` | 16 | 18 | 21 | **8** | 21 | 25 | 5 |
| `4.5` | 4 | 13 | 10 | **2** | 17 | 12 | 4 |
| `4.6` | 0 | 0 | 0 | **0** | 0 | 0 | 0 |
| `NULL` | 158 | `0` | `0` | `171` (`NEEDS_REVIEW`) | `0` | `0` | `179` (`NEEDS_REVIEW`) |

### 2.1 Chi tiết đối chiếu trên `148` sự kiện đã có nhãn DB cũ (`E22_PROD_V32`)

- **Baseline (`Reranker OFF`):** Trùng khớp Top-1 = **`124/148` (`83.78%`)** — gồm `96` ca `PREDICTED` khớp, `2` ca `PREDICTED` đổi nhãn, `28` ca `NEEDS_REVIEW` có Top-1 khớp, `22` ca `NEEDS_REVIEW` có Top-1 khác.
- **Sau `BoundaryPairReranker` (`scaled`):** Trùng khớp Top-1 tăng lên **`126/148` (`85.14%`)** (`+2` ca sửa đúng nhãn cũ trong `NEEDS_REVIEW`: `id=272` `3.1 -> 3.5` và `id=410` `4.5 -> 4.3`).
- **2 sự kiện đã có nhãn `1.9` được Two-Branch `E22` tự động `PREDICTED` sang `1.6`:**
  - `event_id = 168`: *THI THỬ VSTEP – CƠ HỘI VÀNG CHINH PHỤC CHỨNG CHỈ NGOẠI NGỮ!* (`1.9 -> 1.6`, đồng nhất với kết luận của Only-Rubric v3.2; đang chờ xác nhận `Q-005`).
  - `event_id = 171`: *CHINH PHỤC ĐỊA CẦU 2025 – ĐỢT 1 - ĐỊA CẦU CHUYỂN ĐỘNG* (`1.9 -> 1.6`, cuộc thi học thuật khoa Địa chất).

## 3. Thống kê lý do `NEEDS_REVIEW` trong Two-Branch (`ConfidenceAndDecisionHandler`)

| Lý do / Guard trong `ConfidenceAndDecisionHandler` | `E22_PROD` (`171 NEEDS_REVIEW`) | `E13_REC` (`179 NEEDS_REVIEW`) | `E33_FULL` (`168 NEEDS_REVIEW`) | Giải thích cơ chế |
|---|---:|---:|---:|---|
| `branch_disagreement` | 137 | 154 | 136 | Sample Top-1 != Rubric Top-1 trước fusion (**nút thắt lớn nhất khiến Reranker không thể tự bật `PREDICTED`**) |
| `criterion_3_3_missing_explicit_mobilization_cue` | 70 | 48 | 64 | Top-1 là `3.3` nhưng thiếu từ khóa huy động lực lượng (`E22`: 70 ca, `E13`: 48 ca) |
| `narrow_stage2_criterion_margin` | 44 | 46 | 45 | Stage-2 fused margin `< 0.08` |
| `narrow_stage1_group_margin` | 17 | 15 | 20 | Stage-1 group margin `< 0.05` |
| `unresolved_rubric_boundary_3_1_vs_3_5` | 11 | 14 | 13 | Cặp `{3.1, 3.5}` có margin `< 0.18` hoặc 2 nhánh chia `3.1` vs `3.5` |
| `criterion_1_9_catch_all_guard` | 6 | 8 | 8 | Top-1 là `1.9` nhưng margin `< 0.12` (chống catch-all) |

### Tại sao `BoundaryPairReranker` đảo được Top-1 trên Two-Branch nhưng `PREDICTED` không tăng (`status_changes = 0`)?
- **Phát hiện thang đo (Scale Mismatch):** Thang gốc của `BoundaryPairReranker` (`max_shift = 0.025`, `activation_gap = 0.035`) thiết kế cho cosine `[0.75, 0.90]` của Only-Rubric nên gần như không kích hoạt trên điểm min-max `[0, 1]` của Two-Branch (`1/306` ở `E22`, `0` flips). Khi chuẩn hóa thang về **`activation_gap = 0.16, max_shift = 0.12, cue_step = 0.04`**, Reranker kích hoạt **`17` ca ở `E22` (`4` flips)**, **`18` ca ở `E13` (`7` flips)**, và **`23` ca ở `E33` (`5` flips)**.
- **Khóa cứng của Guard E (`branch_disagreement`):** Trên toàn bộ các ca được Reranker đảo Top-1 (`4` ở `E22`, `7` ở `E13`), Sample Branch và Rubric Branch vốn bất đồng Top-1 ngay từ đầu (`sample_top1 != rubric_top1`). Do `ConfidenceAndDecisionHandler` đọc `branch_agreement` trước fusion thay vì dựa trên Top-1 sau rerank, Guard E giữ tất cả các ca này ở `NEEDS_REVIEW` — tức Reranker **cải thiện chất lượng xếp hạng Top-1 cho người kiểm duyệt** (`+2` đồng thuận DB cũ trên `E22`) nhưng **không làm tăng giả tỷ lệ auto-accept `PREDICTED`**.

## 4. Báo cáo chi tiết toàn bộ các lần sử dụng `BoundaryPairReranker` trên Two-Branch

### 4.1 Trên cấu hình mặc định `E22_PROD_V32` (`17/306` sự kiện, `4` đảo Top-1)
- **Phân bố cặp:** `{'4.3<->4.5': 9, '3.1<->3.5': 2, '1.9<->3.5': 6, '1.6<->3.5': 1}` | **Hướng đẩy:** `{'4.3<->4.5:4.3': 9, '3.1<->3.5:3.5': 2, '1.9<->3.5:3.5': 6, '1.6<->3.5:3.5': 1}`.

| `#` | `event_id` | Tiêu đề | DB cũ | Nhánh (`Sample / Rubric`) | Baseline (`Status / Top1 / Margin`) | Reranker (`Status / Top1 / Margin`) | Đảo Top-1? | Cặp & Hướng | Từ khóa khớp |
|---:|---:|---|---|---|---|---|---|---|---|
| 1 | `3` | BƯỚC CHÂN YÊU THƯƠNG | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.071) | `NEEDS_REVIEW`/`4.3` (0.009) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.080`) | [chiến dịch tình nguyện] |
| 2 | `90` | Cuộc thi trắc nghiệm trực tuyến kiến thức Phòng cháy, chữa c | `NULL` | `3.5` / `3.3` | `NEEDS_REVIEW`/`3.5` (0.027) | `NEEDS_REVIEW`/`3.5` (0.063) | Tăng/nới margin | `3.1<->3.5->3.5` (`+0.072`) | [cuộc thi, chi đoàn] |
| 3 | `123` | HTTT] [NGÀY TÌNH NGUYỆN ĐỎ 2026: GIỌT XUÂN HỒNG - MỞ ĐƠN ĐĂN | `NULL` | `4.5` / `4.2` | `NEEDS_REVIEW`/`4.3` (0.047) | `NEEDS_REVIEW`/`4.3` (0.143) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển tình nguyện viên, tình nguyện viên] |
| 4 | `133` | XTN 2027] ĐỘI HÌNH CLB SINH VIÊN 5 TỐT / GIEO NẮNG XUÂN / CH | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.124) | `NEEDS_REVIEW`/`4.5` (0.004) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển chiến sĩ, chiến sĩ tình nguyện] |
| 5 | `174` | CUỘC THI KỸ NĂNG SỐ: CHINH PHỤC TRÍ TUỆ NHÂN TẠO | `NULL` | `1.9` / `1.6` | `NEEDS_REVIEW`/`1.6` (0.077) | `NEEDS_REVIEW`/`1.6` (0.046) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.060`); `1.6<->3.5->3.5` (`+0.080`) | [chi hội]; [chi hội, chi hội] |
| 6 | `272` | CUỘC THI TRỰC TUYẾN NGỌN LỬA THANH NIÊN | `3.5` | `3.1` / `3.2` | `NEEDS_REVIEW`/`3.1` (0.059) | `NEEDS_REVIEW`/`3.5` (0.013) | **ĐẢO TOP-1** | `3.1<->3.5->3.5` (`+0.072`) | [cuộc thi, chi hội] |
| 7 | `286` | CHÍNH THỨC MỞ ĐƠN ĐĂNG KÝ / XUÂN TÌNH NGUYỆN 2027 - ĐỘI HÌNH | `4.3` | `4.3` / `3.3` | `NEEDS_REVIEW`/`3.3` (0.070) | `NEEDS_REVIEW`/`3.3` (0.010) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển chiến sĩ, xuân tình nguyện] |
| 8 | `316` | [HTTT] - 🎤🎤 WORKSHOP: “SPEAK UP: Nói Đúng - Nói Trúng” | `NULL` | `1.9` / `3.8` | `NEEDS_REVIEW`/`1.9` (0.114) | `NEEDS_REVIEW`/`1.9` (0.054) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.060`) | [chi hội] |
| 9 | `344` | Workshop DEBUG YOUR EYES – NÂNG CẤP "HỆ THỊ GIÁC" | `1.9` | `3.5` / `1.9` | `NEEDS_REVIEW`/`3.5` (0.131) | `NEEDS_REVIEW`/`3.5` (0.191) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.060`) | [minigame] |
| 10 | `351` | BƯỚC CHÂN YÊU THƯƠNG ✨ - TUYỂN CỘNG TÁC VIÊN TÌNH NGUYỆN | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.3` (0.121) | `NEEDS_REVIEW`/`4.3` (0.201) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.080`) | [tình nguyện viên] |
| 11 | `391` | Đoàn Khoa & Liên Chi Hội Khoa Sinh học - Công nghệ Sinh học | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.3` (0.057) | `NEEDS_REVIEW`/`4.3` (0.177) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển tình nguyện viên, tình nguyện viên] |
| 12 | `410` | Đoàn - Hội Khoa Điện tử - Viễn thông - Tuyển quân Chiến sĩ X | `4.3` | `4.5` / `3.3` | `NEEDS_REVIEW`/`4.5` (0.067) | `NEEDS_REVIEW`/`4.3` (0.013) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.080`) | [xuân tình nguyện] |
| 13 | `418` | Tuổi trẻ Trường Đại học Khoa học tự nhiên - Tuyển chiến sĩ X | `NULL` | `4.5` / `3.3` | `NEEDS_REVIEW`/`4.5` (0.047) | `NEEDS_REVIEW`/`4.3` (0.040) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.120`) | [tuyển chiến sĩ, xuân tình nguyện] |
| 14 | `430` | XTN27 / TUYỂN QUÂN CHIẾN DỊCH XUÂN TÌNH NGUYỆN KHOA HÓA HỌC | `NULL` | `4.3` / `3.3` | `NEEDS_REVIEW`/`4.3` (0.119) | `NEEDS_REVIEW`/`4.3` (0.199) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.080`) | [xuân tình nguyện] |
| 15 | `437` | MICUS - Workshop “FOCUS - TẬP TRUNG HAY MÔNG LUNG” | `NULL` | `1.9` / `3.5` | `NEEDS_REVIEW`/`3.5` (0.144) | `NEEDS_REVIEW`/`3.5` (0.204) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.060`) | [tâm lý] |
| 16 | `445` | Workshop “Hành trang sinh viên Tự nhiên: Vững tâm trí – Đẹp | `NULL` | `3.5` / `3.5` | `PREDICTED`/`3.5` (0.095) | `PREDICTED`/`3.5` (0.155) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.060`) | [tâm lý] |
| 17 | `451` | Chi Hội 26KDL1 - Hoạt động Sinh viên Khỏe | `NULL` | `1.9` / `3.2` | `NEEDS_REVIEW`/`3.5` (0.011) | `NEEDS_REVIEW`/`3.5` (0.061) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.100`) | [thể thao, chi hội] |

### 4.2 Trên cấu hình khuyến nghị `E13_REC_V32` (`18/306` sự kiện, `7` đảo Top-1)
- **Phân bố cặp:** `{'4.3<->4.5': 11, '3.1<->3.5': 2, '1.6<->3.5': 4, '1.9<->3.5': 2}` | **Hướng đẩy:** `{'4.3<->4.5:4.3': 11, '3.1<->3.5:3.5': 2, '1.6<->3.5:3.5': 4, '1.9<->3.5:1.9': 1, '1.9<->3.5:3.5': 1}`.

| `#` | `event_id` | Tiêu đề | DB cũ | Nhánh (`Sample / Rubric`) | Baseline (`Status / Top1 / Margin`) | Reranker (`Status / Top1 / Margin`) | Đảo Top-1? | Cặp & Hướng | Từ khóa khớp |
|---:|---:|---|---|---|---|---|---|---|---|
| 1 | `18` | Chiến dịch “10 ngày Sống xanh cùng HCMUS” và Ngày hội Sống x | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.3` (0.087) | `NEEDS_REVIEW`/`4.3` (0.167) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.080`) | [ngày hội tình nguyện] |
| 2 | `74` | Cuộc thi tìm hiểu pháp luật trực tuyến “Hiểu luật - Sống xan | `NULL` | `3.5` / `3.1` | `NEEDS_REVIEW`/`3.1` (0.054) | `NEEDS_REVIEW`/`3.5` (0.018) | **ĐẢO TOP-1** | `3.1<->3.5->3.5` (`+0.072`) | [cuộc thi, chi hội] |
| 3 | `80` | Cuộc thi nghệ thuật Outr Space X: EPHEMERAL | `NULL` | `3.5` / `3.1` | `NEEDS_REVIEW`/`3.5` (0.044) | `NEEDS_REVIEW`/`3.5` (0.120) | Tăng/nới margin | `1.6<->3.5->3.5` (`+0.040`); `3.1<->3.5->3.5` (`+0.072`) | [giao lưu]; [cuộc thi, giao lưu] |
| 4 | `123` | HTTT] [NGÀY TÌNH NGUYỆN ĐỎ 2026: GIỌT XUÂN HỒNG - MỞ ĐƠN ĐĂN | `NULL` | `4.5` / `4.2` | `NEEDS_REVIEW`/`4.3` (0.000) | `NEEDS_REVIEW`/`4.3` (0.120) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển tình nguyện viên, tình nguyện viên] |
| 5 | `130` | DREAM CONCERT VIETNAM 2026 | `NULL` | `1.6` / `3.3` | `NEEDS_REVIEW`/`3.5` (0.044) | `NEEDS_REVIEW`/`3.5` (0.084) | Tăng/nới margin | `1.6<->3.5->3.5` (`+0.080`) | [đêm nhạc, âm nhạc] |
| 6 | `145` | GIẢI THI ĐẤU CẦU LÔNG MỞ RỘNG “BIO-GEO” NĂM 2026 CHÍNH THỨC | `NULL` | `1.6` / `3.2` | `NEEDS_REVIEW`/`3.3` (0.005) | `NEEDS_REVIEW`/`3.5` (0.055) | **ĐẢO TOP-1** | `1.6<->3.5->3.5` (`+0.120`) | [thể thao, cầu lông] |
| 7 | `204` | THÔNG BÁO WORKSHOP  “TỪ KỸ NĂNG SỐ ĐẾN CÔNG DÂN TOÀN CẦU” 🌐💻 | `1.9` | `3.5` / `1.9` | `NEEDS_REVIEW`/`3.5` (0.071) | `NEEDS_REVIEW`/`3.5` (0.011) | Tăng/nới margin | `1.9<->3.5->1.9` (`+0.060`) | [báo cáo viên] |
| 8 | `247` | WORKSHOP / THIẾT LẬP KẾ HOẠCH TƯƠNG LAI CÙNG Mac & iPad | `1.9` | `1.9` / `1.9` | `NEEDS_REVIEW`/`1.9` (0.078) | `NEEDS_REVIEW`/`1.9` (0.018) | Tăng/nới margin | `1.9<->3.5->3.5` (`+0.060`) | [minigame] |
| 9 | `311` | Cuộc thi Giới thiệu Sách / “Beyond The Pages” | `NULL` | `3.5` / `1.6` | `NEEDS_REVIEW`/`3.5` (0.140) | `NEEDS_REVIEW`/`3.5` (0.220) | Tăng/nới margin | `1.6<->3.5->3.5` (`+0.080`) | [chi hội, chi hội] |
| 10 | `351` | BƯỚC CHÂN YÊU THƯƠNG ✨ - TUYỂN CỘNG TÁC VIÊN TÌNH NGUYỆN | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.031) | `NEEDS_REVIEW`/`4.3` (0.049) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.080`) | [tình nguyện viên] |
| 11 | `369` | [“ĐÔNG ẤM - BỮA CƠM NHÂN ÁI”] - [THÔNG BÁO HOẠT ĐỘNG] 💗 | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.067) | `NEEDS_REVIEW`/`4.3` (0.013) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.080`) | [tình nguyện viên] |
| 12 | `388` | BEE Club - Tuyển quân Chiến dịch Xuân Tình Nguyện 2027 | `4.3` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.3` (0.006) | `NEEDS_REVIEW`/`4.3` (0.086) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.080`) | [xuân tình nguyện] |
| 13 | `391` | Đoàn Khoa & Liên Chi Hội Khoa Sinh học - Công nghệ Sinh học | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.3` (0.051) | `NEEDS_REVIEW`/`4.3` (0.171) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển tình nguyện viên, tình nguyện viên] |
| 14 | `409` | SAB in HCMUS - Tuyển cộng tác viên tình nguyện Bước Chân Yêu | `4.3` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.3` (0.124) | `NEEDS_REVIEW`/`4.3` (0.204) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.080`) | [tình nguyện viên] |
| 15 | `410` | Đoàn - Hội Khoa Điện tử - Viễn thông - Tuyển quân Chiến sĩ X | `4.3` | `4.5` / `3.3` | `NEEDS_REVIEW`/`4.5` (0.047) | `NEEDS_REVIEW`/`4.3` (0.033) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.080`) | [xuân tình nguyện] |
| 16 | `418` | Tuổi trẻ Trường Đại học Khoa học tự nhiên - Tuyển chiến sĩ X | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.132) | `NEEDS_REVIEW`/`4.5` (0.012) | Tăng/nới margin | `4.3<->4.5->4.3` (`+0.120`) | [tuyển chiến sĩ, xuân tình nguyện] |
| 17 | `430` | XTN27 / TUYỂN QUÂN CHIẾN DỊCH XUÂN TÌNH NGUYỆN KHOA HÓA HỌC | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.015) | `NEEDS_REVIEW`/`3.3` (0.025) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.080`) | [xuân tình nguyện] |
| 18 | `458` | Đoàn khoa - Liên chi Hội Khoa Môi trường - Chiến dịch Xuân t | `NULL` | `4.5` / `4.3` | `NEEDS_REVIEW`/`4.5` (0.053) | `NEEDS_REVIEW`/`4.3` (0.067) | **ĐẢO TOP-1** | `4.3<->4.5->4.3` (`+0.120`) | [chiến sĩ tình nguyện, xuân tình nguyện] |

**Nhận xét kiểm toán chất lượng Reranker trên Two-Branch:**
- Trên `E22_PROD`: Tất cả `4` ca đảo Top-1 (`id=3: 4.5->4.3`, `id=272: 3.1->3.5` khớp DB cũ, `id=410: 4.5->4.3` khớp DB cũ, `id=418: 4.5->4.3` *Tuyển chiến sĩ XTN*) đều **đúng ngữ nghĩa hoàn toàn**.
- Trên `E13_REC`: `6/7` ca đảo Top-1 là chính xác (`74: 3.1->3.5`, `145: 3.3->3.5` giải cầu lông, `351: 4.5->4.3`, `369: 4.5->4.3`, `410: 4.5->4.3` khớp DB cũ, `458: 4.5->4.3` chiến dịch XTN). Riêng **`id=430`** (*XTN27 | Tuyển quân Chiến dịch XTN Khoa Hóa*): điểm `4.5` bị hạ `-0.04` xuống dưới `3.3` đang đứng giữa `4.5` và `4.3` -> gợi ý **không hạ điểm `4.5` sâu hơn ứng viên thứ 3 ngoại cặp** (hoặc chỉ hoán đổi vị trí giữa 2 tiêu chí trong cặp khi `4.3` đứng hạng 2).

## 5. Phụ lục đầy đủ toàn bộ `306` sự kiện (theo `E22_PROD_V32` + Reranker)

### 5.1 Danh sách `135` sự kiện `PREDICTED`

| `event_id` | Tiêu đề | DB cũ | Predicted (`Grp/Crit`) | Nhánh (`Sample/Rubric`) | Fused Score | Crit Margin | Grp Margin | Reranker? |
|---:|---|---|---|---|---:|---:|---:|---|
| `5` | Workshop NÉT SON | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.4236 | 0.1858 | Không |
| `6` | [GREEN DAY LẦN THỨ IX NĂM 2026] – VÌ MỘT TƯƠNG LAI LUÔN XANH | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.3730 | 0.1852 | Không |
| `10` | [ITogether] - MỞ LINK ĐĂNG KÝ | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.2782 | 0.5022 | Không |
| `11` | Build On Stellar — From Zero To Your First Web3 App | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.3350 | 0.6766 | Không |
| `13` | Thi Thử TOEIC Cơ Sở Phường Chợ Quán | `NULL` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.9576 | 0.6564 | Không |
| `14` | Hiến Máu Tình Nguyện - Một Giọt Máu Cho Đi, Một Cuộc Đời Ở Lại | `NULL` | **`C4/4.2`** | `4.2/4.2` | 1.0000 | 0.8216 | 0.7636 | Không |
| `15` | Vòng Online 1 - Hành Trình Hồi Sinh Tàn Tích (Coding Challenge 2026) | `NULL` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.6186 | 0.4806 | Không |
| `16` | Kỳ thi thử TOEIC | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.8474 | 0.6237 | Không |
| `19` | Chương trình trang bị kỹ năng thời đại số "Ứng dụng công nghệ - Làm chủ | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4130 | 0.3538 | Không |
| `20` | Hội thảo: Xây dựng CV nổi bật và chinh phục phỏng vấn kỹ thuật | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5482 | 0.3619 | Không |
| `22` | Workshop trải nghiệm nghệ thuật làm hoa lá dừa – Lan tỏa nét đẹp văn hóa | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.5506 | 0.5869 | Không |
| `25` | Đăng ký tham quan công ty Saritasa Việt Nam | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5977 | 0.4912 | Không |
| `31` | Talkshow Innovate Your Future | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5614 | 0.4744 | Không |
| `33` | Nghiên cứu Khoa học trong Kỷ nguyên AI: Đạo đức, Bản quyền, Dữ liệu và S | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9188 | 0.7920 | Không |
| `35` | Lớp Lý luận chính trị năm 2026 | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.2531 | 0.7504 | Không |
| `36` | Lớp Phương pháp Nghiên cứu Khoa học 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5386 | 0.6379 | Không |
| `37` | Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9250 | 0.7520 | Không |
| `38` | SEE THE BIGGER PICTURE – SYSTEMS THINKING & STAKEHOLDER MANAGEMENT | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5114 | 0.6178 | Không |
| `42` | Hành trình đồng hành với sinh viên trong học tập - Chuyên đề 05 & 06 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5669 | 0.4235 | Không |
| `45` | [WORKSHOP: VIẾT VÀ CHẤM ĐIỂM CV - BỨC PHÁ HỒ SƠ, CHINH PHỤC NHÀ TUYỂN DỤ | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4650 | 0.4985 | Không |
| `46` | Hội nghị Khoa học lần thứ XV - Tiểu ban Công nghệ Thông tin và Truyền th | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9373 | 0.7264 | Không |
| `47` | Seminar “Human-AI Hybrid System in Algorithmic Trading: Introduction and | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9930 | 0.8739 | Không |
| `58` | [🕹️ HOẠT ĐỘNG THỂ THAO ĐIỆN TỬ “LUNIX 2026” 🕹️] | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.2539 | 0.9200 | Không |
| `60` | CUỘC THI TRẮC NGHIỆM TRỰC TUYẾN “THEO DẤU CHÂN NGƯỜI” | `3.1` | **`C3/3.1`** | `3.1/3.1` | 1.0000 | 0.4361 | 0.6746 | Không |
| `62` | CUỘC THI SÁNG TẠO TRẺ QUỐC GIA TRONG LĨNH VỰC TRÍ TUỆ NHÂN TẠO NĂM 2026 | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.4120 | 0.1229 | Không |
| `77` | Triển lãm Khoa học Đa giác quan: THE SENSUS | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6853 | 0.6040 | Không |
| `79` | Vòng Online 2 - Chinh phục bão cát (Coding Challenge 2026) | `NULL` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.6801 | 0.4142 | Không |
| `83` | [THI THỬ TOEIC] THI THỬ, TRẢI NGHIỆM THẬT | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.9192 | 0.6464 | Không |
| `85` | Seminar khoa học tháng 5: Optical Characterization of Materials using UV | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8361 | 0.7869 | Không |
| `93` | TỌA ĐÀM & TRIỂN LÃM BIOCOMPANION | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6365 | 0.7024 | Không |
| `94` | WEBINAR: INSIDE THE IQC - INTERNATIONAL QUANT CHAMPIONSHIP 2026 | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4981 | 0.5896 | Không |
| `96` | HỘI THẢO “ĐỊNH HƯỚNG PHÁT TRIỂN CÔNG NGHỆ LƯỢNG TỬ TẠI THÀNH PHỐ HỒ CHÍ | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7631 | 0.3619 | Không |
| `97` | [CiEMC - GIAO LƯU ÂM NHẠC] TRỐN KHỎI DEADLINE, VỀ "DƯỚI HIÊN NHÀ" CÙNG C | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.5027 | 0.3292 | Không |
| `99` | MATHSPACE #2 - WORKSHOP GIẢI MÃ MỘT NGHIÊN CỨU | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9077 | 0.7115 | Không |
| `100` | GIAN HÀNG VĂN HÓA – KHÁM PHÁ NÉT ĐẸP TRUYỀN THỐNG, THỬ THÁCH TÀI NĂNG! | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.1859 | 0.7502 | Không |
| `101` | [THAM QUAN THƯ VIỆN] MỞ ĐĂNG KÝ THAM QUAN THƯ VIỆN CHUYẾN SỐ 2: THƯ VIỆN | `NULL` | **`C3/3.8`** | `3.8/3.8` | 1.0000 | 0.2228 | 0.2581 | Không |
| `102` | Phiên họp giả định Hội đồng Thanh niên năm 2026 | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.2773 | 0.0734 | Không |
| `104` | WORKSHOP “NGƯỜI TRẺ CÓ VĂN HÓA – TỪ CÁCH NGHĨ ĐẾN CÁCH SỐNG” | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.4336 | 0.2208 | Không |
| `110` | SERIES “BẢN ĐỒ VĂN HÓA” - SỐ [12]: CÀ MAU | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.1528 | 0.5281 | Không |
| `112` | Series “Bản đồ Văn hóa” - Số [10]: Quảng Ninh | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.3404 | 0.2338 | Không |
| `114` | MINIGAME 20/11 / GIỮ MÙA PHẤN - GÓI TRỌN YÊU THƯƠNG, GỬI NGÀN TRI ÂN | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.5613 | 0.4979 | Không |
| `117` | ẤM ÁP MÙA ĐÔNG 🌹 - TUYỂN TÌNH NGUYỆN VIÊN | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.2739 | 0.5049 | Không |
| `121` | HTTT] - ✨ MATHSPACE #2 - WORKSHOP GIẢI MÃ MỘT NGHIÊN CỨU | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8205 | 0.4782 | Không |
| `134` | U-Sci Hub] Thư mời tham dự Hội nghị Spin-off 28/11/2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5631 | 0.4244 | Không |
| `144` | [🕹️ HOẠT ĐỘNG THỂ THAO ĐIỆN TỬ “LUNIX 2026” 🕹️] | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.5080 | 0.6047 | Không |
| `168` | THI THỬ VSTEP – CƠ HỘI VÀNG CHINH PHỤC CHỨNG CHỈ NGOẠI NGỮ! | `1.9` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.4316 | 0.5407 | Không |
| `169` | CLB Học thuật khoa Sinh học - Công nghệ Sinh học - Tuyển thành viên | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.1929 | 0.3611 | Không |
| `170` | THI THỬ TOEIC 2 KỸ NĂNG – LISTENING & READING | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.8246 | 0.6862 | Không |
| `171` | CHINH PHỤC ĐỊA CẦU 2025 – ĐỢT 1 - ĐỊA CẦU CHUYỂN ĐỘNG | `1.9` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.3965 | 0.1951 | Không |
| `176` | MỞ LINK ĐĂNG KÝ VÒNG ONLINE 2 - CHINH PHỤC BÃO CÁT 🏜️ | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.4313 | 0.2682 | Không |
| `181` | CUỘC THI HỌC THUẬT LỐC XANH LẦN XVII - NĂM 2025 | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.2846 | 0.0777 | Không |
| `182` | BIO-AMBASSADORS x YOUTH SCIENCE AMBASSADORS, OUCRU / WORKSHOP TÌM HIỂU R | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.2211 | 0.1217 | Không |
| `183` | [OTT2026] Cuộc thi học thuật Ong Thông Thái 2026 | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.0966 | 0.0651 | Không |
| `188` | Tuổi trẻ Khoa Khoa học Liên ngành - Lớp ôn thi cuối học kỳ vi tích phân | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6342 | 0.5850 | Không |
| `189` | WESET x HCMUS - Sinh viên ứng dụng tiếng Anh trong học tập | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8305 | 0.5309 | Không |
| `191` | Hội thảo Từ giảng đường đến doanh nghiệp: Góc nhìn thực tế qua các dự án | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6429 | 0.7022 | Không |
| `192` | Hội thảo Cách xây dựng hồ sơ cá nhân nổi bật trong lĩnh vực IT | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6969 | 0.5601 | Không |
| `193` | Đăng kí tham gia Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9431 | 0.7704 | Không |
| `194` | Đăng kí tham gia Seminar Bộ môn Công nghệ Tri thức lần 2 năm 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7249 | 0.6009 | Không |
| `195` | Đăng kí tham gia Seminar Bộ môn Công nghệ Phần mềm lần 1 năm 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8077 | 0.7801 | Không |
| `198` | Chinh phục DSA & System Design - Mở lối vào công ty công nghệ hàng đầu | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6814 | 0.4550 | Không |
| `199` | Đăng ký tham quan công ty GeoComply ngày 3/12 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4994 | 0.2339 | Không |
| `204` | THÔNG BÁO WORKSHOP  “TỪ KỸ NĂNG SỐ ĐẾN CÔNG DÂN TOÀN CẦU” 🌐💻 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.2796 | 0.5262 | Không |
| `207` | [CHEMTALK 7 - MỞ ĐƠN ĐĂNG KÝ] | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6061 | 0.5021 | Không |
| `211` | Chuyên đề 03: Phương pháp xác định đề tài và định hướng nghiên cứu | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6924 | 0.4900 | Không |
| `212` | Chương trình tập huấn Kỹ năng định vị bản thân và xây dựng thương hiệu c | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.3110 | 0.4216 | Không |
| `215` | Workshop STEAMLAND 2027 / Code the Beat – Build What’s Next | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5221 | 0.8464 | Không |
| `216` | Trường Đại học Khoa học Tự nhiên, Đại học Quốc gia TP.HCM - Workshop Ứng | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7424 | 0.7743 | Không |
| `226` | MathSpace #2 - Workshop "Giải mã một nghiên cứu" | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9475 | 0.6342 | Không |
| `228` | Hội thảo “Tiềm năng giảm phát thải của các hệ sinh thái đất ngập nước kh | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6457 | 0.4582 | Không |
| `229` | STAY RELEVANT – SINH VIÊN THỜI AI: LÀM GÌ ĐỂ KHÔNG BỊ THAY THẾ? | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9180 | 0.5437 | Không |
| `230` | GENETECH FORUM 2026: ĐÁNH THỨC TIỀM NĂNG – KẾT NỐI TƯƠNG LAI | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4992 | 0.3957 | Không |
| `231` | SEMINAR / Application-Oriented Recombinant Antibody Engineering and Prot | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9031 | 0.7882 | Không |
| `234` | Hội thảo “Nhu cầu và giải pháp giảng dạy Thống kê trong các ngành khoa h | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7324 | 0.6234 | Không |
| `235` | Hội thảo Toán học và Mật mã 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8000 | 0.7616 | Không |
| `237` | Hội thảo khoa học “Xác suất và Thống kê trong kỷ nguyên số” | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8902 | 0.6941 | Không |
| `238` | Seminar Toán học tính toán "Optimization Methods And Applications In Num | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8416 | 0.7144 | Không |
| `239` | CHUỖI SEMINAR GIẢI TÍCH THÁNG 6 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6090 | 0.7448 | Không |
| `241` | WorldQuant IQC 2026 - International Quant Championship | `NULL` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.4234 | 0.4714 | Không |
| `244` | SEMINAR TOÁN HỌC TÍNH TOÁN "TỐI ƯU HÓA Ở KỶ NGUYÊN TRÍ TUỆ NHÂN TẠO: THÁ | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6282 | 0.7042 | Không |
| `245` | SEMINAR "LOCAL LIMIT THEOREMS FOR OSCILLATING RANDOM WALKS" | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6683 | 0.7219 | Không |
| `247` | WORKSHOP / THIẾT LẬP KẾ HOẠCH TƯƠNG LAI CÙNG Mac & iPad | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.3611 | 0.4497 | Không |
| `248` | HỘI THẢO KHOA HỌC “ĐỊA VẬT LÝ VÀ NĂNG LƯỢNG: ĐỊNH HƯỚNG NGHIÊN CỨU, ĐÀO | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7332 | 0.6538 | Không |
| `250` | SEMINAR: CÔNG NGHỆ ĐÀO TẠO KỸ THUẬT, INDUSTRY 4.0 VÀ CHUYỂN ĐỔI SỐ THEO | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7692 | 0.7967 | Không |
| `251` | ỨNG DỤNG KỸ NỸNG SỐ CHO SINH VIÊN | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5936 | 0.6894 | Không |
| `257` | Workshop: Gemini Mastery - Khai phóng tiềm năng nghiên cứu & kỹ thuật vớ | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5640 | 0.7661 | Không |
| `258` | Chương trình Khóa học mùa hè - Thiết kế bo mạch in PCB | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4446 | 0.4753 | Không |
| `261` | KHẢO SÁT THỰC TRẠNG VÀ TIỀM NĂNG KHỞI NGHIỆP VÀ ĐỔI MỚI SÁNG TẠO CỦA NGƯ | `NULL` | **`C2/2.3`** | `2.3/2.3` | 1.0000 | 0.6765 | 0.6892 | Không |
| `262` | MỜI SINH VIÊN THỰC HIỆN KHẢO SÁT NHU CẦU Ở KÝ TÚC XÁ ĐHQG-HCM | `2.3` | **`C2/2.3`** | `2.3/2.3` | 1.0000 | 0.5512 | 0.6882 | Không |
| `290` | [MICUS / TỰ TIN NÓI 2026] / WORKSHOP “TỰ TIN NÓI KHÔNG” GIỮA ĐÁM ĐÔNG | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.5011 | 0.3720 | Không |
| `298` | WORKSHOP / ACADEMIC WRITING: WHY IT MATTERS AND HOW TO DO IT WELL IN THE | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6225 | 0.7596 | Không |
| `304` | [HOẠT ĐỘNG] - KHỞI ĐỘNG "ĐƯỜNG ĐUA TRI THỨC: HCMUS TRONG TÔI" | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.5506 | 0.6179 | Không |
| `306` | [HOẠT ĐỘNG “HOHO DU KÝ” - SỐ 05: ƯƠM MẦM TRI THỨC] | `4.5` | **`C4/4.5`** | `4.5/4.5` | 1.0000 | 0.4829 | 0.2351 | Không |
| `317` | [WORKSHOP “KỸ NĂNG SỐ – HÀNH TRANG TRONG KỶ NGUYÊN VƯƠN MÌNH”] 🌐 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.3358 | 0.5085 | Không |
| `322` | Cuộc thi tuyên truyền phòng chống lừa đảo trực tuyến, đảm bảo an toàn, a | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.8433 | 0.5293 | Không |
| `325` | CUỘC THI TRẮC NGHIỆM TRỰC TUYẾN “THEO DẤU CHÂN NGƯỜI” | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.3796 | 0.5701 | Không |
| `326` | TALKSHOW: TRÍ TUỆ NHÂN TẠO HƯỚNG ĐẾN TƯƠNG LAI | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7102 | 0.7386 | Không |
| `358` | WORKSHOP “ĐỦ NẮNG HOA SẼ NỞ” 🌻 | `3.5` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.2792 | 0.3180 | Không |
| `361` | [HTTT] 📌📌📌 𝐖𝐎𝐑𝐊𝐒𝐇𝐎𝐏 𝐎𝐍𝐋𝐈𝐍𝐄: 𝐂𝐎𝐏𝐈𝐋𝐎𝐓 𝐀𝐈 𝐀𝐆𝐄𝐍𝐓𝐒 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4238 | 0.6529 | Không |
| `367` | TỰ TAY XÂY DỰNG GIẢI PHÁP AI VỚI #VIBECODING #BUILDWITHGOOGLEAI | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8118 | 0.8374 | Không |
| `369` | [“ĐÔNG ẤM - BỮA CƠM NHÂN ÁI”] - [THÔNG BÁO HOẠT ĐỘNG] 💗 | `NULL` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.3666 | 0.3240 | Không |
| `371` | MỜI THAM QUAN GIAN HÀNG HỘI CHỢ KHOA HỌC BIOXPLORE NĂM 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6730 | 0.6172 | Không |
| `372` | HỘI THẢO “KẾT NỐI NĂNG LỰC ĐẠI HỌC – DOANH NGHIỆP: THÚC ĐẨY HỢP TÁC TRON | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4626 | 0.3891 | Không |
| `374` | WORKSHOP MACHINE LEARNING & AI FOR LIFE SCIENCES 2026 | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8755 | 0.8981 | Không |
| `379` | SAB in HCMUS - Tuyển tình nguyện viên Ấm Áp Mùa Đông | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.2449 | 0.5258 | Không |
| `380` | [HTTT] Hội thảo “Định hướng phát triển hệ sinh thái và chuỗi giá trị ngà | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6793 | 0.4119 | Không |
| `385` | [DEBUG CUỐI KỲ ĐỢT 1] - MỞ FORM ĐĂNG KÝ | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9605 | 0.5709 | Không |
| `390` | CHƯƠNG TRÌNH TẬP HUẤN SINH VIÊN “LÀM CHỦ TRÍ TUỆ NHÂN TẠO BẰNG TƯ DUY TO | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5803 | 0.7120 | Không |
| `392` | SEMINAR: NATURAL GRADIENT FOR STATISTICAL OPTIMISATION: THEORY, COMPUTAT | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8694 | 0.7050 | Không |
| `393` | HỘI THẢO ĐỊNH HƯỚNG NGHỀ NGHIỆP: TỪ TƯ DUY TOÁN HỌC ĐẾN CƠ HỘI NGHỀ NGHI | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6127 | 0.5589 | Không |
| `396` | CLB Sinh viên 5 Tốt HCMUS - Chiến dịch Xuân tình nguyện 2027 | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.4055 | 0.1545 | Không |
| `397` | CLB Sinh viên 5 Tốt HCMUS - Hoạt động gây quỹ Chiến dịch Xuân Tình Nguyệ | `4.5` | **`C4/4.5`** | `4.5/4.5` | 1.0000 | 0.4268 | 0.4253 | Không |
| `403` | Google Developer Groups On Campus - AI Riser Vietnam | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4420 | 0.7857 | Không |
| `404` | CLB Học Thuật Khoa Toán-Tin học - Chiến dịch Hỗ trợ ôn tập cuối kỳ I | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5834 | 0.6038 | Không |
| `407` | Cá Voi Vượt Vũ Môn - Luyện đề Offline | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5175 | 0.5282 | Không |
| `408` | THI THỬ TOEIC – VƯƠN TẦM HỘI NHẬP | `1.6` | **`C1/1.6`** | `1.6/1.6` | 1.0000 | 0.9441 | 0.3921 | Không |
| `409` | SAB in HCMUS - Tuyển cộng tác viên tình nguyện Bước Chân Yêu Thương | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.4374 | 0.4371 | Không |
| `417` | SEMINAR GIẢI TÍCH: VỀ ĐỐI XỨNG TRONG KHÔNG GIAN THAM SỐ VÀ ĐỊNH LUẬT BẢO | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.9823 | 0.8011 | Không |
| `423` | Nhà Văn hóa Sinh viên TP. Hồ Chí Minh - Âm nhạc dân tộc học đường | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.3391 | 0.6838 | Không |
| `425` | Workshop chuyên đề: “Khởi nghiệp & Đổi mới sáng tạo trong ngành Khoa học | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6622 | 0.5585 | Không |
| `429` | Chi Đoàn - Chi Hội 26HOH_DKD3 - Hoạt động tham quan “Dấu Ấn Thời Gian” | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.6422 | 0.6485 | Không |
| `431` | Diễn đàn Khoa học – Doanh nghiệp và Đổi mới Sáng tạo lần III – năm 2026 | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6409 | 0.3569 | Không |
| `432` | Trường Đại học Khoa học Tự nhiên, Đại học Quốc gia TP.HCM - Khóa học Ứng | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.7976 | 0.5903 | Không |
| `433` | CLB Sinh viên 5 Tốt HCMUS - Phỏng vấn Chiến dịch Xuân Tình Nguyện 2027 | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.1716 | 0.1420 | Không |
| `434` | Khoa Môi Trường - Tọa đàm “Hiểu mình – Hiểu nghề – Kiến tạo tương lai” | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4296 | 0.3722 | Không |
| `435` | CLB Học Thuật Khoa Toán-Tin học - Workshop Ôn tập cuối kỳ I | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.8728 | 0.6868 | Không |
| `436` | CLB Kỹ năng - Tuyển quân Chiến sĩ Xuân Tình Nguyện 2027 | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.1999 | 0.2413 | Không |
| `438` | [TALKSHOW] “MỘT CHÚT CHO MÌNH” | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.2677 | 0.2674 | Không |
| `439` | [THÔNG BÁO SỐ 1] - [HỘI NGHỊ KHOA HỌC TRẺ TRƯỜNG ĐẠI HỌC KHOA HỌC TỰ NHI | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.4026 | 0.1215 | Không |
| `445` | Workshop “Hành trang sinh viên Tự nhiên: Vững tâm trí – Đẹp kết nối” | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0300 | 0.1554 | 0.1917 | Có |
| `446` | Phòng Công tác Sinh viên - Khảo sát đánh giá hoạt động giảng dạy học kỳ | `NULL` | **`C2/2.3`** | `2.3/2.3` | 1.0000 | 0.3694 | 0.3620 | Không |
| `447` | SEMINAR THỐNG KÊ - Frequency-domain Regularization for Dynamic Factor Mo | `NULL` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.5773 | 0.7332 | Không |
| `449` | GIẢI ĐẤU LIÊN QUÂN MOBILE - COMMUNITY CUP T12 | `NULL` | **`C3/3.5`** | `3.5/3.5` | 1.0000 | 0.4000 | 0.7974 | Không |
| `452` | Nhà Văn hóa Sinh viên TP. Hồ Chí Minh - Chuyến xe mùa Xuân lần thứ 26 | `4.3` | **`C4/4.3`** | `4.3/4.3` | 1.0000 | 0.1880 | 0.4778 | Không |
| `457` | NTHU–HCMUS JOINT SEMINAR: ADVANCES IN PHYSICS AND RESEARCH COLLABORATION | `1.9` | **`C1/1.9`** | `1.9/1.9` | 1.0000 | 0.6656 | 0.7110 | Không |

### 5.2 Danh sách `171` sự kiện `NEEDS_REVIEW` kèm Reason đầy đủ

| `event_id` | Tiêu đề | DB cũ | Nhánh (`Sample/Rubric`) | Top-3 Fused (`Crit:Score`) | Crit Margin | Reranker? | Toàn bộ Review Reason |
|---:|---|---|---|---|---:|---|---|
| `3` | BƯỚC CHÂN YÊU THƯƠNG | `NULL` | `4.5/4.3` | `4.3`:0.841, `4.5`:0.832, `3.5`:0.426 | 0.0086 | Có (`4.5->4.3`) | narrow_stage2_criterion_margin (criterion_margin=0.0086 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `4` | NGÀY HỘI TRI ÂN VÀ KẾT NỐI NĂM 2026 | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.9`:0.551, `3.2`:0.301 | 0.4492 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `18` | Chiến dịch “10 ngày Sống xanh cùng HCMUS” và Ngày hội Sống x | `NULL` | `3.3/4.3` | `3.3`:0.814, `4.3`:0.750, `3.5`:0.647 | 0.0641 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0641 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=4.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `21` | Cuộc thi ảnh tri ân thầy cô nhân ngày 20/11 [Chạm khung ký ứ | `3.5` | `3.5/3.2` | `3.1`:0.687, `3.3`:0.561, `3.2`:0.500 | 0.1260 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.2) |
| `24` | Buổi giới thiệu về các chương trình học bổng trường Đại học | `NULL` | `1.9/3.8` | `3.8`:0.900, `1.9`:0.890, `3.3`:0.404 | 0.0106 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0106 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=3.8) |
| `28` | SẮC MÀU QUÂN NGŨ - NƠI NHỊP ĐẬP THANH XUÂN HÒA QUYỆN | `3.5` | `3.5/3.3` | `3.5`:0.849, `3.3`:0.625, `4.5`:0.622 | 0.2242 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `29` | Chương trình Hành trang tân sinh viên khóa tuyển 2026 | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.9`:0.689, `3.2`:0.502 | 0.3107 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `32` | Workshop Kỹ năng “Định vị Thương hiệu cá nhân trên không gia | `1.9` | `1.9/3.5` | `3.5`:0.995, `1.9`:0.939, `1.6`:0.280 | 0.0555 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0555 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `34` | Lễ khai mạc & Vòng loại bảng đội tuyển Hội thi Olympic các m | `NULL` | `3.3/3.1` | `3.3`:0.792, `3.1`:0.750, `1.6`:0.302 | 0.0427 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0427 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.1); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `39` | BIO-AMBASSADORS CLUB / HÒA VỊ - KHÁM PHÁ NGHỆ THUẬT NƯỚC CHẤ | `3.5` | `1.9/3.5` | `3.5`:0.801, `1.9`:0.610, `3.3`:0.432 | 0.1912 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `40` | Cuộc thi trực tuyến: CÔNG DÂN SỐ THÔNG THÁI – Nhận diện và đ | `NULL` | `3.5/3.1` | `3.5`:0.986, `3.1`:0.748, `2.3`:0.448 | 0.2382 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `41` | HOẠT ĐỘNG TÌNH NGUYỆN “GẮN KẾT YÊU THƯƠNG” MÙA 6 | `4.5` | `4.5/4.3` | `4.5`:0.992, `4.3`:0.750, `3.3`:0.350 | 0.2417 | Không | branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `43` | Đăng ký lịch khám sức khỏe định kỳ cho sinh viên đợt 1 năm 2 | `NULL` | `3.3/3.2` | `3.3`:0.861, `3.2`:0.799, `2.3`:0.515 | 0.0614 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0614 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `44` | Workshop Quản lý cuộc sống hiệu quả cùng OPPO AI | `1.9` | `1.9/3.5` | `1.9`:0.792, `3.5`:0.625, `3.8`:0.308 | 0.1674 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `48` | Buổi giới thiệu về các chương trình PhD và hoạt động nghiên | `1.9` | `1.9/3.8` | `1.9`:0.937, `3.8`:0.747, `3.3`:0.317 | 0.1905 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.8) |
| `49` | Mini-course “Introduction to Multiagent Learning” | `1.9` | `1.9/3.5` | `1.9`:0.998, `3.5`:0.500, `1.6`:0.340 | 0.4981 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `50` | Cuộc thi Ý tưởng Khởi nghiệp Sinh viên - InnoStar 2026 | `NULL` | `1.6/3.5` | `1.6`:0.962, `1.9`:0.957, `3.5`:0.829 | 0.0041 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0041 < 0.08); branch_disagreement (sample_top1=1.6, rubric_top1=3.5) |
| `51` | Ngày hội Văn hóa 2026 - Khám phá Trà Việt | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.419, `3.5`:0.300 | 0.5806 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `52` | Ngày hội Truyền thống Khoa Môi trường 2026 | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.311, `3.5`:0.197 | 0.6888 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `54` | [CHUỖI HOẠT ĐỘNG HƯỞNG ỨNG NGÀY HỘI VĂN HÓA VIỆT NAM] SERIES | `NULL` | `3.5/3.1` | `3.5`:0.799, `3.3`:0.727, `3.1`:0.583 | 0.0718 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0718 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `56` | Nhà Văn hóa Sinh viên TP. Hồ Chí Minh - Ngày hội Văn hóa 202 | `NULL` | `3.5/3.3` | `3.3`:0.998, `3.2`:0.516, `3.5`:0.500 | 0.4821 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `61` | Đêm nhạc chào đón Tân sinh viên: "Đón Gió" | `3.5` | `3.5/3.8` | `3.5`:0.801, `3.3`:0.723, `3.8`:0.670 | 0.0776 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0776 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.8) |
| `63` | GIẢI CỜ VUA HỌC SINH, SINH VIÊN THÀNH PHỐ HỒ CHÍ MINH MỞ RỘN | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.558, `3.2`:0.316 | 0.4422 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `74` | Cuộc thi tìm hiểu pháp luật trực tuyến “Hiểu luật - Sống xan | `NULL` | `3.5/3.1` | `3.1`:0.902, `3.5`:0.670, `3.3`:0.416 | 0.2320 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `75` | Hành trình Bản lĩnh – Hạt giống Xanh lần thứ II, năm 2026 | `NULL` | `3.3/2.3` | `3.3`:0.897, `2.3`:0.571, `3.5`:0.422 | 0.3260 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=2.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `78` | Chiến dịch Mùa hè xanh Trường Đại học Khoa học tự nhiên, ĐHQ | `NULL` | `3.3/3.3` | `3.3`:1.000, `4.3`:0.735, `4.5`:0.632 | 0.2646 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `80` | Cuộc thi nghệ thuật Outr Space X: EPHEMERAL | `NULL` | `3.5/3.1` | `3.5`:0.676, `3.3`:0.534, `1.9`:0.530 | 0.1413 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `81` | [The Stage 2026: “FRAME YOUR SOUL”] | `NULL` | `3.3/3.1` | `3.3`:0.952, `3.1`:0.600, `1.6`:0.551 | 0.3521 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.1); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `82` | HOẠT ĐỘNG TÌNH NGUYỆN “VƯỢT NẮNG” | `NULL` | `4.3/4.3` | `4.3`:1.000, `3.5`:0.690, `4.5`:0.617 | 0.3102 | Không | narrow_stage1_group_margin (group_margin=0.0209 < 0.05) |
| `84` | LẬP ĐỘI CHƠI TEAMBUILDING CÙNG NHÀ HỘI HÓA | `NULL` | `4.5/3.5` | `3.5`:0.998, `4.5`:0.957, `4.3`:0.795 | 0.0409 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0409 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=3.5) |
| `87` | LỐC XANH LẦN THỨ XVIII CHÍNH THỨC KHỞI ĐỘNG – BỨT PHÁ CÙNG N | `NULL` | `3.5/1.6` | `1.6`:0.880, `3.5`:0.628, `3.3`:0.551 | 0.2528 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=1.6) |
| `89` | Challenge “Unveiling the Secrets of the Americas” | `NULL` | `3.5/1.6` | `3.5`:0.755, `1.6`:0.599, `3.1`:0.318 | 0.1563 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=1.6) |
| `90` | Cuộc thi trắc nghiệm trực tuyến kiến thức Phòng cháy, chữa c | `NULL` | `3.5/3.3` | `3.5`:0.921, `4.5`:0.859, `3.1`:0.723 | 0.0629 | Có (`3.5->3.5`) | narrow_stage2_criterion_margin (criterion_margin=0.0629 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `91` | [36H KHÁC BIỆT MÙA 5 - NĂM 2026] | `4.3` | `4.5/4.3` | `4.3`:0.876, `3.3`:0.858, `4.5`:0.794 | 0.0179 | Không | narrow_stage1_group_margin (group_margin=0.0216 < 0.05); narrow_stage2_criterion_margin (criterion_margin=0.0179 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `92` | MICROBIOLOGY NOVA 2026 | `NULL` | `1.9/1.6` | `1.9`:0.774, `1.6`:0.754, `3.5`:0.613 | 0.0208 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0208 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=1.6); criterion_1_9_catch_all_guard (Q23: narrow margin=0.0208 against candidate 1.6; verify academic/career scope vs movement activity) |
| `95` | ẤM ÁP MÙA ĐÔNG - GIỚI THIỆU ĐỊA ĐIỂM THIỆN NGUYỆN | `NULL` | `4.5/4.3` | `4.5`:0.909, `4.3`:0.835, `3.8`:0.212 | 0.0738 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0738 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `105` | PHÁT THUỐC TẨY GIUN ĐỢT 2 NĂM 2026 | `NULL` | `3.3/2.3` | `3.3`:0.912, `3.2`:0.684, `2.3`:0.599 | 0.2282 | Không | narrow_stage1_group_margin (group_margin=0.0000 < 0.05); branch_disagreement (sample_top1=3.3, rubric_top1=2.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `107` | ĐẠI NHẠC HỘI BCONS BESTIVAL 2026 - NHẠC ĐA TẦNG, SỐNG ĐA BES | `NULL` | `3.3/3.2` | `3.3`:0.963, `3.5`:0.531, `3.2`:0.500 | 0.4321 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `108` | Không gian trưng bày, giới thiệu và trải nghiệm trang phục d | `NULL` | `3.5/2.3` | `3.5`:0.907, `2.3`:0.500, `3.3`:0.371 | 0.4073 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=2.3) |
| `109` | Không gian VR Art “Di sản số” và Workshop “Từ di sản truyền | `NULL` | `1.9/3.5` | `1.9`:0.929, `3.5`:0.833, `1.6`:0.215 | 0.0960 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.5); criterion_1_9_catch_all_guard (Q23: narrow margin=0.0960 against candidate 3.5; verify academic/career scope vs movement activity) |
| `113` | LET IT SHINE 2026 - Đêm Chung kết | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.8`:0.463, `3.2`:0.241 | 0.5374 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `115` | TALKSHOW “TỪ BẢN LÀNG ĐẾN GIẢNG ĐƯỜNG” | `NULL` | `1.9/3.5` | `3.5`:0.802, `1.9`:0.760, `3.3`:0.600 | 0.0418 | Không | narrow_stage1_group_margin (group_margin=0.0360 < 0.05); narrow_stage2_criterion_margin (criterion_margin=0.0418 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `116` | WORKSHOP “VĂN HÓA CỦA NGƯỜI TRẺ TRONG BỐI CẢNH SỐ – TỪ CÁCH | `NULL` | `1.9/3.5` | `3.5`:0.998, `1.9`:0.795, `3.3`:0.229 | 0.2032 | Không | narrow_stage1_group_margin (group_margin=0.0358 < 0.05); branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `120` | CÙNG CLB LIVESTREAM FOR SHARING (HSIA) ĐỔ BỘ TUẦN LỄ CÔNG NG | `1.9` | `1.9/3.3` | `1.9`:0.822, `3.3`:0.699, `3.5`:0.429 | 0.1227 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.3) |
| `122` | LIÊN HOAN VĂN NGHỆ] NGÀY HỘI TIẾP BƯỚC TRUYỀN THỐNG HỌC SINH | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.300, `3.5`:0.281 | 0.6996 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `123` | HTTT] [NGÀY TÌNH NGUYỆN ĐỎ 2026: GIỌT XUÂN HỒNG - MỞ ĐƠN ĐĂN | `NULL` | `4.5/4.2` | `4.3`:0.743, `4.2`:0.600, `4.5`:0.576 | 0.1432 | Có (`4.3->4.3`) | branch_disagreement (sample_top1=4.5, rubric_top1=4.2) |
| `124` | GIỚI THIỆU & MỞ FORM] 🌟 CHUỖI CHƯƠNG TRÌNH TALKSHOW “ĐỂ NGOẠ | `1.9` | `3.3/1.9` | `1.9`:0.750, `3.3`:0.732, `1.6`:0.526 | 0.0177 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0177 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=1.9); criterion_1_9_catch_all_guard (Q23: narrow margin=0.0177 against candidate 3.3; verify academic/career scope vs movement activity) |
| `126` | HCMUS ACTIVE YOUTH 2026 / HEALTHY CHALLENGE – THỬ THÁCH SỐNG | `NULL` | `3.3/3.2` | `3.3`:0.896, `3.2`:0.583, `3.5`:0.418 | 0.3138 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `129` | HTTT] - [GÂY QUỸ - GÓP NẮNG YÊU THƯƠNG] | `4.5` | `4.5/3.2` | `4.5`:0.991, `4.3`:0.762, `3.2`:0.500 | 0.2292 | Không | branch_disagreement (sample_top1=4.5, rubric_top1=3.2) |
| `130` | DREAM CONCERT VIETNAM 2026 | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.1`:0.305, `3.2`:0.293 | 0.6952 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `131` | CHUỖI HOẠT ĐỘNG HƯỞNG ỨNG NGÀY HỘI VĂN HÓA VIỆT NAM] SERIES | `3.5` | `3.5/3.3` | `3.5`:0.795, `3.3`:0.750, `4.5`:0.623 | 0.0459 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0459 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `133` | XTN 2027] ĐỘI HÌNH CLB SINH VIÊN 5 TỐT / GIEO NẮNG XUÂN / CH | `NULL` | `4.5/4.3` | `4.5`:0.815, `4.3`:0.811, `3.3`:0.474 | 0.0045 | Có (`4.5->4.5`) | narrow_stage2_criterion_margin (criterion_margin=0.0045 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `135` | Bí quyết giúp sinh viên HCMUS lọt "mắt xanh" phòng QA/QC & R | `1.9` | `1.9/2.3` | `1.9`:0.829, `2.3`:0.625, `1.6`:0.000 | 0.2039 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=2.3) |
| `136` | HÔM NAY (01/12/2026) – NGÀY CUỐI CÙNG KHÁM SỨC KHỎE ĐỊNH KỲ | `NULL` | `3.3/3.2` | `3.3`:0.827, `3.2`:0.751, `2.3`:0.404 | 0.0756 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0756 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `138` | THÔNG BÁO] TRIỂN KHAI XÉT TRAO DANH HIỆU “THANH NIÊN TIÊN TI | `NULL` | `3.5/3.2` | `3.3`:0.615, `3.1`:0.539, `3.5`:0.507 | 0.0759 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0759 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `140` | CALL FOR ATTENDEES / SCIENCE FAIR 2026 | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.9`:0.877, `3.2`:0.457 | 0.1234 | Không | narrow_stage1_group_margin (group_margin=0.0263 < 0.05); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `145` | GIẢI THI ĐẤU CẦU LÔNG MỞ RỘNG “BIO-GEO” NĂM 2026 CHÍNH THỨC | `NULL` | `3.3/3.2` | `3.3`:0.909, `3.5`:0.721, `3.2`:0.500 | 0.1886 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `147` | [CHÍNH THỨC MỞ ĐƠN] GIẢI BÓNG ĐÁ NAM KHOA VẬT LÝ – VẬT LÝ KỸ | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.372, `3.5`:0.276 | 0.6278 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `148` | [CHUỖI HOẠT ĐỘNG HƯỞNG ỨNG NGÀY HỘI VĂN HÓA VIỆT NAM] SERIES | `3.5` | `3.3/3.5` | `3.3`:0.899, `3.5`:0.800, `1.9`:0.649 | 0.0991 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.5); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `150` | Tuổi trẻ Trường Đại học Khoa học tự nhiên - Hội thi tiếng An | `NULL` | `3.5/3.1` | `3.5`:0.904, `1.6`:0.704, `3.1`:0.627 | 0.1995 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `152` | THỬ THÁCH THỂ LỰC – CHINH PHỤC TIÊU CHUẨN “THỂ LỰC TỐT” 💪 | `NULL` | `3.3/3.2` | `3.3`:0.657, `3.2`:0.500, `2.3`:0.474 | 0.1571 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `153` | Tự tay sáng tạo - Lan tỏa lối sống xanh tại Sân chơi “Sắc mà | `NULL` | `3.3/3.5` | `3.3`:0.985, `3.5`:0.571, `4.3`:0.462 | 0.4137 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.5); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `154` | Khám phá ngành học & thử tài kiến thức tại Không gian “RÈN L | `1.9` | `1.9/3.8` | `3.3`:0.965, `1.9`:0.857, `3.8`:0.500 | 0.1080 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.8); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `157` | [CHƯƠNG TRÌNH CHUYẾN XE MÙA XUÂN LẦN THỨ 26 NĂM 2027 - "HẠNH | `4.3` | `4.3/4.5` | `4.5`:0.995, `4.3`:0.971, `3.3`:0.656 | 0.0233 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0233 < 0.08); branch_disagreement (sample_top1=4.3, rubric_top1=4.5) |
| `159` | Tiếp sức kì thi đang đến để làm ấm hơn cho mùa đông năm nay❄ | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.667, `1.9`:0.612 | 0.3329 | Không | narrow_stage1_group_margin (group_margin=0.0153 < 0.05); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `162` | Đoàn khoa - Liên Chi Hội khoa Hóa học ĐH.KHTN - Tiếp sức kỳ | `NULL` | `3.3/1.9` | `3.3`:0.990, `1.9`:0.666, `1.6`:0.520 | 0.3244 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=1.9); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `172` | THANH NIÊN TIẾN LÀM THEO LỜI BÁC VÀ TẬP THỂ TIÊN TIẾN LÀM TH | `NULL` | `3.5/3.2` | `3.3`:0.688, `3.5`:0.631, `3.2`:0.500 | 0.0574 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0574 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `173` | HÀNH TRÌNH TRI THỨC ĐỊA LÝ 2026 | `NULL` | `3.3/1.6` | `1.6`:0.839, `3.3`:0.695, `3.5`:0.516 | 0.1442 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=1.6) |
| `174` | CUỘC THI KỸ NĂNG SỐ: CHINH PHỤC TRÍ TUỆ NHÂN TẠO | `NULL` | `1.9/1.6` | `1.6`:0.714, `3.5`:0.667, `1.9`:0.646 | 0.0462 | Có (`1.6->1.6`) | narrow_stage2_criterion_margin (criterion_margin=0.0462 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=1.6) |
| `175` | [CHÍNH THỨC MỞ ĐƠN] GIẢI BÓNG ĐÁ NAM KHOA VẬT LÝ – VẬT LÝ KỸ | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.353, `3.5`:0.285 | 0.6471 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `178` | HỘI THI HỌC THUẬT “THẾ MẠNH VẬT LIỆU” LẦN THỨ XX - NĂM 2026 | `NULL` | `3.3/1.6` | `1.6`:0.750, `3.3`:0.623, `1.9`:0.232 | 0.1277 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=1.6) |
| `186` | Khoa Môi Trường - Chương trình Chào đón Tân sinh viên Khoa M | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.9`:0.380, `3.2`:0.328 | 0.6197 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `190` | Ngày hội việc làm Khoa Công nghệ thông tin 2026 | `1.9` | `3.3/3.8` | `1.9`:0.946, `3.3`:0.864, `3.8`:0.833 | 0.0820 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.8); criterion_1_9_catch_all_guard (Q23: narrow margin=0.0820 against candidate 3.3; verify academic/career scope vs movement activity) |
| `196` | Seminar Physical Reservoir Computing Using Oscillator Networ | `1.9` | `1.9/1.6` | `1.9`:0.996, `1.6`:0.500, `2.3`:0.000 | 0.4955 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=1.6) |
| `200` | Đăng ký tham gia Trường hè "FIT@HCMUS Summer School on Intel | `1.9` | `1.9/2.3` | `1.9`:0.840, `2.3`:0.624, `1.6`:0.000 | 0.2155 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=2.3) |
| `202` | ĐHQG-HCM TỔ CHỨC CHƯƠNG TRÌNH TALKSHOW “KHÁCH MỜI CỦA ĐẠI HỌ | `3.5` | `3.5/3.3` | `3.5`:0.905, `3.3`:0.801, `1.9`:0.514 | 0.1039 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `209` | Hội thi Tự hào tuổi trẻ Thành phố mang tên Bác | `NULL` | `3.5/3.1` | `3.5`:0.795, `3.1`:0.571, `3.3`:0.395 | 0.2243 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `217` | Chi Đoàn - Chi Hội 25C10 - Sinh hoạt chi hội: Hành trang sin | `1.9` | `1.9/3.5` | `1.9`:0.915, `3.5`:0.748, `3.2`:0.376 | 0.1671 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `221` | NGÀY HỘI TRUYỀN THỐNG KHOA HOÁ HỌC NĂM 2025 | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.8`:0.485, `1.9`:0.464 | 0.5146 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `223` | INSIDE THE IQC - INTERNATIONAL QUANT CHAMPIONSHIP 2026 | `NULL` | `1.9/1.6` | `1.9`:1.000, `1.6`:0.583, `3.3`:0.501 | 0.4171 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=1.6) |
| `224` | MILWAUKEE ENGINEERING DEVELOPMENT PROGRAM JOURNEY | `1.9` | `1.9/3.8` | `1.9`:0.995, `3.5`:0.538, `3.8`:0.500 | 0.4560 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.8) |
| `227` | Hội nghị Ươm mầm Thế hệ Xanh 2026 | `1.9` | `4.5/4.3` | `4.5`:0.709, `3.3`:0.616, `4.3`:0.599 | 0.0932 | Không | branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `232` | ASU DOW VIETNAM STEM PROGRAM: eProjects7 | `1.9` | `1.9/3.8` | `1.9`:0.862, `3.8`:0.600, `3.5`:0.591 | 0.2624 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.8) |
| `240` | SEMINAR RESONANCE SNAPSHOTS | `1.9` | `1.9/2.3` | `1.9`:0.637, `2.3`:0.500, `1.6`:0.000 | 0.1374 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=2.3) |
| `243` | SEMINAR GIẢI TÍCH: MULTIPHASE EULER FLOWS AS A HARD-ROUTING | `1.9` | `1.9/2.3` | `1.9`:0.911, `2.3`:0.500, `1.6`:0.000 | 0.4115 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=2.3) |
| `255` | Hội thi học thuật “Hóa học và Tôi” lần thứ XXIII - Năm 2026 | `NULL` | `1.6/1.6` | `1.6`:1.000, `3.3`:0.719, `3.5`:0.315 | 0.2811 | Không | narrow_stage1_group_margin (group_margin=0.0278 < 0.05) |
| `256` | Healthy Challenge – Thử thách sống khỏe! - HCMUS Active Yout | `NULL` | `3.3/3.2` | `3.3`:0.833, `3.2`:0.583, `3.5`:0.399 | 0.2497 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `259` | WATCH PARTY – NVIDIA GTC 2026 | `1.9` | `3.3/3.3` | `3.3`:1.000, `1.9`:0.573, `3.2`:0.311 | 0.4274 | Không | narrow_stage1_group_margin (group_margin=0.0219 < 0.05); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `265` | CUỘC THI TRỰC TUYẾN “SINH VIÊN TRƯỜNG ĐẠI HỌC KHOA HỌC TỰ NH | `NULL` | `3.3/2.3` | `3.3`:0.762, `2.3`:0.600, `3.1`:0.582 | 0.1620 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=2.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `269` | STORY IN PIXELS 2026 📸 - THE LENS IS OPEN | `NULL` | `3.3/3.1` | `3.3`:0.608, `1.6`:0.561, `3.1`:0.500 | 0.0468 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0468 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.1); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `272` | CUỘC THI TRỰC TUYẾN NGỌN LỬA THANH NIÊN | `3.5` | `3.1/3.2` | `3.5`:0.918, `3.1`:0.905, `3.3`:0.532 | 0.0133 | Có (`3.1->3.5`) | narrow_stage2_criterion_margin (criterion_margin=0.0133 < 0.08); branch_disagreement (sample_top1=3.1, rubric_top1=3.2); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `276` | Đoàn khoa - Liên chi Hội CNTT KHTN - [THANH NIÊN KHỎE ĐỢT 2] | `NULL` | `4.3/3.2` | `3.2`:0.701, `4.3`:0.641, `3.5`:0.378 | 0.0594 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0594 < 0.08); branch_disagreement (sample_top1=4.3, rubric_top1=3.2) |
| `277` | Đoàn Khoa - Liên Chi Hội Khoa Toán - Tin học HCMUS - SỐNG KH | `NULL` | `3.3/3.2` | `3.5`:0.777, `3.3`:0.742, `3.2`:0.500 | 0.0351 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0351 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.2) |
| `278` | HCMUS RUN – MỖI BƯỚC CHẠY, MỘT BƯỚC KHỎE! | `NULL` | `3.3/3.2` | `3.3`:0.943, `3.5`:0.685, `3.2`:0.500 | 0.2587 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `279` | Lễ phát động giới thiệu chính sách sử dụng giao thông công c | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.366, `2.3`:0.268 | 0.6344 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `280` | Chương trình đồng diễn “Sinh viên TP. Hồ Chí Minh – Khát vọn | `NULL` | `3.5/3.3` | `3.5`:0.811, `3.3`:0.602, `3.8`:0.446 | 0.2089 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `281` | [Sing with FETEL: Echo Wave] – Cùng nhau hòa nhịp kỷ niệm ch | `3.5` | `3.5/3.3` | `3.3`:0.874, `3.5`:0.681, `3.1`:0.499 | 0.1927 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `282` | ĐĂNG KÝ THAM GIA CỔ VŨ VÒNG CHUNG KẾT - HỘI THI HỌC THUẬT "T | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.6`:0.719, `3.5`:0.334 | 0.2813 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `286` | CHÍNH THỨC MỞ ĐƠN ĐĂNG KÝ / XUÂN TÌNH NGUYỆN 2027 - ĐỘI HÌNH | `4.3` | `4.3/3.3` | `3.3`:0.873, `4.3`:0.862, `4.5`:0.677 | 0.0104 | Có (`3.3->3.3`) | narrow_stage1_group_margin (group_margin=0.0328 < 0.05); narrow_stage2_criterion_margin (criterion_margin=0.0104 < 0.08); branch_disagreement (sample_top1=4.3, rubric_top1=3.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `287` | MINIGAME Ô CHỮ: UNCLE HO IN OUR HEARTS 🧩 | `1.9` | `4.3/3.5` | `3.5`:0.999, `3.3`:0.688, `4.3`:0.518 | 0.3104 | Không | branch_disagreement (sample_top1=4.3, rubric_top1=3.5) |
| `289` | CHÍNH THỨC CÔNG BỐ DIỄN GIẢ VÀ MC WORKSHOP “DECODE THE SILEN | `1.9` | `3.5/3.5` | `3.5`:1.000, `1.9`:0.447, `3.3`:0.291 | 0.5527 | Không | narrow_stage1_group_margin (group_margin=0.0201 < 0.05) |
| `291` | [MỞ ĐĂNG KÍ GIẢI ĐẤU LIÊN QUÂN MOBILE –TỨ PHƯƠNG ĐẠI CHIẾN M | `NULL` | `3.3/3.1` | `3.5`:0.929, `3.3`:0.815, `3.1`:0.751 | 0.1146 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.1) |
| `293` | [CHÀO TÂN USEC 2026 - CHỈ CÒN 3 NGÀY ĐĂNG KÝ GIẢI ĐẤU VALORA | `NULL` | `3.3/3.5` | `3.3`:0.990, `3.5`:0.573, `3.2`:0.450 | 0.4172 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.5); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `299` | CHƯƠNG TRÌNH ĐIỂM TIN THỜI SỰ NỔI BẬT QUÝ 1 - NĂM 2026 | `NULL` | `3.3/2.3` | `3.3`:0.702, `2.3`:0.500, `3.8`:0.182 | 0.2022 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=2.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `303` | KÝ TÚC XÁ ĐHQG-HCM SÔI NỔI CÁC HOẠT ĐỘNG HƯỞNG ỨNG GIỜ TRÁI | `NULL` | `3.3/4.3` | `3.3`:0.914, `4.3`:0.582, `4.5`:0.443 | 0.3313 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=4.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `305` | CUỘC THI TÌM HIỂU VĂN HÓA QUỐC TẾ "CULTURAL QUINTESSENCE 5 - | `NULL` | `3.5/3.1` | `3.5`:0.847, `3.1`:0.696, `1.6`:0.543 | 0.1509 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `307` | [SINH HOẠT CHỦ ĐIỂM LẦN 02: “CHỈ CÓ MỘT TRÁI ĐẤT”] | `NULL` | `1.9/3.5` | `3.5`:0.999, `1.9`:0.630, `3.3`:0.406 | 0.3697 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `308` | [WORKSHOP 3T: THẤU HIỂU – TÔN TRỌNG – TƯƠNG TRỢ] | `1.9` | `3.5/3.5` | `3.5`:1.000, `1.9`:0.973, `1.6`:0.374 | 0.0269 | Không | narrow_stage1_group_margin (group_margin=0.0012 < 0.05); narrow_stage2_criterion_margin (criterion_margin=0.0269 < 0.08) |
| `311` | Cuộc thi Giới thiệu Sách / “Beyond The Pages” | `NULL` | `1.9/1.6` | `1.6`:0.833, `1.9`:0.775, `3.3`:0.583 | 0.0579 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0579 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=1.6) |
| `313` | Online Quiz “Southeast Asian Culture” | `1.9` | `3.5/2.3` | `3.5`:0.962, `2.3`:0.562, `3.1`:0.219 | 0.4001 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=2.3) |
| `316` | [HTTT] - 🎤🎤 WORKSHOP: “SPEAK UP: Nói Đúng - Nói Trúng” | `NULL` | `1.9/3.8` | `1.9`:0.961, `3.5`:0.907, `3.8`:0.500 | 0.0538 | Có (`1.9->1.9`) | narrow_stage2_criterion_margin (criterion_margin=0.0538 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=3.8); criterion_1_9_catch_all_guard (Q23: narrow margin=0.0538 against candidate 3.5; verify academic/career scope vs movement activity) |
| `321` | [HTTT]☘️ [ĐĂNG KÝ THAM GIA] CUỘC THI TRỰC TUYẾN "CULTURAL CO | `1.9` | `3.5/1.6` | `3.5`:0.823, `1.9`:0.504, `1.6`:0.500 | 0.3181 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=1.6) |
| `323` | GIẢI VIỆT DÃ HỌC SINH, SINH VIÊN TP.HCM MỞ RỘNG NĂM 2026 | `NULL` | `3.3/3.2` | `3.3`:0.857, `3.2`:0.583, `3.5`:0.518 | 0.2744 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `330` | [CUỘC THI VIDEO] DẤU ẤN NGƯỜI THẦY – LƯU GIỮ KHOẢNH KHẮC, KH | `1.9` | `1.9/3.3` | `3.3`:0.750, `1.9`:0.650, `3.8`:0.508 | 0.1002 | Không | branch_disagreement (sample_top1=1.9, rubric_top1=3.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `333` | [LOVE AND EARTH SEASON 2] 🌏🌏🌏 | `3.5` | `3.5/3.8` | `3.5`:0.849, `3.8`:0.584, `3.3`:0.417 | 0.2658 | Không | narrow_stage1_group_margin (group_margin=0.0094 < 0.05); branch_disagreement (sample_top1=3.5, rubric_top1=3.8) |
| `334` | CUỘC THI TÌM HIỂU VĂN HÓA ĐÔNG NAM Á – TOGETHER ASEAN | `3.5` | `3.5/1.6` | `1.6`:0.796, `3.5`:0.792, `3.1`:0.472 | 0.0034 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0034 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=1.6) |
| `335` | SƠ ĐỒ NGÀY HỘI TRẠM SỐNG KHỎE 360° – CÙNG KHOA HỌC TỰ NHIÊN | `3.5` | `3.5/4.2` | `3.5`:0.729, `4.2`:0.675, `4.5`:0.670 | 0.0543 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0543 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=4.2) |
| `338` | Phòng Công tác Sinh viên - Tuyển thành viên đội tuyển trường | `NULL` | `3.3/3.2` | `3.3`:0.985, `3.2`:0.583, `2.3`:0.464 | 0.4023 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `344` | Workshop DEBUG YOUR EYES – NÂNG CẤP "HỆ THỊ GIÁC" | `1.9` | `3.5/1.9` | `3.5`:0.993, `1.9`:0.802, `1.6`:0.317 | 0.1913 | Có (`3.5->3.5`) | branch_disagreement (sample_top1=3.5, rubric_top1=1.9) |
| `347` | [CHI ĐOÀN 24CNS1] CUỘC THI VĂN HÓA ĐỌC MÙA IV – NĂM 2025 | `NULL` | `3.3/3.5` | `3.5`:0.998, `3.3`:0.937, `4.3`:0.778 | 0.0615 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0615 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.5) |
| `351` | BƯỚC CHÂN YÊU THƯƠNG ✨ - TUYỂN CỘNG TÁC VIÊN TÌNH NGUYỆN | `NULL` | `4.5/4.3` | `4.3`:0.942, `4.5`:0.741, `3.3`:0.226 | 0.2010 | Có (`4.3->4.3`) | branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `352` | THÔNG BÁO TỔ CHỨC TUẦN SINH HOẠT CÔNG DÂN – SINH VIÊN ĐẦU KH | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.594, `2.3`:0.377 | 0.4059 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `353` | CÁ VOI VƯỢT VŨ MÔN 🐋 - DECODE THE FINALS | `NULL` | `3.3/1.9` | `1.9`:0.834, `3.3`:0.703, `1.6`:0.338 | 0.1310 | Không | narrow_stage1_group_margin (group_margin=0.0091 < 0.05); branch_disagreement (sample_top1=3.3, rubric_top1=1.9) |
| `355` | ẤM ÁP MÙA ĐÔNG 🌹 - TUYỂN TÌNH NGUYỆN VIÊN | `NULL` | `4.5/4.3` | `4.3`:1.000, `4.5`:0.691, `3.5`:0.316 | 0.3086 | Không | branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `359` | [HTTCBVI] HÀNH TRÌNH THEO CHÂN BÁC MÙA VI – NĂM 2026: CUỘC T | `NULL` | `3.5/2.3` | `3.1`:0.687, `3.5`:0.676, `2.3`:0.625 | 0.0118 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0118 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=2.3); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `370` | [TỔNG KẾT HỘI NGHỊ MỞ RỘNG ĐỘI CÔNG TÁC XÃ HỘI TRƯỜNG ĐẠI HỌ | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.609, `3.8`:0.446 | 0.3911 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `376` | TUYỂN QUÂN FESTIVAL 2027 – SÂN KHẤU ÂM NHẠC ĐANG CHỜ BẠN! 🎶 | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.452, `1.6`:0.360 | 0.5477 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `381` | Tuổi trẻ Trường Đại học Khoa học tự nhiên - Cuộc thi trực tu | `NULL` | `3.5/3.1` | `3.1`:0.714, `3.5`:0.554, `2.3`:0.383 | 0.1599 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `382` | [THAM QUAN THƯ VIỆN] MỞ ĐĂNG KÝ THAM QUAN THƯ VIỆN CHUYẾN SỐ | `NULL` | `3.8/2.3` | `3.8`:0.927, `2.3`:0.832, `3.3`:0.726 | 0.0947 | Không | branch_disagreement (sample_top1=3.8, rubric_top1=2.3) |
| `383` | [SINH VIÊN KHỎE ĐỢT 1] - Sinh viên khỏe đợt 1 năm 2026 - 202 | `NULL` | `3.3/3.2` | `3.3`:0.832, `3.2`:0.666, `2.3`:0.378 | 0.1656 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `386` | HỒI ỨC CHIẾN SỰ- GHI SỬ CÔNG ƠN | `NULL` | `3.5/3.3` | `3.5`:0.809, `3.3`:0.749, `3.1`:0.569 | 0.0602 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0602 < 0.08); branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `387` | Đoàn Khoa - Liên Chi Hội Khoa Toán - Tin học HCMUS - Giải bó | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.523, `3.5`:0.374 | 0.4765 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `388` | BEE Club - Tuyển quân Chiến dịch Xuân Tình Nguyện 2027 | `4.3` | `4.3/3.3` | `4.3`:0.977, `3.3`:0.699, `4.5`:0.669 | 0.2784 | Không | branch_disagreement (sample_top1=4.3, rubric_top1=3.3) |
| `391` | Đoàn Khoa & Liên Chi Hội Khoa Sinh học - Công nghệ Sinh học | `NULL` | `4.5/4.3` | `4.3`:0.963, `4.5`:0.786, `3.3`:0.539 | 0.1771 | Có (`4.3->4.3`) | branch_disagreement (sample_top1=4.5, rubric_top1=4.3) |
| `394` | Đoàn khoa - Liên Chi Hội khoa Hóa học ĐH.KHTN - Sát hạch thể | `NULL` | `4.3/3.2` | `3.3`:0.637, `3.2`:0.625, `4.3`:0.623 | 0.0120 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0120 < 0.08); branch_disagreement (sample_top1=4.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `399` | [HỘI NGHỊ MỞ RỘNG CÂU LẠC BỘ SÁCH NHIỆM KỲ 2025 - 2027] RA M | `3.5` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.823, `1.9`:0.481 | 0.1770 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `400` | Đoàn - Hội Khoa Điện tử - Viễn thông - Nộp hồ sơ xét trao da | `4.3` | `3.3/3.2` | `3.3`:0.911, `3.5`:0.568, `3.2`:0.500 | 0.3436 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `401` | [HTTT] ĐẤU TRƯỜNG VINH QUANG 2026 | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.766, `3.1`:0.384 | 0.2340 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `402` | TFT USEC SERIES I x CHONCC | `NULL` | `3.5/1.6` | `1.6`:0.999, `3.5`:0.821, `3.3`:0.572 | 0.1784 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=1.6) |
| `405` | Đoàn khoa - Liên chi Hội Khoa Môi trường - Chuỗi hoạt động H | `NULL` | `3.3/3.2` | `3.3`:0.822, `3.5`:0.658, `3.2`:0.500 | 0.1640 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `410` | Đoàn - Hội Khoa Điện tử - Viễn thông - Tuyển quân Chiến sĩ X | `4.3` | `4.5/3.3` | `4.3`:0.832, `4.5`:0.819, `3.3`:0.601 | 0.0132 | Có (`4.5->4.3`) | narrow_stage2_criterion_margin (criterion_margin=0.0132 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=3.3) |
| `411` | Đoàn khoa × Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật - Lễ | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.9`:0.481, `3.2`:0.312 | 0.5192 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `412` | [SINH VIÊN KHỎE ĐỢT 1] - HẸN GẶP BẠN TẠI CƠ SỞ PHƯỜNG CHỢ QU | `NULL` | `3.3/3.2` | `3.3`:0.870, `3.2`:0.666, `2.3`:0.422 | 0.2041 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `413` | Đoàn khoa - Liên chi Hội CNTT KHTN - Khảo sát chiến sĩ Xuân | `4.3` | `4.5/2.3` | `2.3`:0.874, `4.5`:0.687, `4.3`:0.595 | 0.1864 | Không | narrow_stage1_group_margin (group_margin=0.0419 < 0.05); branch_disagreement (sample_top1=4.5, rubric_top1=2.3) |
| `414` | Liên hoan văn nghệ - Ngày hội Tiếp bước truyền thống học sin | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.328, `3.2`:0.323 | 0.6717 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `415` | Nhà Văn hóa Sinh viên TP. Hồ Chí Minh - Liên hoan Câu lạc bộ | `NULL` | `3.3/3.5` | `3.5`:0.875, `3.3`:0.810, `3.8`:0.399 | 0.0647 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0647 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.5) |
| `416` | CHƯƠNG TRÌNH HỌC BỔNG SAU ĐẠI HỌC NĂM 2026 DO TẬP ĐOÀN CT GR | `NULL` | `3.3/3.5` | `3.3`:0.958, `3.5`:0.500, `1.9`:0.484 | 0.4580 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.5); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `418` | Tuổi trẻ Trường Đại học Khoa học tự nhiên - Tuyển chiến sĩ X | `NULL` | `4.5/3.3` | `4.3`:0.914, `3.3`:0.874, `4.5`:0.861 | 0.0399 | Có (`4.5->4.3`) | narrow_stage2_criterion_margin (criterion_margin=0.0399 < 0.08); branch_disagreement (sample_top1=4.5, rubric_top1=3.3) |
| `419` | Liên hoan Tiểu phẩm tuyên truyền học sinh, sinh viên năm 202 | `NULL` | `3.3/3.3` | `3.3`:1.000, `1.6`:0.368, `3.1`:0.348 | 0.6324 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `420` | FIT HCMUS Kênh Hoạt động - Nộp hồ sơ xét chọn danh hiệu Than | `NULL` | `3.5/3.2` | `3.5`:0.740, `3.3`:0.581, `3.1`:0.549 | 0.1587 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.2) |
| `421` | HCMUS ACTIVE YOUTH 2026 - Giải bóng chuyền sinh viên | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.590, `3.1`:0.429 | 0.4097 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `422` | [MUSIC HOUSE #06 – LIFE GOES ON] / CASTING VOCAL | `NULL` | `3.3/2.3` | `3.3`:0.819, `2.3`:0.601, `3.8`:0.505 | 0.2181 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=2.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `424` | Nhà Văn hóa Sinh viên TP. Hồ Chí Minh - Hội thi Kéo co | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.5`:0.483, `3.2`:0.463 | 0.5171 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `426` | Chương trình sân khấu văn học, lịch sử Việt Nam - Vở "Thành | `NULL` | `3.5/3.3` | `3.5`:0.833, `3.3`:0.599, `1.9`:0.527 | 0.2338 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.3) |
| `427` | Liên chi Hội Khoa Sinh học - Công nghệ Sinh học - Sinh viên | `NULL` | `3.3/3.2` | `3.2`:0.873, `3.3`:0.781, `3.5`:0.651 | 0.0917 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2) |
| `428` | [HTTCBVI] HÀNH TRÌNH THEO CHÂN BÁC MÙA VI – NĂM 2026: CHÍNH | `NULL` | `3.3/3.1` | `3.1`:0.750, `3.3`:0.693, `1.6`:0.362 | 0.0565 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0565 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.1) |
| `430` | XTN27 / TUYỂN QUÂN CHIẾN DỊCH XUÂN TÌNH NGUYỆN KHOA HÓA HỌC | `NULL` | `4.3/3.3` | `4.3`:0.997, `4.5`:0.797, `3.3`:0.748 | 0.1993 | Có (`4.3->4.3`) | branch_disagreement (sample_top1=4.3, rubric_top1=3.3) |
| `437` | MICUS - Workshop “FOCUS - TẬP TRUNG HAY MÔNG LUNG” | `NULL` | `1.9/3.5` | `3.5`:1.028, `1.9`:0.824, `3.8`:0.284 | 0.2041 | Có (`3.5->3.5`) | branch_disagreement (sample_top1=1.9, rubric_top1=3.5) |
| `440` | Đoàn khoa x Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật - Hoạ | `NULL` | `3.3/4.5` | `4.5`:0.876, `3.3`:0.781, `4.3`:0.514 | 0.0958 | Không | narrow_stage1_group_margin (group_margin=0.0043 < 0.05); branch_disagreement (sample_top1=3.3, rubric_top1=4.5) |
| `441` | Đoàn khoa × Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật, ĐH K | `NULL` | `3.3/1.9` | `1.9`:0.874, `3.3`:0.846, `3.8`:0.421 | 0.0283 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0283 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=1.9); criterion_1_9_catch_all_guard (Q23: narrow margin=0.0283 against candidate 3.3; verify academic/career scope vs movement activity) |
| `442` | Đoàn khoa × Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật - Giả | `NULL` | `3.3/3.3` | `3.3`:1.000, `3.2`:0.391, `1.6`:0.298 | 0.6092 | Không | criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `443` | Đoàn khoa - Liên chi Hội CNTT KHTN - Sinh viên khoẻ đợt 1 | `NULL` | `3.3/3.2` | `3.3`:0.833, `3.2`:0.800, `3.5`:0.396 | 0.0331 | Không | narrow_stage2_criterion_margin (criterion_margin=0.0331 < 0.08); branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `444` | Đoàn Khoa - Liên Chi Hội Khoa Toán - Tin học HCMUS - Nộp hồ | `NULL` | `3.3/3.2` | `3.3`:0.914, `3.2`:0.748, `3.1`:0.741 | 0.1665 | Không | branch_disagreement (sample_top1=3.3, rubric_top1=3.2); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
| `448` | Câu lạc bộ Sách Trường Đại học Khoa học tự nhiên - Tuyển thà | `1.9` | `1.9/1.6` | `1.9`:0.980, `3.3`:0.778, `3.8`:0.613 | 0.2018 | Không | narrow_stage1_group_margin (group_margin=0.0198 < 0.05); branch_disagreement (sample_top1=1.9, rubric_top1=1.6) |
| `450` | Hành trình theo chân Bác mùa VI - MyAloha Bảng A, Đợt 2 | `NULL` | `3.5/3.1` | `3.5`:0.762, `3.1`:0.665, `2.3`:0.203 | 0.0966 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=3.1); unresolved_rubric_boundary_3_1_vs_3_5 (Q10: requires human confirmation of competition level/scope) |
| `451` | Chi Hội 26KDL1 - Hoạt động Sinh viên Khỏe | `NULL` | `1.9/3.2` | `3.5`:0.686, `3.2`:0.625, `1.9`:0.566 | 0.0614 | Có (`3.5->3.5`) | narrow_stage2_criterion_margin (criterion_margin=0.0614 < 0.08); branch_disagreement (sample_top1=1.9, rubric_top1=3.2) |
| `453` | [XTN2027] ĐỘI HÌNH CLB SINH VIÊN 5 TỐT / GIEO NẮNG XUÂN | `4.3` | `4.3/3.3` | `4.3`:0.851, `3.3`:0.700, `4.5`:0.539 | 0.1510 | Không | branch_disagreement (sample_top1=4.3, rubric_top1=3.3) |
| `454` | Đoàn Khoa & Liên Chi Hội Khoa Sinh học - Công nghệ Sinh học | `NULL` | `4.5/3.5` | `4.5`:0.892, `4.3`:0.710, `3.3`:0.601 | 0.1824 | Không | branch_disagreement (sample_top1=4.5, rubric_top1=3.5) |
| `455` | TFT VÔ ĐỊCH QUỐC GIA – VÒNG LOẠI HCMUS | `NULL` | `3.5/1.6` | `3.5`:0.975, `3.1`:0.704, `3.3`:0.681 | 0.2715 | Không | branch_disagreement (sample_top1=3.5, rubric_top1=1.6) |
| `456` | [XTN2027] – CHÍNH THỨC TUYỂN CHIẾN SĨ CHO CÁC ĐỘI HÌNH | `4.3` | `4.3/3.3` | `4.3`:0.857, `3.3`:0.700, `4.5`:0.517 | 0.1572 | Không | branch_disagreement (sample_top1=4.3, rubric_top1=3.3) |
| `458` | Đoàn khoa - Liên chi Hội Khoa Môi trường - Chiến dịch Xuân t | `NULL` | `4.5/3.3` | `3.3`:0.999, `4.5`:0.849, `4.3`:0.746 | 0.1509 | Không | branch_disagreement (sample_top1=4.5, rubric_top1=3.3); criterion_3_3_missing_explicit_mobilization_cue (3.3 requires explicit 'huy động lực lượng / huy động sinh viên' signal, not just a similar event type) |
