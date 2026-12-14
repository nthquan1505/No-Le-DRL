# Improved DRL Rubric Specification (`khtn-drl-rubric-v3.1-improved-leakage-safe`)

- **Generated (UTC):** `2026-12-12 18:16:56 UTC`
- **Base Regulation:** `res/drl2025.pdf` (`QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020`, `official_legal_status: expired`, `accepted_for_mvp`).
- **Leakage Rule:** Built strictly from authoritative policy text + verified Development Pool patterns (`train_manifest.csv`, `dev_manifest.csv`, `cohort2_dev_cv_manifest.csv`). Zero Locked Test data used.
- **Rule Separation:** Activity-to-criterion classification ONLY. Participation verification, student role credits (`1.7, 3.14, 4.4`), and scoring caps remain separated downstream.

## Coverage Summary Across 18 `event_matchable: true` + 3 Unresolved (`null`) Criteria

| Criterion | Matchable | Pos Anchors | Dev Families | Archetypes | Boundary Ex | Exclusion Ex | Coverage Judgment |
|---|---|---:|---:|---:|---:|---:|---|
| `1.5` | `True` | 3 | 2 | 1 | 0 | 0 | SPARSE_COVERAGE (<= 3 Dev families; provisional) |
| `1.6` | `True` | 11 | 8 | 2 | 1 | 0 | WELL_COVERED (Crawled + Policy + Official Dev) |
| `1.9` | `True` | 11 | 8 | 3 | 1 | 1 | WELL_COVERED (Crawled + Policy + Official Dev) |
| `2.2` | `True` | 2 | 1 | 0 | 0 | 0 | SPARSE_COVERAGE (<= 3 Dev families; provisional) |
| `2.3` | `True` | 7 | 6 | 1 | 0 | 0 | MODERATELY_COVERED (Supported primarily via Official Dev titles; sparse crawled posts) |
| `3.1` | `True` | 11 | 8 | 2 | 1 | 0 | WELL_COVERED (Crawled + Policy + Official Dev) |
| `3.2` | `True` | 9 | 8 | 1 | 0 | 0 | MODERATELY_COVERED (Supported primarily via Official Dev titles; sparse crawled posts) |
| `3.3` | `True` | 9 | 8 | 1 | 0 | 0 | MODERATELY_COVERED (Supported primarily via Official Dev titles; sparse crawled posts) |
| `3.5` | `True` | 11 | 8 | 2 | 1 | 1 | WELL_COVERED (Crawled + Policy + Official Dev) |
| `3.6` | `None` | 0 | 0 | 0 | 0 | 0 | UNRESOLVED_NULL_MATCHABILITY (Requires CTSV confirmation) |
| `3.8` | `True` | 8 | 7 | 0 | 0 | 0 | MODERATELY_COVERED (Supported primarily via Official Dev titles; sparse crawled posts) |
| `3.9` | `True` | 1 | 0 | 0 | 0 | 0 | ZERO_EMPIRICAL_SAMPLES (Policy definition only; 3.9/3.10 require CTSV examples) |
| `3.10` | `True` | 1 | 0 | 0 | 0 | 0 | ZERO_EMPIRICAL_SAMPLES (Policy definition only; 3.9/3.10 require CTSV examples) |
| `3.11` | `None` | 0 | 0 | 0 | 0 | 0 | UNRESOLVED_NULL_MATCHABILITY (Requires CTSV confirmation) |
| `3.12` | `True` | 9 | 8 | 0 | 0 | 0 | MODERATELY_COVERED (Supported primarily via Official Dev titles; sparse crawled posts) |
| `3.13` | `True` | 2 | 1 | 0 | 0 | 0 | SPARSE_COVERAGE (<= 3 Dev families; provisional) |
| `4.2` | `True` | 4 | 3 | 0 | 0 | 0 | SPARSE_COVERAGE (<= 3 Dev families; provisional) |
| `4.3` | `True` | 11 | 8 | 1 | 1 | 1 | WELL_COVERED (Crawled + Policy + Official Dev) |
| `4.5` | `True` | 10 | 8 | 1 | 1 | 0 | WELL_COVERED (Crawled + Policy + Official Dev) |
| `4.6` | `True` | 2 | 1 | 0 | 0 | 0 | SPARSE_COVERAGE (<= 3 Dev families; provisional) |
| `6.4` | `None` | 0 | 0 | 0 | 0 | 0 | UNRESOLVED_NULL_MATCHABILITY (Requires CTSV confirmation) |

## Detailed Criterion Definitions, Rules & Archetypes

### Criterion `1.5` (`C1`) — Là tác giả của đề tài nghiên cứu khoa học (khóa luận, tiểu luận tốt nghiệp, tham gia Chương trình, Cuộc thi nghiên cứu khoa học từ cấp Khoa trở lên)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Là tác giả của đề tài nghiên cứu khoa học (khóa luận, tiểu luận tốt nghiệp, tham gia Chương trình, Cuộc thi nghiên cứu khoa học từ cấp Khoa trở lên)
- **Operational Semantic Description:** Hoạt động hoặc đề tài nghiên cứu khoa học sinh viên (NCKH) từ cấp Khoa trở lên: đăng ký, thực hiện đề tài NCKH sinh viên, hội nghị khoa học trẻ, giải thưởng Euréka, sinh viên nghiên cứu khoa học (bảo lưu điểm thực tế chỉ tính khi là tác giả đề tài theo quy chế).
- **Inclusion Rules:**
  - Chương trình phát động hoặc xét chọn đề tài nghiên cứu khoa học sinh viên (NCKH), hội nghị khoa học trẻ, giải thưởng NCKH sinh viên từ cấp Khoa trở lên.
- **Exclusion Rules:**
  - Không bao gồm hội thảo/seminar chia sẻ kỹ năng viết NCKH thông thường (thuộc 1.9) nếu không phải phát động/thi tuyển đề tài NCKH.
  - Không bao gồm cuộc thi học thuật giải bài tập/hackathon lập trình thuần túy (thuộc 1.6).
- **Boundary Rules:**
  - 1.5 vs 1.6: 1.5 dành riêng cho chương trình/cuộc thi/hội nghị thực hiện đề tài nghiên cứu khoa học (NCKH, Hội nghị khoa học trẻ, Euréka), còn 1.6 là cuộc thi học thuật/Olympic/Hackathon chuyên ngành.
  - 1.5 vs 1.9: Hội thảo hướng dẫn kỹ năng NCKH thuộc 1.9; lời kêu gọi nộp/tham gia đề tài hoặc Hội nghị NCKH thuộc 1.5.
- **Insufficient Evidence / Abstention Guidance:** Nếu bài đăng chỉ là thông báo bảo vệ khóa luận nội bộ học vụ hoặc thiếu thông tin tổ chức/mục đích nghiên cứu, chuyển xem xét thủ công (NEEDS_REVIEW).
- **Provenance Anchors (`3` total, train-only filtered dynamically per fold):**
  - `ANC_1_5_0001` [`core_semantic` | `POLICY_PDF`]: Chương trình, cuộc thi, hội nghị nghiên cứu khoa học sinh viên từ cấp Khoa trở lên, xét chọn đề tài NCKH, Euréka, Hội nghị khoa học trẻ
  - `ANC_1_5_0067` [`typical_example` | `UFAM_0001`]: Khóa luận tốt nghiệp, Tiểu luận tốt nghiệp
  - `ANC_1_5_0068` [`typical_example` | `UFAM_0002`]: Khoá luận tốt nghiệp/Thực tập tốt nghiệp Học kỳ 2 năm học 2025-2026

### Criterion `1.6` (`C1`) — Tham gia cuộc thi học thuật từ cấp khoa trở lên (hoàn tất vòng đầu tiên của cuộc thi)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia cuộc thi học thuật từ cấp khoa trở lên (hoàn tất vòng đầu tiên của cuộc thi)
- **Operational Semantic Description:** Cuộc thi học thuật, thi chuyên môn, thi ngoại ngữ/tin học học thuật từ cấp Khoa trở lên (bao gồm cuộc thi học thuật chuyên ngành, Hackathon, CTF an toàn thông tin, Olympic chuyên môn, AI/Data Challenge, và trong dữ liệu trường gồm cả thi thử TOEIC/VSTEP, cuộc thi khởi nghiệp sáng tạo).
- **Inclusion Rules:**
  - Cuộc thi kiểm tra kiến thức chuyên ngành, khoa học tự nhiên, công nghệ thông tin, lập trình, dữ liệu, Hackathon, CTF, Olympic học thuật từ cấp Khoa trở lên.
  - Vận hành thực tế theo CTSV (Q-005): bao gồm các đợt thi thử TOEIC/VSTEP và cuộc thi khởi nghiệp/đổi mới sáng tạo học thuật.
- **Exclusion Rules:**
  - Không bao gồm hội thi văn nghệ, thể thao, lịch sử, chính trị Mác-Lênin, tư tưởng Hồ Chí Minh (thuộc 3.1).
  - Không bao gồm giải e-sports/trò chơi điện tử hoặc minigame câu lạc bộ phong trào không mang tính học thuật (thuộc 3.5).
  - Không bao gồm tin tuyển Ban tổ chức cuộc thi học thuật (1.7) hay kết quả khen thưởng giải thưởng (5.1/5.2).
