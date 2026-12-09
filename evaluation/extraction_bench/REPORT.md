# Extraction Benchmark Report

- **Generated at:** `2026-12-09T17:20:34+07:00`
- **Dataset:** `evaluation\datasets\dev_001_100.json` (100 items)
- **Mode:** `llm` | **Runtime:** `266132.6 ms`

## Metrics Summary

| Metric | Value |
| :--- | ---: |
| **Binary Precision (`is_event`)** | 100.0% |
| **Binary Recall (`is_event`)** | 79.7% |
| **Binary F1 (`is_event`)** | 88.7% |
| **False-Positive Rate (FPR)** | 0.0% |
| **4-Class Accuracy** | 87.0% (87/100) |
| **Confusion (`TP / FP / FN / TN`)** | `47 / 0 / 12 / 41` |

## Anomaly Flags Observed

| Anomaly Flag | Count |
| :--- | ---: |
| `false_AI_topic` | 1 |

## Field Completeness (Predicted Events)

| Field | Populated % |
| :--- | ---: |
| `title` | 100.0% |
| `description` | 100.0% |
| `event_start_datetime` | 93.6% |
| `reg_start_datetime` | 55.3% |
| `reg_end_datetime` | 95.7% |
| `location` | 87.2% |
| `coordinate` | 70.2% |
| `registration_url` | 87.2% |
| `fee` | 27.7% |
| `award` | 36.2% |
| `topic` | 100.0% |
| `format` | 100.0% |

## Per-Item Results

