# Extraction Benchmark Report

- **Generated at:** `2026-12-01T12:23:55+07:00`
- **Dataset:** `evaluation/datasets/dev_001_100.json` (100 items)
- **Mode:** `heuristic` | **Runtime:** `857.5 ms`

## Metrics Summary

| Metric | Value |
| :--- | ---: |
| **Binary Precision (`is_event`)** | 95.1% |
| **Binary Recall (`is_event`)** | 98.3% |
| **Binary F1 (`is_event`)** | 96.7% |
| **False-Positive Rate (FPR)** | 7.3% |
| **4-Class Accuracy** | 96.0% (96/100) |
| **Confusion (`TP / FP / FN / TN`)** | `58 / 3 / 1 / 38` |

## Anomaly Flags Observed

| Anomaly Flag | Count |
| :--- | ---: |
| `false_AI_topic` | 3 |

## Field Completeness (Predicted Events)

| Field | Populated % |
| :--- | ---: |
| `title` | 100.0% |
| `description` | 100.0% |
| `event_start_datetime` | 100.0% |
| `reg_start_datetime` | 37.7% |
| `reg_end_datetime` | 93.4% |
| `location` | 80.3% |
| `coordinate` | 62.3% |
| `registration_url` | 85.2% |
| `fee` | 14.8% |
| `award` | 16.4% |
| `topic` | 83.6% |
| `format` | 100.0% |

## Per-Item Results