- **Boundary Rules:**
  - 1.6 vs 3.1: 1.6 kiểm tra tri thức khoa học/chuyên ngành/ngoại ngữ/công nghệ từ cấp Khoa trở lên; 3.1 thi chính trị, lịch sử, văn hóa-văn nghệ, thể dục thể thao.
  - 1.6 vs 3.5: Các cuộc thi học thuật chuyên môn (Khoa/CLB học thuật) vào 1.6; cuộc thi kỹ năng mềm tổng quát, e-sports, minigame CLB phong trào vào 3.5 (cần xác nhận Q-005 với cuộc thi kinh doanh/đầu tư).
  - 1.6 vs 1.9: Cuộc thi tranh tài theo vòng thi (vòng loại, chung kết, giải thưởng thi đấu) vào 1.6; hội thảo/workshop ôn luyện không thi đấu vào 1.9.
- **Insufficient Evidence / Abstention Guidance:** Nếu bài đăng chỉ là thông báo cổ vũ vòng chung kết (có thể là 3.3) hoặc tuyển CTV/BTC (1.7) hoặc không rõ nội dung học thuật hay phong trào (1.6 vs 3.5), chuyển NEEDS_REVIEW.
- **Policy Confirmation Required:** Q-005: Xác nhận chính thức từ CTSV về thi thử TOEIC/VSTEP và cuộc thi khởi nghiệp thuộc 1.6 hay 3.5.
- **Provenance Anchors (`11` total, train-only filtered dynamically per fold):**
  - `ANC_1_6_0002` [`core_semantic` | `POLICY_PDF`]: Cuộc thi học thuật, hội thi chuyên ngành từ cấp Khoa trở lên, Hackathon, AI Data Challenge, CTF, Olympic học thuật
  - `ANC_1_6_0003` [`core_semantic` | `POLICY_PDF`]: Cuộc thi ngoại ngữ học thuật, thi thử chứng chỉ tiếng Anh TOEIC VSTEP, cuộc thi ý tưởng sáng tạo khoa học kỹ thuật
  - `ANC_1_6_0024` [`typical_example` | `UFAM_0018`]: THI THỬ TOEIC “TO TOEIC AND BEYOND” Chương trình thi thử do Đoàn Khoa Địa lý kết hợp Ehouse tổ chức với mục đích cho các bạn thí kiểm tra tr
  - `ANC_1_6_0025` [`typical_example` | `UFAM_0021`]: [THI THỬ VSTEP – CƠ HỘI VÀNG CHINH PHỤC CHỨNG CHỈ NGOẠI NGỮ!] Bạn đang lo lắng về kỳ thi VSTEP? Bạn không biết năng lực tiếng Anh của mình đ
  - `ANC_1_6_0026` [`typical_example` | `UFAM_0011`]: Asian Hackathon for Green Future 2026 is attracting young innovators across Asia The competition is gaining strong traction across the regio
  - `ANC_1_6_0027` [`typical_example` | `UFAM_0027`]: HÀNH TRÌNH TRI THỨC ĐỊA LÝ 2026. [CHÍNH THỨC PHÁT ĐỘNG] CUỘC THI “HÀNH TRÌNH TRI THỨC ĐỊA LÝ 2026” 30 năm - Một hành trình bền bỉ kiến tạo m

### Criterion `1.9` (`C1`) — Tham gia hoặc tổ chức các buổi sinh hoạt, hội thảo chuyên đề học thuật, kỹ năng, nghiên cứu khoa học, tư vấn hướng nghiệp

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia hoặc tổ chức các buổi sinh hoạt, hội thảo chuyên đề học thuật, kỹ năng, nghiên cứu khoa học, tư vấn hướng nghiệp
- **Operational Semantic Description:** Hoạt động sinh hoạt chuyên đề, hội thảo (seminar, workshop), tọa đàm (talkshow, tech talk), trường hè chuyên môn, lớp tập huấn kỹ năng học tập/nghiên cứu, tư vấn hướng nghiệp chuyên ngành hoặc tham quan doanh nghiệp/nhà máy nhằm định hướng nghề nghiệp.
- **Inclusion Rules:**
  - Seminar học thuật bộ môn, hội nghị/hội thảo chuyên đề nghiên cứu khoa học, workshop chuyên môn, tech talk, chuyên đề hướng nghiệp.
  - Lớp ôn tập cuối kỳ, chia sẻ kinh nghiệm học tập/NCKH, kỹ năng thuyết trình khoa học, ứng dụng ngoại ngữ/AI trong học tập.
  - Trong thực tế mẫu CTSV (Q-007): các đợt tham quan công ty, nhà máy định hướng nghề nghiệp cũng được ghi nhận vào 1.9.
- **Exclusion Rules:**
  - Không bao gồm Ngày hội việc làm (Job Fair) và hoạt động tư vấn tuyển sinh từ cấp Khoa trở lên (thuộc 3.8).
  - Không bao gồm workshop kỹ năng sống tổng quát/tâm lý/nghệ thuật/trang điểm/thủ công thuần túy mang tính phong trào (thuộc 3.5).
  - Không bao gồm hội thảo khoa học quốc tế khi sinh viên tham dự với tư cách đại biểu trao đổi quốc tế (thuộc 3.12/3.13).
- **Boundary Rules:**
  - 1.9 vs 3.5: 1.9 tập trung vào chuyên đề học thuật, nghiên cứu, kỹ năng học tập/nghề nghiệp chuyên ngành, hướng nghiệp, tham quan doanh nghiệp; 3.5 là sinh hoạt phong trào, tâm lý, sức khỏe đời sống, giải trí, kỹ năng mềm đại chúng.
  - 1.9 vs 3.8: 1.9 là hội thảo hướng nghiệp/chia sẻ từ doanh nghiệp/tham quan công ty; 3.8 là Ngày hội việc làm (Job Fair) và tư vấn tuyển sinh cho học sinh THPT.
  - 1.9 vs 3.13: Seminar/hội thảo học thuật trong trường vào 1.9; hội thảo/trao đổi học thuật quốc tế cá nhân tự ứng tuyển làm đại biểu vào 3.13.
- **Insufficient Evidence / Abstention Guidance:** Nếu bài đăng chỉ là Workshop chung chung không nêu rõ chủ đề học thuật/hướng nghiệp hay sinh hoạt phong trào/giải trí, chuyển NEEDS_REVIEW giữa 1.9 và 3.5.
- **Policy Confirmation Required:** Q-007: Xác nhận ranh giới tham quan doanh nghiệp và ranh giới workshop kỹ năng mềm giữa 1.9 và 3.5.
- **Provenance Anchors (`12` total, train-only filtered dynamically per fold):**
  - `ANC_1_9_0004` [`core_semantic` | `POLICY_PDF`]: Hội thảo chuyên đề, seminar khoa học bộ môn, workshop kỹ năng học thuật và nghiên cứu khoa học, lớp ôn thi, trường hè chuyên ngành
  - `ANC_1_9_0005` [`core_semantic` | `POLICY_PDF`]: Tọa đàm tech talk tư vấn hướng nghiệp chuyên ngành, giao lưu doanh nghiệp, tham quan công ty và nhà máy định hướng nghề nghiệp
  - `ANC_1_9_0032` [`typical_example` | `UFAM_0048`]: [ - ] HOẠT ĐỘNG ÔN THI HỌC KỲ “CÙNG LIÊN NGÀNH VƯỢT LIÊN HOÀN KIỂM TRA" ̛ ̂́ ́ ̂́ ̛̃ ̀ ̛ , ̛ đ ̣ ̂́ ̂́ ̀ đ ̃ đ ̂́ ! Bạn vẫn chưa hoàn hồn sa
  - `ANC_1_9_0033` [`typical_example` | `UFAM_0051`]: [WESET x HCMUS] SINH VIÊN ỨNG DỤNG TIẾNG ANH TRONG HỌC TẬP - TỪ CÔNG CỤ NGÔN NGỮ ĐẾN LỢI THẾ HỌC THUẬT Trong môi trường đại học hiện nay, ti
  - `ANC_1_9_0034` [`typical_example` | `UFAM_0062`]: Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026. Đăng kí tham gia Seminar Bộ môn Công nghệ Tri thức lần 1 năm 2026 Bộ môn Công nghệ Tri thứ
  - `ANC_1_9_0035` [`typical_example` | `UFAM_0047`]: Đoàn khoa - Liên Chi Hội khoa Hóa học ĐH.KHTN - Lễ kết nạp Đảng viên mới & Sinh hoạt chuyên đề Nâng cao năng lực nghiên cứu khoa học của sin