| ID | GT Class | Pred Class | Action | Title | Coordinate | Anomalies |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `sample_001` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [THI THỬ TOEIC – VƯƠN TẦM HỘI NHẬP] | `10.875809,106.799178` | `-` |
| `sample_002` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Chi hội 25KDL1 & Chi hội 25TTH3 - [ TRAO YÊU THƯƠNG - ĐỔI HẠNH PHÚC ] | `-` | `-` |
| `sample_003` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | sab.ctda - Tuyển cộng tác viên tình nguyện Bước Chân Yêu Thương | `-` | `-` |
| `sample_004` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [NGÀY HỘI TRI ÂN VÀ KẾT NỐI NĂM 2026] | `10.762622,106.682172` | `-` |
| `sample_005` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | NÉT SON – Workshop Văn hóa truyền thống | `10.762622,106.682172` | `-` |
| `sample_006` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | GREEN DAY LẦN THỨ IX NĂM 2026 | `10.875809,106.799178` | `-` |
| `sample_007` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | FIT@HCMUS Summer School on Intelligent Agents and Agentic AI | `10.762622,106.682172` | `-` |
| `sample_008` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Seminar on Legal AI Beyond the Demo: Building systems that work in practice | `10.762622,106.682172` | `-` |
| `sample_009` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ | `-` | `-` |
| `sample_010` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [ITogether] - MỞ LINK ĐĂNG KÝ | `10.875809,106.799178` | `-` |
| `sample_011` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [BUILD ON STELLAR] — FROM ZERO TO YOUR FIRST WEB3 APP | `10.762622,106.682172` | `false_AI_topic` |
| `sample_012` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [GALA CHUNG KẾT SCHALLENGE 2026 - SẴN SÀNG BÙNG NỔ CHẶNG ĐUA CUỐI CÙNG] | `10.871343,106.778523` | `-` |
| `sample_013` | `new_or_active_event` | `event_update` (MISMATCH) | `created` | [HNNN 2026] - NHẮC NHỞ DIỄN RA THI THỬ TOEIC CƠ SỞ PHƯỜNG CHỢ QUÁN | `10.762622,106.682172` | `-` |
| `sample_014` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_015` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Coding Challenge 2026 - Vòng Online 1 | `-` | `-` |
| `sample_016` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | DoanHoiHCMUS - Kỳ thi TOEIC | `10.762622,106.682172` | `-` |
| `sample_017` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | USCC - Teacher Appreciation Tournament 2026 | `-` | `-` |
| `sample_018` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | DoanHoiHCMUS - Tọa đàm “Tuổi trẻ ĐHQG-HCM nhận diện ‘dấu hiệu đỏ’ trước bắt cóc và buôn bán người trực tuyến” | `10.875809,106.799178` | `-` |
| `sample_019` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_020` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Hội thi “Tầm nhìn xuyên thế kỷ” lần thứ 13 - Bảng cá nhân | `-` | `-` |
| `sample_021` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | DoanHoiHCMUS - Chiến dịch 10 ngày Sống xanh cùng HCMUS | `10.875809,106.799178` | `-` |
| `sample_022` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [CHƯƠNG TRÌNH TRANG BỊ KỸ NĂNG THỜI ĐẠI SỐ "ỨNG DỤNG CÔNG NGHỆ - LÀM CHỦ TƯƠNG LAI" NĂM 2026 / MSI TECH DAY 2026] | `-` | `-` |
| `sample_023` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Khoa Công nghệ thông tin - Hội thảo Xây dựng CV nổi bật và chinh phục phỏng vấn kỹ thuật | `10.762622,106.682172` | `-` |
| `sample_024` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [CUỘC THI ẢNH TRI ÂN THẦY CÔ NHÂN NGÀY 20/11] - Chạm khung ký ức | `-` | `-` |
| `sample_025` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_026` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_027` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_028` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [WORKSHOP] TRẢI NGHIỆM NGHỆ THUẬT LÀM HOA LÁ DỪA – LAN TỎA NÉT ĐẸP VĂN HÓA VIỆT NAM | `10.762622,106.682172` | `-` |
| `sample_029` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_030` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_031` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham gia Seminar Facility Location Games, from Origin to Recent Development | `10.762622,106.682172` | `-` |
| `sample_032` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_033` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_034` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Buổi giới thiệu về các chương trình học bổng trường Đại học Quốc gia Seoul (Hàn Quốc) dành cho Sinh viên Việt Nam | `10.762622,106.682172` | `-` |
| `sample_035` | `new_or_active_event` | `new_or_active_event` (OK) | `duplicate` | Khoa Công nghệ thông tin - Hội thảo Xây dựng CV nổi bật và chinh phục phỏng vấn kỹ thuật | `10.762622,106.682172` | `-` |
| `sample_036` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_037` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Khoa CNTT - Tham quan công ty Saritasa Việt Nam | `-` | `-` |
| `sample_038` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_039` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_040` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_041` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP “GẤP HOA SẮC THẮM, GỬI GẮM TRI ÂN” | `10.762622,106.682172` | `-` |
| `sample_042` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_043` | `new_or_active_event` | `new_or_active_event` (OK) | `updated` | DoanHoiHCMUS - Chiến dịch 10 ngày Sống xanh cùng HCMUS | `10.875809,106.799178` | `-` |
| `sample_044` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_045` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_046` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_047` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_048` | `new_or_active_event` | `new_or_active_event` (OK) | `duplicate` | [BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ | `-` | `-` |
| `sample_049` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_050` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | UIT English Contest 2026 – Future-Ready Humans: AI Gets Smarter. We Get Better. | `-` | `-` |
| `sample_051` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_052` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Sắc Màu Quân Ngũ | `-` | `-` |
| `sample_053` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Khoa Công nghệ thông tin - Hành trang tân sinh viên khóa tuyển 2026 | `10.762622,106.682172` | `-` |
| `sample_054` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_055` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_056` | `new_or_active_event` | `new_or_active_event` (OK) | `updated` | DoanHoiHCMUS - Chiến dịch 10 ngày Sống xanh cùng HCMUS | `10.875809,106.799178` | `-` |
| `sample_057` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Seminar The Composer’s Dilemma: Between Familiarity and Novelty | `10.762622,106.682172` | `-` |
| `sample_058` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_059` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_060` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_061` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | TALKSHOW “INNOVATE YOUR FUTURE” | `10.762622,106.682172` | `-` |
| `sample_062` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | CHƯƠNG TRÌNH SỐNG XANH CÙNG HCMUS - Chiến dịch 10 ngày Sống xanh cùng HCMUS | `10.875809,106.799178` | `-` |
| `sample_063` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_064` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_065` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_066` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_067` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_068` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_069` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_070` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_071` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [MỞ ĐƠN ĐĂNG KÝ LỚP PHƯƠNG PHÁP NGHIÊN CỨU KHOA HỌC 2026] | `10.762622,106.682172` | `-` |
| `sample_072` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_073` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 | `10.762622,106.682172` | `-` |
| `sample_074` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | MTM26 / EXCLUSIVE TRAINING: SEE THE BIGGER PICTURE – SYSTEMS THINKING & STAKEHOLDER MANAGEMENT | `-` | `-` |
| `sample_075` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Bio-Ambassadors Club - Workshop Hòa Vị | `10.762622,106.682172` | `-` |
| `sample_076` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_077` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_078` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_079` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_080` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_081` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_082` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_083` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP QUẢN LÝ CUỘC SỐNG HIỆU QUẢ | `10.762622,106.682172` | `-` |
| `sample_084` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_085` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_086` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | [WORKSHOP: VIẾT VÀ CHẤM ĐIỂM CV - BỨC PHÁ HỒ SƠ, CHINH PHỤC NHÀ TUYỂN DỤNG] | `10.762622,106.682172` | `-` |
| `sample_087` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_088` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Trường Đại học Khoa học tự nhiên - Hội nghị Khoa học lần thứ XV | `10.762622,106.682172` | `-` |
| `sample_089` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | FIT.HCMUS - Seminar Human-AI Hybrid System in Algorithmic Trading | `10.762622,106.682172` | `-` |
| `sample_090` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | FIT.HCMUS - Buổi giới thiệu chương trình PhD và hoạt động nghiên cứu NTU | `10.762622,106.682172` | `-` |
| `sample_091` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_092` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_093` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_094` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_095` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_096` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_097` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_098` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_099` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_100` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Cuộc thi Ý tưởng Khởi nghiệp Sinh viên - InnoStar 2026 | `-` | `-` |