| ID | GT Class | Pred Class | Action | Title | Coordinate | Anomalies |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `sample_001` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | THI THỬ TOEIC – VƯƠN TẦM HỘI NHẬP] 🌏 | `10.875809,106.799178` | `-` |
| `sample_002` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | MỞ ĐƠN ĐĂNG KÝ THAM GIA - [ TRAO YÊU THƯƠNG - ĐỔI HẠNH PHÚC ] 🌸 | `-` | `-` |
| `sample_003` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | BƯỚC CHÂN YÊU THƯƠNG ✨ - TUYỂN CỘNG TÁC VIÊN TÌNH NGUYỆN | `-` | `-` |
| `sample_004` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | NGÀY HỘI TRI ÂN VÀ KẾT NỐI NĂM 2026] 🌟🔥TỰ HÀO 85 NĂM DẤU ẤN VẬT LÝ – VẸN TRÒN NGHĨA TÌNH TRI ÂN | `10.762622,106.682172` | `-` |
| `sample_005` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | NÉT SON – CHẠM NÉT TRUYỀN THỐNG, TÔ ĐẬM SẮC VIỆT 🇻🇳 | `10.762622,106.682172` | `-` |
| `sample_006` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | GREEN DAY LẦN THỨ IX NĂM 2026] – VÌ MỘT TƯƠNG LAI LUÔN XANH 🌿 | `10.875809,106.799178` | `-` |
| `sample_007` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham gia Trường hè "FIT@HCMUS Summer School on Intelligent Agents and Agentic AI" năm 2026 | `10.762622,106.682172` | `-` |
| `sample_008` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham gia Seminar on Legal AI Beyond the Demo: Building systems that work in practice | `10.762622,106.682172` | `-` |
| `sample_009` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ 💥 | `-` | `-` |
| `sample_010` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | ITogether] - MỞ LINK ĐĂNG KÝ | `10.875809,106.799178` | `-` |
| `sample_011` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HỖ TRỢ TRUYỀN THÔNG] | `10.762622,106.682172` | `-` |
| `sample_012` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HỖ TRỢ TRUYỀN THÔNG] | `10.871343,106.778523` | `-` |
| `sample_013` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HNNN 2026] - NHẮC NHỞ DIỄN RA THI THỬ TOEIC CƠ SỞ PHƯỜNG CHỢ QUÁN | `10.762622,106.682172` | `-` |
| `sample_014` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | MỘT GIỌT MÁU CHO ĐI, MỘT CUỘC ĐỜI Ở LẠI] 🔴 | `10.762622,106.682172` | `-` |
| `sample_015` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | MỞ LINK ĐĂNG KÝ VÒNG ONLINE 1 - HÀNH TRÌNH HỒI SINH TÀN TÍCH 🏛️ | `-` | `-` |
| `sample_016` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Cơ hội như lá mùa thu, | `-` | `-` |
| `sample_017` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HỖ TRỢ TRUYỀN THÔNG | `-` | `-` |
| `sample_018` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | TỌA ĐÀM “TUỔI TRẺ ĐHQG-HCM NHẬN DIỆN ‘DẤU HIỆU ĐỎ’ TRƯỚC BẮT CÓC VÀ BUÔN BÁN NGƯỜI TRỰC TUYẾN” 🚨 | `-` | `-` |
| `sample_019` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | GIỚI THIỆU BÁO CÁO VIÊN / CHUYÊN ĐỀ CUỐI | `10.762622,106.682172` | `-` |
| `sample_020` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | CHÍNH THỨC MỞ HỆ THỐNG THI BẢNG CÁ NHÂN / HỘI THI “TẦM NHÌN XUYÊN THẾ KỶ” LẦN THỨ 13 - NĂM 2026 | `-` | `-` |
| `sample_021` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | CHƯƠNG TRÌNH SỐNG XANH CÙNG HCMUS - Hiểu bằng Khoa học - Sống bằng hành động 🌱 | `10.875809,106.799178` | `-` |
| `sample_022` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | CHƯƠNG TRÌNH TRANG BỊ KỸ NĂNG THỜI ĐẠI SỐ "ỨNG DỤNG CÔNG NGHỆ - LÀM CHỦ TƯƠNG LAI" NĂM 2026 / MSI TECH DAY 2026] | `-` | `-` |
| `sample_023` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham dự Hội thảo: Xây dựng CV nổi bật và chinh phục phỏng vấn kỹ thuật ngày 18/11 | `10.762622,106.682172` | `-` |
| `sample_024` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | CUỘC THI ẢNH TRI ÂN THẦY CÔ NHÂN NGÀY 20/11] 🎊 | `-` | `-` |
| `sample_025` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_026` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_027` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_028` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP] TRẢI NGHIỆM NGHỆ THUẬT LÀM HOA LÁ DỪA – LAN TỎA NÉT ĐẸP VĂN HÓA VIỆT NAM 🌿 | `10.762622,106.682172` | `-` |
| `sample_029` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_030` | `not_event` | `new_or_active_event` (MISMATCH) | `created` | ĐÓNG GÓP Ý KIẾN - HIẾN KẾ XÂY DỰNG NHÀ TRƯỜNG NĂM HỌC 2026 - 2027 | `-` | `-` |
| `sample_031` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham gia Seminar Facility Location Games, from Origin to Recent Development | `10.762622,106.682172` | `-` |
| `sample_032` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_033` | `not_event` | `new_or_active_event` (MISMATCH) | `created` | KHẢO SÁT NGUYỆN VỌNG KẾT NẠP ĐẢNG VIÊN NĂM HỌC 2026 – 2027 🇻🇳 | `-` | `-` |
| `sample_034` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham gia Buổi giới thiệu về các chương trình học bổng trường Đại học Quốc gia Seoul (Hàn Quốc) dành cho Sinh viên Việt Nam | `10.762622,106.682172` | `-` |
| `sample_035` | `new_or_active_event` | `new_or_active_event` (OK) | `duplicate` | Đăng ký tham dự Hội thảo: Xây dựng CV nổi bật và chinh phục phỏng vấn kỹ thuật ngày 18/11 | `10.762622,106.682172` | `-` |
| `sample_036` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Danh sách sinh viên tham quan VNG ngày 26/11 | `-` | `-` |
| `sample_037` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham quan công ty Saritasa Việt Nam ngày 2/12 | `-` | `-` |
| `sample_038` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_039` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_040` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_041` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP “GẤP HOA SẮC THẮM, GỬI GẮM TRI ÂN” – TỰ TAY LÀM THIỆP, GỬI TRỌN YÊU THƯƠNG 🌷 | `10.762622,106.682172` | `-` |
| `sample_042` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_043` | `new_or_active_event` | `new_or_active_event` (OK) | `updated` | CHƯƠNG TRÌNH SỐNG XANH CÙNG HCMUS - Hiểu bằng Khoa học - Sống bằng hành động 🌱 | `10.875809,106.799178` | `-` |
| `sample_044` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_045` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_046` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_047` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_048` | `new_or_active_event` | `new_or_active_event` (OK) | `duplicate` | BẢN LĨNH IT 2026] - MỞ FORM ĐĂNG KÝ 💥 | `-` | `-` |
| `sample_049` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_050` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | UIT ENGLISH CONTEST 2026 – FUTURE-READY HUMANS: AI GETS SMARTER. WE GET BETTER. | `-` | `-` |
| `sample_051` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_052` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | SẮC MÀU QUÂN NGŨ - NƠI NHỊP ĐẬP THANH XUÂN HÒA QUYỆN 🎵 | `-` | `-` |
| `sample_053` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Chương trình "Hành trang tân sinh viên khóa tuyển 2026" | `10.875120,106.800720` | `false_AI_topic` |
| `sample_054` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_055` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_056` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | CHIẾN DỊCH “10 NGÀY SỐNG XANH CÙNG HCMUS”. | `-` | `-` |
| `sample_057` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng ký tham gia Seminar The Composer’s Dilemma: Between Familiarity and Novelty | `10.762622,106.682172` | `-` |
| `sample_058` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_059` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_060` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_061` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | TALKSHOW “INNOVATE YOUR FUTURE” | `10.762622,106.682172` | `-` |
| `sample_062` | `new_or_active_event` | `new_or_active_event` (OK) | `duplicate` | CHƯƠNG TRÌNH SỐNG XANH CÙNG HCMUS - Hiểu bằng Khoa học - Sống bằng hành động 🌱 | `10.875809,106.799178` | `-` |
| `sample_063` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_064` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_065` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_066` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP KỸ NĂNG “ĐỊNH VỊ THƯƠNG HIỆU CÁ NHÂN TRÊN KHÔNG GIAN MẠNG” | `10.762622,106.682172` | `-` |
| `sample_067` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HÀNH TRÌNH ĐỒNG HÀNH VỚI SINH VIÊN TRONG HỌC TẬP | `10.762622,106.682172` | `-` |
| `sample_068` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | MỜI ĐOÀN VIÊN, SINH VIÊN THAM DỰ LỄ KHAI MẠC  & VÒNG LOẠI BẢNG ĐỘI TUYỂN HỘI THI OLYMPIC CÁC MÔN KHOA HỌC MÁC - LÊNIN, TƯ TƯỞNG HỒ CHÍ MINH "TẦM NHÌN XUYÊN THẾ KỶ" LẦN THỨ 13 - NĂM 2026 | `-` | `-` |
| `sample_069` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_070` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | THÔNG BÁO TỔ CHỨC CÁC LỚP LÝ LUẬN CHÍNH TRỊ NĂM 2026 🇻🇳 | `10.875809,106.799178` | `-` |
| `sample_071` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | MỞ ĐƠN ĐĂNG KÝ LỚP PHƯƠNG PHÁP NGHIÊN CỨU KHOA HỌC 2026] | `10.762622,106.682172` | `-` |
| `sample_072` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_073` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Đăng kí tham gia Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 | `10.762622,106.682172` | `false_AI_topic` |
| `sample_074` | `new_or_active_event` | `not_event` (MISMATCH) | `ignored` |  | `-` | `-` |
| `sample_075` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HTTT] 𝐁𝐈𝐎-𝐀𝐌𝐁𝐀𝐒𝐒𝐀𝐃𝐎𝐑𝐒 𝐂𝐋𝐔𝐁 / HÒA VỊ - KHÁM PHÁ NGHỆ THUẬT NƯỚC CHẤM VIỆT NAM | `10.762622,106.682172` | `-` |
| `sample_076` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_077` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HƯỞNG ỨNG TUẦN LỄ “VƯƠN CÁNH BỒ CÂU TRẮNG, ĐỒNG HÀNH CÙNG SINH VIÊN”] 🕊️ | `-` | `-` |
| `sample_078` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_079` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HOẠT ĐỘNG TÌNH NGUYỆN “GẮN KẾT YÊU THƯƠNG” MÙA 6 | `10.875809,106.799178` | `-` |
| `sample_080` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | HÀNH TRÌNH ĐỒNG HÀNH VỚI SINH VIÊN TRONG HỌC TẬP📚 | `10.762622,106.682172` | `-` |
| `sample_081` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | THÔNG BÁO ĐĂNG KÝ LỊCH KHÁM SỨC KHỎE ĐỊNH KỲ CHO SINH VIÊN ĐỢT 1 NĂM 2026 | `-` | `-` |
| `sample_082` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_083` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP QUẢN LÝ CUỘC SỐNG HIỆU QUẢ | `10.762622,106.682172` | `-` |
| `sample_084` | `not_event` | `new_or_active_event` (MISMATCH) | `created` | GKYT6 / GIAN HÀNG GÂY QUỸ CHO HOẠT ĐỘNG TÌNH NGUYỆN - “GẮN KẾT YÊU THƯƠNG” - LẦN 6 | `-` | `-` |
| `sample_085` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_086` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | WORKSHOP: VIẾT VÀ CHẤM ĐIỂM CV - BỨC PHÁ HỒ SƠ, CHINH PHỤC NHÀ TUYỂN DỤNG] | `10.762622,106.682172` | `-` |
| `sample_087` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_088` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Thân mời các bạn cùng dành thời gian tham dự Hội nghị Khoa học lần thứ XV của Trường Đại học Khoa học tự nhiên, ĐHQG-HCM năm 2026. Sự kiện hai năm một lần này là một cuộc gặp gỡ quan trọng của các nhà khoa học, giảng viên và sinh viên để trình bày, thảo luận và trao đổi những kết quả nghiên cứu mới | `10.762622,106.682172` | `-` |
| `sample_089` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | FIT.HCMUS thân mời các bạn tham gia Seminar “Human-AI Hybrid System in Algorithmic Trading: Introduction and Bachelor Thesis Topics” do TS. Lê Trung Hoàng (host), Anh Nguyễn An Dân và Anh Tạ Quang Khôi (đơn vị Algotrade) trình bày với thông tin như sau | `10.762622,106.682172` | `-` |
| `sample_090` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | FIT.HCMUS thân mời các bạn tham gia  Buổi giới thiệu về các chương trình PhD và hoạt động nghiên cứu của Nanyang Technological University (NTU), Singapore do Đoàn Giáo sư của NTU trình bày với thông tin như sau | `10.762622,106.682172` | `-` |
| `sample_091` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | FIT.HCMUS thân mời các bạn tham gia Mini-course “Introduction to Multiagent Learning” do GS. Trần Thanh Long từ Trường Đại học Warwick (Vương quốc Anh) trình bày, với thông tin như sau | `10.762622,106.682172` | `false_AI_topic` |
| `sample_092` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_093` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_094` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_095` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_096` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_097` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_098` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_099` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `sample_100` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Cuộc thi Ý tưởng Khởi nghiệp Sinh viên - InnoStar 2026 | `-` | `-` |