### Criterion `2.2` (`C2`) — Tham gia đánh giá trên 50% số môn đã đăng ký trong học kỳ được đánh giá (đối với tất cả các sinh viên) và đánh giá khóa học (đối với sinh viên năm cuối)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia đánh giá trên 50% số môn đã đăng ký trong học kỳ được đánh giá (đối với tất cả các sinh viên) và đánh giá khóa học (đối với sinh viên năm cuối)
- **Operational Semantic Description:** Hoạt động chính thức của Nhà trường kêu gọi sinh viên thực hiện đánh giá môn học trong học kỳ (trên 50% số môn đã đăng ký) và đánh giá khóa học đối với sinh viên năm cuối.
- **Inclusion Rules:**
  - Thông báo chính thức nhắc nhở/mở cổng đánh giá hoạt động giảng dạy môn học (đánh giá giảng viên/môn học) trong học kỳ hoặc khảo sát sinh viên tốt nghiệp/khóa học.
- **Exclusion Rules:**
  - Không bao gồm các khảo sát điều tra xã hội khác không phải đánh giá môn học/khóa học (thuộc 2.3).
  - Không bao gồm biên bản xử phạt không tham gia đánh giá môn học (6.1 — Q-013).
- **Boundary Rules:**
  - 2.2 vs 2.3: 2.2 chỉ dành riêng cho đánh giá môn học trong học kỳ và đánh giá khóa học; mọi khảo sát/điều tra xã hội khác thuộc 2.3.
- **Insufficient Evidence / Abstention Guidance:** Nếu khảo sát hỏi chung về trải nghiệm học tập/tiện ích ký túc xá mà không phải đánh giá từng môn học đã đăng ký, ưu tiên 2.3.
- **Provenance Anchors (`2` total, train-only filtered dynamically per fold):**
  - `ANC_2_2_0006` [`core_semantic` | `POLICY_PDF`]: Thông báo tham gia khảo sát đánh giá môn học cuối học kỳ và đánh giá khóa học dành cho sinh viên năm cuối do Nhà trường phát động
  - `ANC_2_2_0069` [`typical_example` | `UFAM_0273`]: Tham gia đánh giá môn học

### Criterion `2.3` (`C2`) — Tham gia các đợt khảo sát, điều tra xã hội (trừ nội dung 2.2)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các đợt khảo sát, điều tra xã hội (trừ nội dung 2.2)
- **Operational Semantic Description:** Tham gia các đợt khảo sát, điều tra xã hội chính thức (về nhu cầu ký túc xá, sức khỏe tinh thần, khởi nghiệp, chất lượng dịch vụ, đề án ĐHQG-HCM/Nhà trường), trừ nội dung đánh giá môn học 2.2.
- **Inclusion Rules:**
  - Bài đăng kêu gọi sinh viên điền phiếu khảo sát, điều tra xã hội do Nhà trường, ĐHQG-HCM hoặc đơn vị chức năng thực hiện.
- **Exclusion Rules:**
  - Loại trừ hoàn toàn đánh giá môn học và đánh giá khóa học (thuộc 2.2).
  - Không bao gồm bài đăng góp ý sửa đổi văn bản quy phạm pháp luật hay quy chế (thuộc 3.10).
- **Boundary Rules:**
  - 2.3 vs 2.2: 2.3 bao gồm khảo sát đời sống, ký túc xá, sức khỏe tinh thần, khởi nghiệp, đổi mới chương trình; 2.2 chỉ là đánh giá môn học/khóa học.
  - 2.3 vs 3.10: Khảo sát hiện trạng/nhu cầu xã hội vào 2.3; lấy ý kiến góp ý văn bản luật/quy chế/đối thoại lãnh đạo vào 3.10.
- **Insufficient Evidence / Abstention Guidance:** Nếu bài đăng vừa có khảo sát vừa tuyển CTV hoặc là khảo sát nội bộ đăng ký câu lạc bộ, kiểm tra đơn vị phát động chính thức.
- **Provenance Anchors (`7` total, train-only filtered dynamically per fold):**
  - `ANC_2_3_0007` [`core_semantic` | `POLICY_PDF`]: Khảo sát sinh viên, điều tra xã hội học về nhu cầu ký túc xá, sức khỏe tinh thần, tiềm năng khởi nghiệp, trải nghiệm người học ngoài đánh gi
  - `ANC_2_3_0040` [`typical_example` | `UFAM_0276`]: Hỗ trợ, chăm sóc người học - Khảo sát sức khỏe dinh dưỡng và tinh thần. KHẢO SÁT SỨC KHỎE DINH DƯỠNG VÀ TINH THẦN Áp lực học tập, deadline d
  - `ANC_2_3_0041` [`typical_example` | `UFAM_0279`]: Khảo sát nhu cầu ở Ký túc xá ĐHQG-HCM. MỜI SINH VIÊN THỰC HIỆN KHẢO SÁT NHU CẦU Ở KÝ TÚC XÁ ĐHQG-HCM Nhằm đánh giá thực trạng, nhu cầu, mức 
  - `ANC_2_3_0070` [`typical_example` | `UFAM_0278`]: Khảo sát thực trạng và tiềm năng KN&ĐMST của người học tại ĐHQG-HCM
  - `ANC_2_3_0071` [`typical_example` | `UFAM_0280`]: Khảo sát sở thích chơi nhạc cụ của sinh viên
  - `ANC_2_3_0072` [`typical_example` | `UFAM_0275`]: Khảo sát phục vụ đề án đổi mới, chuẩn hóa chương trình môn học Giáo dục thể chất tại ĐHQG-HCM

### Criterion `3.1` (`C3`) — Tham gia cuộc thi về khoa học chính trị, khoa học Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử, văn hóa - văn nghệ, thể dục – thể thao (hoàn tất vòng đầu tiên của cuộc thi)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia cuộc thi về khoa học chính trị, khoa học Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử, văn hóa - văn nghệ, thể dục – thể thao (hoàn tất vòng đầu tiên của cuộc thi): - Cấp trường trở lên (+ 10 điểm/cuộc thi); - Cấp khoa (+ 5 điểm/cuộc thi)
- **Operational Semantic Description:** Cuộc thi thuộc 5 mảng chủ đề quy định: khoa học chính trị, khoa học Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử dân tộc/Đảng, văn hóa - văn nghệ, và thể dục - thể thao (hoàn tất ít nhất vòng đầu tiên). Trong dữ liệu CTSV cũng xuất hiện các cuộc thi tìm hiểu pháp luật cấp Trường (Q-005).
- **Inclusion Rules:**
  - Cuộc thi trực tuyến hoặc trực tiếp về chủ nghĩa Mác-Lênin, tư tưởng Hồ Chí Minh, nhân vật lịch sử, lịch sử Đảng/Đoàn, pháp luật Việt Nam (theo CTSV Q-005).
  - Cuộc thi văn nghệ (hát, nhảy, nhạc cụ), nhiếp ảnh/mỹ thuật nghệ thuật, và giải thể dục thể thao truyền thống từ cấp Khoa trở lên.
- **Exclusion Rules:**
  - Không bao gồm cuộc thi học thuật khoa học chuyên ngành/ngoại ngữ/công nghệ (thuộc 1.6).
  - Không bao gồm giải thể thao điện tử (e-sports) hoặc minigame giải trí của CLB (thuộc 3.5 theo thực tế mẫu CTSV).
  - Không bao gồm hoạt động chạy bộ nhận danh hiệu Thanh niên khỏe/Sinh viên khỏe (thuộc 3.2) hoặc bài cổ vũ giải đấu (thuộc 3.3).
  - Không bao gồm cuộc thi chuyên về lịch sử phát triển Trường ĐH KHTN / ĐHQG-HCM (thuộc 3.9).
- **Boundary Rules:**
  - 3.1 vs 1.6: 3.1 thi chính trị-tư tưởng-lịch sử-văn nghệ-thể thao; 1.6 thi học thuật khoa học-chuyên môn-ngoại ngữ.
  - 3.1 vs 3.5: Các cuộc thi chính trị, lịch sử cách mạng, văn hóa nghệ thuật truyền thống và thể thao vào 3.1; minigame, thử thách kỹ năng mềm, e-sports vào 3.5.
  - 3.1 vs 4.6: Cuộc thi kiến thức pháp luật ở trường gây tranh chấp ranh giới giữa 3.1 (mẫu CTSV Unlock the Rules) và 4.6 (văn bản quy phạm: tuyên truyền Hiến pháp, pháp luật, phòng chống tệ nạn/dịch bệnh) — cần gắn cờ xem xét khi thiếu tín hiệu tuyên truyền cộng đồng.
- **Insufficient Evidence / Abstention Guidance:** Nếu cuộc thi kết hợp chủ đề lịch sử Trường vs lịch sử dân tộc (3.1 vs 3.9) hoặc cuộc thi pháp luật (3.1 vs 4.6), giữ đa ứng viên hoặc chuyển NEEDS_REVIEW.
- **Provenance Anchors (`11` total, train-only filtered dynamically per fold):**
  - `ANC_3_1_0008` [`core_semantic` | `POLICY_PDF`]: Cuộc thi tìm hiểu khoa học chính trị, chủ nghĩa Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử cách mạng, văn hóa văn nghệ, hội thao thể dục thể t
  - `ANC_3_1_0009` [`core_semantic` | `POLICY_PDF`]: Hội thi âm nhạc nghệ thuật nhiếp ảnh sinh viên, giải đấu thể thao bóng đá cầu lông cấp Khoa cấp Trường
  - `ANC_3_1_0042` [`typical_example` | `UFAM_0283`]: Cuộc thi trực tuyến Tìm hiểu về cuộc đời và sự nghiệp cách mạng của đồng chí Hồ Tùng Mậu. [CUỘC THI TRỰC TUYẾN TÌM HIỂU VỀ CUỘC ĐỜI VÀ SỰ NG
  - `ANC_3_1_0043` [`typical_example` | `UFAM_0298`]: Outr Space X: EPHEMERAL. [HTTT] CHÍNH THỨC PHÁT ĐỘNG CUỘC THI NGHỆ THUẬT OUTR SPACE X: EPHEMERAL Trong lòng đại dương nơi bóng tối phủ lấy v
  - `ANC_3_1_0044` [`typical_example` | `UFAM_0294`]: CUỘC THI TRỰC TUYẾN “HCMUS: UNLOCK THE RULES” 2026 ⭐ Chào mừng kỷ niệm 85 năm truyền thống – 30 năm Trường Đại học Khoa học tự nhiên, Đại họ
  - `ANC_3_1_0045` [`typical_example` | `UFAM_0292`]: STORY IN PIXELS 2026 - THE LENS IS OPEN Và sau hơn một năm vắng bóng, bảo tàng của những câu chuyện, Story in Pixels (SIP) đã quay trở lại r

### Criterion `3.2` (`C3`) — Nhận được giấy chứng nhận danh hiệu về sức khỏe thể chất trong các ngày hội thể dục thể thao (các giải chạy bộ, thử thách sức khỏe, danh hiệu Thanh niên khỏe,…)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Nhận được giấy chứng nhận danh hiệu về sức khỏe thể chất trong các ngày hội thể dục thể thao (các giải chạy bộ, thử thách sức khỏe, danh hiệu Thanh niên khỏe,…)
- **Operational Semantic Description:** Hoạt động ngày hội thể dục thể thao, giải chạy bộ, thử thách rèn luyện sức khỏe thể chất gắn với việc xét cấp giấy chứng nhận danh hiệu thể chất như Thanh niên khỏe, Sinh viên khỏe.
- **Inclusion Rules:**
  - Hoạt động thử thách thể lực, chạy bộ tích lũy cự ly, kiểm tra tiêu chuẩn Thanh niên khỏe / Sinh viên khỏe, ngày hội thể thao rèn luyện sức khỏe.
- **Exclusion Rules:**
  - Không bao gồm giải thi đấu thể thao đối kháng mang tính giải/cúp chuyên môn (thuộc 3.1) hoặc bài tuyển đội tuyển trường (thuộc 3.6).
- **Boundary Rules:**
  - 3.2 vs 3.1: 3.2 nhấn mạnh thử thách rèn luyện thể chất cá nhân, giải chạy bộ, chứng nhận danh hiệu Thanh niên khỏe / Sinh viên khỏe; 3.1 là cuộc thi/hội thao tranh giải theo vòng đấu.
- **Insufficient Evidence / Abstention Guidance:** Nếu sự kiện chạy bộ gắn trực tiếp với gây quỹ từ thiện (chạy bộ gây quỹ), cần cân nhắc đồng thời 4.3/4.5.
- **Provenance Anchors (`9` total, train-only filtered dynamically per fold):**
  - `ANC_3_2_0010` [`core_semantic` | `POLICY_PDF`]: Ngày hội thể dục thể thao, giải chạy bộ sinh viên, thử thách rèn luyện sức khỏe, xét danh hiệu Thanh niên khỏe Sinh viên khỏe
  - `ANC_3_2_0046` [`typical_example` | `UFAM_0317`]: Đoàn khoa - Liên chi Hội CNTT KHTN - [THANH NIÊN KHỎE ĐỢT 2] - BỨT PHÁ GIỚI HẠN, KHÔNG NGẠI GIAN NAN. ️ [THANH NIÊN KHỎE ĐỢT 2] - BỨT PHÁ GI
  - `ANC_3_2_0087` [`typical_example` | `UFAM_0313`]: BEE Strong
  - `ANC_3_2_0088` [`typical_example` | `UFAM_0311`]: Sinh viên khỏe 2026
  - `ANC_3_2_0089` [`typical_example` | `UFAM_0315`]: Thử thách bứt phá
  - `ANC_3_2_0090` [`typical_example` | `UFAM_0310`]: Giải chạy Night run Eximbank 2026

### Criterion `3.3` (`C3`) — Tham gia các đợt huy động lực lượng cấp Trường, cấp Khoa

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các đợt huy động lực lượng cấp Trường, cấp Khoa
- **Operational Semantic Description:** Đợt huy động lực lượng sinh viên cấp Trường, cấp Khoa theo yêu cầu tham dự lễ phát động, lễ kỷ niệm, cổ động hội thao hoặc đại biểu tham dự sự kiện chính thức.
- **Inclusion Rules:**
  - Thông báo triệu tập/huy động sinh viên tham gia cổ vũ hội thao, tham dự lễ phát động, đồng diễn, lễ kỷ niệm theo phân bổ cấp Trường hoặc cấp Khoa.
- **Exclusion Rules:**
  - Không tự động gán các cuộc thi, hội thảo thông thường vào 3.3 nếu bài đăng không thể hiện tính chất huy động lực lượng, cổ động hay tham dự lễ theo chỉ tiêu.
- **Boundary Rules:**
  - 3.3 vs 1.6/3.1/3.5/4.3 (Q-009): Cùng một sự kiện (như hội thao hay cuộc thi), người dự thi thuộc 1.6/3.1 còn sinh viên được điều động đi cổ vũ/làm lực lượng tham dự thuộc 3.3. Khi thông báo chỉ đăng tin sự kiện mà thiếu tín hiệu 'huy động lực lượng / cổ động / tham dự lễ', mô hình cần thận trọng.
- **Insufficient Evidence / Abstention Guidance:** Mục 3.3 thường phụ thuộc vai trò 'Huy động lực lượng' (Q-009). Nếu bài đăng là cuộc thi/lễ hội thông thường không có từ ngữ huy động hay cổ động, giảm tự tin / chuyển NEEDS_REVIEW.
- **Policy Confirmation Required:** Q-009: Xác nhận từ CTSV xem bài đăng thông báo công khai có thể phân biệt được 3.3 mà không có trường Vai_Tro hay không.
- **Provenance Anchors (`9` total, train-only filtered dynamically per fold):**
  - `ANC_3_3_0011` [`core_semantic` | `POLICY_PDF`]: Huy động lực lượng sinh viên cấp Trường cấp Khoa tham dự lễ phát động, lễ kỷ niệm, cổ vũ cổ động hội thao, sự kiện văn nghệ chào mừng
  - `ANC_3_3_0047` [`typical_example` | `UFAM_0331`]: Lễ phát động giới thiệu chính sách sử dụng giao thông công cộng. MỜI SINH VIÊN THAM DỰ LỄ PHÁT ĐỘNG GIỚI THIỆU CHÍNH SÁCH SỬ DỤNG GIAO THÔNG
  - `ANC_3_3_0094` [`typical_example` | `UFAM_0325`]: Cổ động Hội thao Sinh viên ĐHQG-HCM năm 2026 - Môn bóng chuyền
  - `ANC_3_3_0095` [`typical_example` | `UFAM_0327`]: Hỗ trợ chuẩn bị lễ phục tốt nghiệp cao học
  - `ANC_3_3_0096` [`typical_example` | `UFAM_0332`]: Tham gia Lễ Khai mạc Hội thao Sinh viên ĐHQG-HCM năm 2026
  - `ANC_3_3_0097` [`typical_example` | `UFAM_0326`]: Danh sách tham dự lễ phát động cuộc thi sáng tạo video "Tổ quốc bình yên"

### Criterion `3.5` (`C3`) — Tham gia các hoạt động cấp lớp (có xác nhận của Ban cán sự lớp hoặc Ban chấp hành Chi đoàn, Chi hội)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các hoạt động cấp lớp (có xác nhận của Ban cán sự lớp hoặc Ban chấp hành Chi đoàn, Chi hội)
- **Operational Semantic Description:** Theo văn bản QĐ 1028/2020: 'Tham gia các hoạt động cấp lớp (có xác nhận của Ban cán sự lớp hoặc BCH Chi đoàn, Chi hội)'. GHI CHÚ THỰC TẾ (Q-001, chưa hợp thức hóa văn bản): Dữ liệu mẫu CTSV xếp rộng rãi các hoạt động phong trào, workshop kỹ năng mềm đại chúng, chăm sóc sức khỏe tinh thần, minigame, e-sports, cuộc thi văn hóa/hội nhập vào 3.5.
- **Inclusion Rules:**
  - Hoạt động cấp lớp/Chi đoàn/Chi hội (sinh hoạt lớp, sinh hoạt chủ điểm, phong trào chi hội).
  - [Thực tế mẫu CTSV — chờ CTSV xác nhận Q-001]: Workshop kỹ năng mềm đời sống (tâm lý, giao tiếp, kỹ năng số phổ thông), tọa đàm văn hóa/đọc sách giải trí, cuộc thi/minigame phong trào CLB, giải e-sports (Liên Quân, Valorant, TFT), câu đố văn hóa hội nhập.
- **Exclusion Rules:**
  - Không bao gồm hội thảo học thuật chuyên ngành, NCKH, seminar bộ môn, hướng nghiệp chuyên môn (thuộc 1.9).
  - Không bao gồm cuộc thi học thuật khoa học chuyên môn (1.6) hoặc cuộc thi chính trị Mác-Lênin, lịch sử cách mạng, văn nghệ, thể thao truyền thống (3.1).
  - Không bao gồm hoạt động quyên góp, gây quỹ từ thiện (4.5) hoặc tình nguyện cộng đồng (4.3).
- **Boundary Rules:**
  - 3.5 vs 1.9: Workshop về học thuật, NCKH, lập trình, nghề nghiệp IT/hóa/toán thuộc 1.9; workshop kỹ năng mềm phổ thông, tâm lý, sức khỏe tinh thần, giao tiếp đời sống, trà chiều/giao lưu thuộc 3.5.
  - 3.5 vs 4.5: Sự kiện giao lưu/workshop/đêm nhạc phong trào thuần túy thuộc 3.5; hoạt động kêu gọi quyên góp hiện kim/hiện vật/chiến dịch gây quỹ vì cộng đồng thuộc 4.5 (hoặc 4.3 nếu có lao động tình nguyện trực tiếp).
  - 3.5 vs 4.3: Hoạt động văn hóa, giải trí, giao lưu nội bộ trường/CLB thuộc 3.5; hoạt động lao động tình nguyện phục vụ cộng đồng/đối tượng thụ hưởng bên ngoài thuộc 4.3.
  - 3.5 vs 3.1: Minigame trực tuyến CLB, giải e-sports, thi tìm hiểu văn hóa đại chúng (nằm trong 3.5 theo mẫu CTSV); thi chính trị, lịch sử Đảng/cách mạng, văn nghệ, thể thao truyền thống vào 3.1.
- **Insufficient Evidence / Abstention Guidance:** Do chênh lệch giữa văn bản 3.5 ('cấp lớp') và thực tế CTSV (Q-001), mọi ca ranh giới với 1.9, 3.1, 4.3, 4.5 cần margin rõ ràng; nếu không, chuyển NEEDS_REVIEW.
- **Policy Confirmation Required:** Q-001: Xác nhận từ CTSV về phạm vi mở rộng thực tế của mục 3.5 ngoài phạm vi 'cấp lớp'.
- **Provenance Anchors (`12` total, train-only filtered dynamically per fold):**
  - `ANC_3_5_0012` [`core_semantic` | `POLICY_PDF`]: Hoạt động sinh hoạt cấp lớp, Chi đoàn, Chi hội do Ban cán sự lớp hoặc BCH Chi đoàn Chi hội tổ chức
  - `ANC_3_5_0013` [`core_semantic` | `POLICY_PDF`]: Hoạt động phong trào sinh viên, sinh hoạt chủ điểm, workshop kỹ năng giao tiếp tâm lý đời sống, trò chơi ô chữ minigame, giải thể thao điện 
  - `ANC_3_5_0048` [`typical_example` | `UFAM_0444`]: [HOẠT ĐỘNG] - KHỞI ĐỘNG "ĐƯỜNG ĐUA TRI THỨC: HCMUS TRONG TÔI" Bạn đã sẵn sàng chinh phục những cột mốc lịch sử hào hùng? Hướng tới kỷ niệm 9
  - `ANC_3_5_0049` [`typical_example` | `UFAM_0364`]: Investment Research Challenge 2026. [IRC 2026] CÔNG BỐ CƠ CẤU GIẢI THƯỞNG CUỘC THI THỬ THÁCH PHÂN TÍCH ĐẦU TƯ - INVESTMENT RESEARCH CHALLENG
  - `ANC_3_5_0050` [`typical_example` | `UFAM_0390`]: Workshop “Decode the Silence - Giải mã thế giới không lời”. CHÍNH THỨC CÔNG BỐ DIỄN GIẢ VÀ MC WORKSHOP “DECODE THE SILENCE - GIẢI MÃ THẾ GIỚ
  - `ANC_3_5_0051` [`typical_example` | `UFAM_0476`]: ONLINE QUIZ “SOUTHEAST ASIAN CULTURE”. [SINH VIÊN TỰ NHIÊN HƯỞNG ỨNG TUẦN LỄ SINH VIÊN THÀNH PHỐ TỰ TIN HỘI NHẬP NĂM HỌC 2025 - 2026] ️ ONLI

### Criterion `3.6` (`C3`) — Là thành viên đội tuyển cấp trường hoặc cấp cao hơn của một cuộc thi/chương trình bất kỳ có quy mô tham dự từ 4 đội tuyển trở lên

- **`event_matchable`:** `None`
- **Official Text (`res/drl2025.pdf`):** Là thành viên đội tuyển cấp trường hoặc cấp cao hơn của một cuộc thi/chương trình bất kỳ có quy mô tham dự từ 4 đội tuyển trở lên
- **Operational Semantic Description:** Tư cách thành viên đội tuyển cấp trường trở lên tham dự cuộc thi/chương trình có quy mô từ 4 đội tuyển trở lên.
- **Policy Confirmation Required:** Criterion 3.6 has event_matchable=null in Rubric V2 (Q-002/Q-003/Q-004); kept null pending CTSV policy decision.

### Criterion `3.8` (`C3`) — Tham gia các đợt hoạt động tư vấn tuyển sinh, Ngày hội việc làm từ cấp Khoa trở lên

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các đợt hoạt động tư vấn tuyển sinh, Ngày hội việc làm từ cấp Khoa trở lên
- **Operational Semantic Description:** Tham gia các đợt hoạt động tư vấn tuyển sinh (hỗ trợ đón học sinh THPT, tư vấn ngành học) và Ngày hội việc làm (Job Fair) từ cấp Khoa trở lên.
- **Inclusion Rules:**
  - Ngày hội việc làm (Job Fair, Ngày hội kết nối doanh nghiệp tuyển dụng lớn cấp Khoa/Trường).
  - Các đợt tư vấn tuyển sinh đại học, tư vấn hướng nghiệp tại các trường THPT, đón đoàn học sinh THPT tham quan cơ sở trường.
- **Exclusion Rules:**
  - Không bao gồm buổi talkshow/hội thảo chuyên đề kỹ năng viết CV/phỏng vấn hoặc tham quan 1 công ty riêng lẻ (thuộc 1.9).
  - Không bao gồm buổi tư vấn tuyển sinh cao học/học bổng sau đại học nếu thuộc hội thảo học thuật (Q-014).
- **Boundary Rules:**
  - 3.8 vs 1.9: Ngày hội việc làm quy mô Khoa/Trường và tư vấn tuyển sinh học sinh THPT vào 3.8; hội thảo chuyên đề định hướng nghề nghiệp / tech talk / tham quan doanh nghiệp vào 1.9.
- **Insufficient Evidence / Abstention Guidance:** Nếu bài đăng vừa là ngày hội việc làm vừa có phiên hội thảo kỹ năng phỏng vấn, ưu tiên mục tiêu chính (Ngày hội việc làm -> 3.8).
- **Policy Confirmation Required:** Q-014: Xác nhận cách phân biệt Ngày hội việc làm với hội thảo tuyển dụng doanh nghiệp ở 1.9.
- **Provenance Anchors (`8` total, train-only filtered dynamically per fold):**
  - `ANC_3_8_0014` [`core_semantic` | `POLICY_PDF`]: Ngày hội việc làm cấp Khoa cấp Trường Job Fair và các đợt tư vấn tuyển sinh hướng nghiệp cho học sinh THPT, đón đoàn tham quan trường
  - `ANC_3_8_0101` [`typical_example` | `UFAM_0637`]: Tư vấn tuyển sinh
  - `ANC_3_8_0102` [`typical_example` | `UFAM_0642`]: Đón đoàn các bạn học sinh THPT tham quan trường
  - `ANC_3_8_0103` [`typical_example` | `UFAM_0638`]: Ngày hội việc làm My Jobs năm 2026
  - `ANC_3_8_0104` [`typical_example` | `UFAM_0641`]: Tư vấn hướng nghiệp tại các trường THPT
  - `ANC_3_8_0105` [`typical_example` | `UFAM_0635`]: Hỗ trợ tư vấn tuyển sinh

### Criterion `3.9` (`C3`) — Tham gia các cuộc thi, chương trình tìm hiểu về lịch sử phát triển Nhà trường, các tổ chức đoàn thể trong Nhà trường và Đại học Quốc gia TP. Hồ Chí Minh

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các cuộc thi, chương trình tìm hiểu về lịch sử phát triển Nhà trường, các tổ chức đoàn thể trong Nhà trường và Đại học Quốc gia TP. Hồ Chí Minh
- **Operational Semantic Description:** Cuộc thi, chương trình chuyên đề tìm hiểu về lịch sử truyền thống hình thành và phát triển của Trường ĐH Khoa học Tự nhiên, các tổ chức Đoàn Thanh niên - Hội Sinh viên trong Nhà trường và ĐHQG-HCM.
- **Inclusion Rules:**
  - Chỉ áp dụng khi trọng tâm hoạt động là tìm hiểu lịch sử phát triển Nhà trường, truyền thống ĐHQG-HCM, hoặc truyền thống Đoàn-Hội trong trường.
- **Exclusion Rules:**
  - KHÔNG khớp mọi thông báo thông thường chỉ vì văn bản có nhắc tên 'Trường ĐH Khoa học Tự nhiên' hay 'ĐHQG-HCM' trong phần chữ ký/đơn vị tổ chức.
  - Không bao gồm cuộc thi lịch sử dân tộc Việt Nam, tiểu sử lãnh tụ hay Ngày Pháp luật (thuộc 3.1).
- **Boundary Rules:**
  - 3.9 vs 3.1/3.5: Chỉ phân loại 3.9 khi nội dung thi/tìm hiểu trực tiếp nói về lịch sử hình thành/truyền thống của Trường KHTN, ĐHQG-HCM hoặc tổ chức Đoàn-Hội trường.
- **Insufficient Evidence / Abstention Guidance:** Vì dữ liệu huấn luyện có 0 mẫu chính xác trong Sample hiện tại (Q-012), nếu không có bằng chứng trực tiếp 'tìm hiểu lịch sử truyền thống Trường/Đoàn-Hội/ĐHQG', KHÔNG gán tự động 3.9.
- **Provenance Anchors (`1` total, train-only filtered dynamically per fold):**
  - `ANC_3_9_0015` [`core_semantic` | `POLICY_PDF`]: Cuộc thi tìm hiểu lịch sử truyền thống phát triển Trường Đại học Khoa học Tự nhiên và tổ chức Đoàn Thanh niên Hội Sinh viên ĐHQG

### Criterion `3.10` (`C3`) — Tham gia đóng góp cho các đợt lấy ý kiến về văn bản quy phạm pháp luật các cấp, các văn bản nội bộ, các chương trình đối thoại với lãnh đạo nhằm xây dựng, phát triển Nhà trường và Đại học Quốc gia TP. Hồ Chí Minh

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia đóng góp cho các đợt lấy ý kiến về văn bản quy phạm pháp luật các cấp, các văn bản nội bộ, các chương trình đối thoại với lãnh đạo nhằm xây dựng, phát triển Nhà trường và Đại học Quốc gia TP. Hồ Chí Minh
- **Operational Semantic Description:** Đợt lấy ý kiến sinh viên đóng góp cho văn bản quy phạm pháp luật, văn bản/quy chế nội bộ của Nhà trường, hoặc chương trình đối thoại trực tiếp giữa sinh viên với Ban Giám hiệu/lãnh đạo Nhà trường và ĐHQG-HCM.
- **Inclusion Rules:**
  - Diễn đàn đối thoại sinh viên với lãnh đạo Trường/Khoa/ĐHQG-HCM; đợt góp ý dự thảo Hiến pháp, luật, quy chế đào tạo/công tác sinh viên.
- **Exclusion Rules:**
  - KHÔNG khớp mọi sự kiện thông thường chỉ vì bài đăng có tên Nhà trường hoặc ĐHQG-HCM.
  - Không bao gồm các khảo sát điều tra xã hội/hài lòng chung (thuộc 2.3).
- **Boundary Rules:**
  - 3.10 vs 2.3: 3.10 là lấy ý kiến góp ý văn bản pháp luật/quy chế hoặc đối thoại trực tiếp với lãnh đạo; 2.3 là điều tra xã hội/khảo sát thực trạng sinh viên.
- **Insufficient Evidence / Abstention Guidance:** Do có 0 mẫu Sample (Q-012), yêu cầu bằng chứng tường minh về 'đối thoại lãnh đạo' hoặc 'góp ý dự thảo văn bản/quy chế'.
- **Provenance Anchors (`1` total, train-only filtered dynamically per fold):**
  - `ANC_3_10_0016` [`core_semantic` | `POLICY_PDF`]: Đợt lấy ý kiến đóng góp dự thảo văn bản quy phạm pháp luật quy chế nội bộ và chương trình đối thoại giữa sinh viên với lãnh đạo Nhà trường

### Criterion `3.11` (`C3`) — Là tác giả, đồng tác giả của sản phẩm/dự án truyền thông nhằm giới thiệu, quảng bá hình ảnh về Trường Đại học Khoa học Tự nhiên hay Đại học Quốc gia TP. Hồ Chí Minh, được đăng tải, chia sẻ trên các kênh thông tin chính thống của Nhà trường

- **`event_matchable`:** `None`
- **Official Text (`res/drl2025.pdf`):** Là tác giả, đồng tác giả của sản phẩm/dự án truyền thông nhằm giới thiệu, quảng bá hình ảnh về Trường Đại học Khoa học Tự nhiên hay Đại học Quốc gia TP. Hồ Chí Minh, được đăng tải, chia sẻ trên các kênh thông tin chính thống của Nhà trường
- **Operational Semantic Description:** Tác giả/đồng tác giả sản phẩm hoặc dự án truyền thông quảng bá hình ảnh Nhà trường/ĐHQG-HCM được đăng tải trên kênh thông tin chính thống.
- **Policy Confirmation Required:** Criterion 3.11 has event_matchable=null in Rubric V2 (Q-002/Q-003/Q-004); kept null pending CTSV policy decision.

### Criterion `3.12` (`C3`) — Được Nhà trường hoặc Đại học Quốc gia TP. Hồ Chí Minh tuyển chọn là đại biểu chính thức tham gia các chương trình giao lưu, trao đổi văn hóa, học thuật trong khu vực và quốc tế

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Được Nhà trường hoặc Đại học Quốc gia TP. Hồ Chí Minh tuyển chọn là đại biểu chính thức tham gia các chương trình giao lưu, trao đổi văn hóa, học thuật trong khu vực và quốc tế
- **Operational Semantic Description:** Chương trình giao lưu, trao đổi văn hóa, học thuật khu vực và quốc tế (học kỳ trao đổi, AUN Summer Camp, Diễn đàn thanh niên ASEAN, chương trình tuyển chọn đại biểu chính thức) do Nhà trường hoặc ĐHQG-HCM tuyển chọn cử đi.
- **Inclusion Rules:**
  - Thông báo tuyển chọn sinh viên/đại biểu chính thức đại diện Trường ĐH KHTN hoặc ĐHQG-HCM tham gia trao đổi học kỳ ở nước ngoài, AUN Summer Camp, diễn đàn ASEAN.
- **Exclusion Rules:**
  - Không bao gồm chương trình quốc tế hoàn toàn do cá nhân tự ứng tuyển không qua Nhà trường/ĐHQG tuyển chọn (thuộc 3.13).
  - Không bao gồm hội thảo/seminar học thuật tổ chức nội bộ trong trường có diễn giả nước ngoài (thuộc 1.9).
- **Boundary Rules:**
  - 3.12 vs 3.13 (Q-008): 3.12 đòi hỏi quy trình Nhà trường/ĐHQG-HCM tuyển chọn đại biểu chính thức; 3.13 dành cho đại biểu cá nhân tự ứng tuyển.
- **Insufficient Evidence / Abstention Guidance:** Nếu bài đăng trao đổi quốc tế không ghi rõ cơ chế do Trường/ĐHQG tuyển chọn hay cá nhân tự ứng tuyển, chuyển NEEDS_REVIEW (3.12 vs 3.13).
- **Provenance Anchors (`9` total, train-only filtered dynamically per fold):**
  - `ANC_3_12_0017` [`core_semantic` | `POLICY_PDF`]: Chương trình giao lưu trao đổi sinh viên quốc tế học kỳ trao đổi Summer Camp ASEAN do Nhà trường hoặc ĐHQG tuyển chọn đại biểu chính thức
  - `ANC_3_12_0078` [`typical_example` | `UFAM_0653`]: Sinh viên tham gia Summer Camp 2026
  - `ANC_3_12_0079` [`typical_example` | `UFAM_0650`]: Diễn đàn Văn hóa Thanh niên ASEAN lần 21
  - `ANC_3_12_0080` [`typical_example` | `UFAM_0644`]: Chương trình DiscoverNUS trong thời gian 01 học kì của Đại học Quốc gia Singapore
  - `ANC_3_12_0081` [`typical_example` | `UFAM_0643`]: AUN Summer Camp 2026
  - `ANC_3_12_0082` [`typical_example` | `UFAM_0648`]: Chương trình trao đổi sinh viên

### Criterion `3.13` (`C3`) — Là đại biểu tham gia các chương trình giao lưu, trao đổi văn hóa, học thuật, hội thảo khoa học mang tính quốc tế do cá nhân tự ứng tuyển

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Là đại biểu tham gia các chương trình giao lưu, trao đổi văn hóa, học thuật, hội thảo khoa học mang tính quốc tế do cá nhân tự ứng tuyển
- **Operational Semantic Description:** Chương trình giao lưu, trao đổi văn hóa, học thuật, hoặc hội thảo khoa học mang tính quốc tế mà sinh viên tham gia với tư cách đại biểu do cá nhân tự ứng tuyển.
- **Inclusion Rules:**
  - Trường xuân/hè quốc tế, hội thảo khoa học quốc tế, giao lưu văn hóa quốc tế mở đăng ký cho cá nhân sinh viên tự ứng tuyển làm đại biểu.
- **Exclusion Rules:**
  - Không bao gồm chương trình do Nhà trường/ĐHQG-HCM tuyển chọn đại biểu chính thức (3.12).
  - Không bao gồm seminar định kỳ của Khoa hoặc talkshow ngoại ngữ/hướng nghiệp thông thường (1.9).
- **Boundary Rules:**
  - 3.13 vs 3.12 & 1.9: Chỉ chọn 3.13 khi vừa mang tính đại biểu quốc tế vừa thể hiện hình thức cá nhân tự ứng tuyển.
- **Insufficient Evidence / Abstention Guidance:** Sample chỉ có 1 mẫu ('Spring school 2026'); cần xác minh cơ chế tự ứng tuyển vs trường cử đi.
- **Provenance Anchors (`2` total, train-only filtered dynamically per fold):**
  - `ANC_3_13_0018` [`core_semantic` | `POLICY_PDF`]: Chương trình giao lưu trao đổi văn hóa học thuật hoặc hội thảo khoa học quốc tế dành cho đại biểu sinh viên cá nhân tự ứng tuyển Spring Scho
  - `ANC_3_13_0086` [`typical_example` | `UFAM_0658`]: Spring school 2026

### Criterion `4.2` (`C4`) — Tham gia hiến máu tình nguyện (có giấy chứng nhận)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia hiến máu tình nguyện (có giấy chứng nhận)
- **Operational Semantic Description:** Hoạt động hiến máu tình nguyện (hiến máu nhân đạo, Chủ nhật đỏ, ngày hội hiến máu có giấy chứng nhận hiến máu).
- **Inclusion Rules:**
  - Mọi chương trình, ngày hội tiếp nhận hiến máu tình nguyện trong trường hoặc liên kết tổ chức.
- **Exclusion Rules:**
  - Không bao gồm ngày hội sức khỏe chỉ khám bệnh/workshop không có hiến máu, hay cuộc thi tìm hiểu về máu (1.6), hay chiến dịch quyên góp tiền/vật phẩm (4.5).
- **Boundary Rules:**
  - 4.2 vs 4.3/4.5: Hoạt động hiến máu trực tiếp vào 4.2; tình nguyện cộng đồng khác vào 4.3; quyên góp tiền/vật phẩm vào 4.5.
- **Insufficient Evidence / Abstention Guidance:** Nếu một ngày hội tổng hợp có cả hiến máu lẫn BTC/tình nguyện hỗ trợ (4.2 vs 4.4 vs 3.5), kiểm tra hành động chính được kêu gọi.
- **Provenance Anchors (`4` total, train-only filtered dynamically per fold):**
  - `ANC_4_2_0019` [`core_semantic` | `POLICY_PDF`]: Ngày hội hiến máu tình nguyện hiến máu nhân đạo Chủ nhật đỏ cấp giấy chứng nhận hiến máu
  - `ANC_4_2_0108` [`typical_example` | `UFAM_0660`]: Hiến máu tình nguyện - Ngày hội trạm sống khỏe 360° - Cùng Khoa học tự nhiên
  - `ANC_4_2_0109` [`typical_example` | `UFAM_0662`]: Chủ nhật đỏ
  - `ANC_4_2_0110` [`typical_example` | `UFAM_0661`]: Hiến máu tình nguyện

### Criterion `4.3` (`C4`) — Là tình nguyện viên của các hoạt động, chương trình tình nguyện vì cộng đồng từ cấp lớp trở lên (đối với trong Nhà trường) hoặc tổ chức bởi đơn vị có tư cách pháp nhân và hoạt động trong khuôn khổ pháp luật, có thời gian lao động (là thời gian thực tế làm việc với cộng đồng thụ hưởng)

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Là tình nguyện viên của các hoạt động, chương trình tình nguyện vì cộng đồng từ cấp lớp trở lên (đối với trong Nhà trường) hoặc tổ chức bởi đơn vị có tư cách pháp nhân và hoạt động trong khuôn khổ pháp luật, có thời gian lao động (là thời gian thực tế làm việc với cộng đồng thụ hưởng): + Dưới 24 giờ (ngắn hạn) (+ 5 điểm/hoạt động); + Từ 24 giờ đến dưới 01 tuần (trung hạn) (+ 10 điểm/hoạt động); + Từ 01 tuần trở lên (dài hạn) (+ 15 điểm/hoạt động)
- **Operational Semantic Description:** Hoạt động tình nguyện vì cộng đồng do đơn vị từ cấp lớp trở lên trong Trường hoặc tổ chức có tư cách pháp nhân tổ chức, trong đó tình nguyện viên bỏ công sức thực tế phục vụ cộng đồng thụ hưởng (ví dụ: Mùa hè xanh, Xuân tình nguyện, dọn dẹp môi trường, Bữa cơm yêu thương, chăm sóc người yếu thế, hành trình tình nguyện địa phương).
- **Inclusion Rules:**
  - Chương trình lao động tình nguyện trực tiếp vì cộng đồng, công tác xã hội, phục vụ người khó khăn/môi trường (Chủ nhật xanh, dọn dẹp vệ sinh, phát cơm từ thiện, tình nguyện mùa hè/mùa xuân).
  - Các giai đoạn triển khai của một chiến dịch tình nguyện cộng đồng (ra quân, tuyển tình nguyện viên/CTV thực thi, hành trình thực địa) khi gắn với lao động phục vụ cộng đồng.
- **Exclusion Rules:**
  - Không bao gồm hoạt động chỉ đóng góp tiền/quần áo/sách cũ mà không lao động trực tiếp với cộng đồng (thuộc 4.5).
  - Không bao gồm hiến máu tình nguyện (thuộc 4.2).
  - Không bao gồm tin tuyển riêng Ban Tổ chức/điều phối (xét vai trò 4.4) nếu chỉ xét tư cách BTC, dù trong thông báo công khai cần tách bài toán phân loại hoạt động (4.3) với xác minh vai trò (4.4).
- **Boundary Rules:**
  - 4.3 vs 4.5 (Q-011): 4.3 yêu cầu hoạt động tình nguyện có sự tham gia/lao động vì cộng đồng thụ hưởng (hoặc chuỗi chiến dịch tình nguyện thực địa); 4.5 chỉ kêu gọi sinh viên quyên góp/ủng hộ hiện kim, sách vở, nhu yếu phẩm.
  - 4.3 vs 3.5: Sinh hoạt giao lưu nội bộ trường/CLB thuộc 3.5; hoạt động hướng tới đối tượng thụ hưởng bên ngoài/cộng đồng xã hội thuộc 4.3.
- **Insufficient Evidence / Abstention Guidance:** Với bài đăng 'kêu gọi tài trợ / gây quỹ' nằm trong một chiến dịch tình nguyện cộng đồng (như Gửi nắng về non), làm rõ ranh giới 4.3 (tổ chức chiến dịch tình nguyện) vs 4.5 (người tham gia quyên góp).
- **Policy Confirmation Required:** Q-011: Xác nhận ranh giới các bài gây quỹ/tài trợ thuộc chiến dịch tình nguyện (4.3 vs 4.5) và Chủ nhật xanh.
- **Provenance Anchors (`12` total, train-only filtered dynamically per fold):**
  - `ANC_4_3_0020` [`core_semantic` | `POLICY_PDF`]: Hoạt động tình nguyện vì cộng đồng tình nguyện viên phục vụ xã hội Mùa hè xanh Xuân tình nguyện Chủ nhật xanh dọn vệ sinh môi trường Bữa cơm
  - `ANC_4_3_0021` [`core_semantic` | `POLICY_PDF`]: Tuyển tình nguyện viên công tác xã hội đi thực tế giúp đỡ trẻ em vùng cao người khó khăn nghĩa trang liệt sĩ
  - `ANC_4_3_0056` [`typical_example` | `UFAM_0678`]: HOẠT ĐỘNG TÌNH NGUYỆN “VƯỢT NẮNG” - HĂNG HÁI SỨC TRẺ, TRAO TẶNG YÊU THƯƠNG Bạn đang tìm kiếm một kế hoạch cho những ngày hè? Bạn đang muốn t
  - `ANC_4_3_0057` [`typical_example` | `UFAM_0729`]: [BỮA CƠM YÊU THƯƠNG][GIỚI THIỆU ĐỊA ĐIỂM] Qua lăng kính cuộc sống, Sài Gòn phồn hoa trong ánh nhìn bạn mang dáng dấp gì? Một nơi với buổi sớ
  - `ANC_4_3_0058` [`typical_example` | `UFAM_0673`]: BƯỚC CHÂN YÊU THƯƠNG - TUYỂN CỘNG TÁC VIÊN TÌNH NGUYỆN Tháng 5 này, Bước Chân Yêu Thương chính thức quay trở lại mang đến chuyến xe đầy ắp t
  - `ANC_4_3_0059` [`typical_example` | `UFAM_0731`]: Đoàn khoa - Liên Chi Hội khoa Hóa học ĐH.KHTN - Hành trình Hồn thiêng dân tộc. [HỒN THIÊNG DÂN TỘC] – NƠI THỜI GIAN NGƯNG LẠI, NƠI LÒNG BIẾT

### Criterion `4.5` (`C4`) — Tham gia các hoạt động quyên góp do các tổ chức, đơn vị trong trường hoặc ngoài trường phát động

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các hoạt động quyên góp do các tổ chức, đơn vị trong trường hoặc ngoài trường phát động
- **Operational Semantic Description:** Hoạt động quyên góp, gây quỹ cộng đồng do các tổ chức, đơn vị trong hoặc ngoài trường phát động (đóng góp hiện kim, mua sản phẩm gây quỹ, quyên góp sách cũ, quần áo, nhu yếu phẩm vì mục đích từ thiện/xã hội).
- **Inclusion Rules:**
  - Chiến dịch quyên góp hiện kim (VD: chiến dịch gây quỹ 26K/30K), quyên góp sách cũ/đồ dùng, workshop làm sản phẩm bán gây quỹ từ thiện, kêu gọi ủng hộ vùng khó khăn.
- **Exclusion Rules:**
  - Không bao gồm chiến dịch lao động tình nguyện thực địa kéo dài không có yếu tố quyên góp của người tham dự (thuộc 4.3).
  - Không bao gồm workshop kỹ năng/nghệ thuật giải trí thu phí thuần túy không phải gây quỹ từ thiện (thuộc 3.5).
- **Boundary Rules:**
  - 4.5 vs 4.3: 4.5 tập trung vào hành động đóng góp tài chính/vật phẩm (quyên góp, mua đồ gây quỹ, ủng hộ); 4.3 là tham gia trực tiếp với tư cách tình nguyện viên lao động cộng đồng.
  - 4.5 vs 3.5: Nếu có chữ 'Workshop' hoặc 'Đêm nhạc' kết hợp 'Gây quỹ / Quyên góp' vì cộng đồng/từ thiện, mục đích cộng đồng quyên góp phân biệt nó với sinh hoạt phong trào 3.5.
- **Insufficient Evidence / Abstention Guidance:** Khi workshop vừa bán vé giải trí vừa trích phần trăm gây quỹ hoặc bài tuyển TNV gây quỹ (4.3 vs 4.5), chuyển NEEDS_REVIEW nếu thiếu mục tiêu đóng góp rõ ràng.
- **Provenance Anchors (`10` total, train-only filtered dynamically per fold):**
  - `ANC_4_5_0022` [`core_semantic` | `POLICY_PDF`]: Hoạt động quyên góp gây quỹ từ thiện đóng góp hiện kim sách vở quần áo nhu yếu phẩm ủng hộ đồng bào trẻ em trạm cứu hộ động vật
  - `ANC_4_5_0062` [`typical_example` | `UFAM_0817`]: Đội Sinh Viên Tình Nguyện Khoa Hóa - Workshop Gây Quỹ - Clay Your Dreams. [WORKSHOP GÂY QUỸ - CLAY YOUR DREAMS] ”Clay Your Dreams” - Worksho
  - `ANC_4_5_0063` [`typical_example` | `UFAM_0760`]: Open Heart Club - Chương trình Gây quỹ Trạm cứu hộ Động vật. || English caption below || “ Hành động nhỏ, ý nghĩa lớn” Mỗi bàn chân đều mang
  - `ANC_4_5_0064` [`typical_example` | `UFAM_0758`]: CLB Thư viện Trẻ - Chiến dịch gây quỹ “26K – Một ánh đèn nhỏ, ngàn nguyện ước xa”. [HTTT] [PHÁT ĐỘNG] CHIẾN DỊCH GÂY QUỸ “26K – MỘT ÁNH ĐÈN 
  - `ANC_4_5_0065` [`typical_example` | `UFAM_0824`]: Câu lạc bộ Sách - Chương trình quyên góp Tủ sách yêu thương. CHO ĐI LÀ KHỞI ĐẦU - GÓP SÁCH CŨ, MỞ HÀNH TRÌNH MỚI Hé lô các "mọt sách" chính 
  - `ANC_4_5_0066` [`typical_example` | `UFAM_0783`]: Doanh nghiệp Xã hội Ước Mơ Vùng Biên - Chiến dịch Dệt sắc Vùng biên 2026. 10.000 ĐỒNG Ở PHỐ MUA ĐƯỢC GÌ, VÀ 10.000 ĐỒNG TẠO RA SINH KẾ GÌ CH

### Criterion `4.6` (`C4`) — Tham gia các cuộc thi, chương trình tuyên truyền về Hiến pháp và các văn bản luật, đẩy lùi tệ nạn, phòng chống dịch bệnh các cấp hoặc do chính quyền, đoàn thể nơi cư trú phát động và tổ chức

- **`event_matchable`:** `True`
- **Official Text (`res/drl2025.pdf`):** Tham gia các cuộc thi, chương trình tuyên truyền về Hiến pháp và các văn bản luật, đẩy lùi tệ nạn, phòng chống dịch bệnh các cấp hoặc do chính quyền, đoàn thể nơi cư trú phát động và tổ chức
- **Operational Semantic Description:** Cuộc thi, chương trình tuyên truyền về Hiến pháp và các văn bản quy phạm pháp luật, phòng chống tệ nạn xã hội, phòng chống dịch bệnh các cấp hoặc do chính quyền, đoàn thể nơi cư trú tổ chức.
- **Inclusion Rules:**
  - Chương trình hoặc cuộc thi tuyên truyền Hiến pháp, luật, chính sách BHXH/BHYT, phòng chống ma túy/tệ nạn xã hội, phòng chống dịch bệnh.
- **Exclusion Rules:**
  - Không bao gồm tuyên truyền lừa đảo an ninh mạng thông thường nếu được CTSV xếp vào phong trào 3.5 (cần xác nhận Q-005), hoặc cuộc thi Mác-Lênin/lịch sử/văn nghệ thuộc 3.1.
- **Boundary Rules:**
  - 4.6 vs 3.1/3.5 (Q-005): Phân biệt theo mục đích tuyên truyền Hiến pháp/văn bản luật/tệ nạn/dịch bệnh trong cộng đồng (4.6) với thi kiến thức chính trị-lịch sử (3.1) hoặc kỹ năng công dân số phong trào (3.5).
- **Insufficient Evidence / Abstention Guidance:** Sample hiện chỉ có 1 mẫu (VssID/BHXH/BHYT); các cuộc thi pháp luật tại trường (Unlock the Rules ở 3.1, Sinh viên hiểu luật ở 3.5) cần CTSV chốt ranh giới Q-005.
- **Provenance Anchors (`2` total, train-only filtered dynamically per fold):**
  - `ANC_4_6_0023` [`core_semantic` | `POLICY_PDF`]: Cuộc thi chương trình tuyên truyền Hiến pháp văn bản pháp luật bảo hiểm y tế BHXH đẩy lùi tệ nạn xã hội phòng chống dịch bệnh tại trường hoặ
  - `ANC_4_6_0116` [`typical_example` | `UFAM_0830`]: Hội thi tuyên truyền chính sách BHXH tự nguyện, BHYT hộ gia đình và ứng dụng VssID

### Criterion `6.4` (`P`) — Không tham gia đầy đủ tuần sinh hoạt công dân đầu khóa, đầu năm học và cuối khóa

- **`event_matchable`:** `None`
- **Official Text (`res/drl2025.pdf`):** Không tham gia đầy đủ tuần sinh hoạt công dân đầu khóa, đầu năm học và cuối khóa: - Không tham gia đủ nội dung theo yêu cầu (- 20 điểm/đợt); - Tham gia đầy đủ nhưng không làm bài thu hoạch / làm bài thu hoạch không đạt (- 10 điểm/đợt)
- **Operational Semantic Description:** Mục trừ điểm liên quan đến việc không tham gia đầy đủ hoặc không đạt bài thu hoạch Tuần sinh hoạt công dân đầu khóa, đầu năm học và cuối khóa.
- **Policy Confirmation Required:** Criterion 6.4 has event_matchable=null in Rubric V2 (Q-002/Q-003/Q-004); kept null pending CTSV policy decision.

