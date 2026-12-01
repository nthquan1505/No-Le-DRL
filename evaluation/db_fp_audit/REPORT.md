# Database False-Positive Audit Report (`drl_database.db`)

- **Generated at:** `2026-12-01T12:16:27+07:00`
- **Database (read-only):** `drl_database.db` (117 events)
- **Runtime:** `70.32 ms` (0 LLM / network calls)
- **Scope Caveat:** `drl_database.db` only contains previously accepted event summaries (no raw posts and no rejected negatives). This audit measures **potential false positives / precision drift** inside the DB, **not Recall**.

## Summary Metrics

| Check Mode | Passed (`is_candidate=True`) | Flagged / Rejected (`is_candidate=False`) | Pass Rate |
| :--- | ---: | ---: | ---: |
| **Strict (`title` + `description` only)** | 72 | 45 | 61.5% |
| **Enriched (`title` + `description` + stored date/location/reg URL)** | 114 | 3 | 97.4% |

## Breakdown by Audit Bucket

| Bucket | Count | Share | Meaning |
| :--- | ---: | ---: | :--- |
| `pass_both` | 72 | 61.5% | Passes updated pre-filter on both summary text and metadata |
| `rescued_by_stored_metadata` | 42 | 35.9% | Short DB summary lacked CTA/date, but passes once stored reg URL / date / location is included |
| `weak_signal_both` | 2 | 1.7% | Weak/insufficient event signals even with stored metadata — review manually |
| `fp_suspect_with_reg_url` | 0 | 0.0% | Triggered a non-event rule on summary text, overridden only because a stored reg URL existed |
| `strong_fp_suspect` | 1 | 0.9% | Disqualified by an explicit non-event rule (honor-roll, recap, admin notice, behind-the-scenes, pure job ad) even with stored metadata |

## Rejection Reasons (Strict Mode)

| Pre-filter Reason | Count |
| :--- | ---: |
| `disqualified:insufficient_event_signals` | 42 |
| `disqualified:corporate_job_posting` | 1 |
| `disqualified:recap_or_congrats` | 1 |
| `disqualified:scholarship_dossier_without_live_session` | 1 |

## Strong False-Positive Suspects (`strong_fp_suspect`) (1)

| Event ID | Title | Strict Reason | Enriched Reason | Reg URL | Event Date | Source |
| ---: | :--- | :--- | :--- | :---: | :---: | :--- |
| `52` | Ngày hội Truyền thống Khoa Môi trường 2026 | `disqualified:recap_or_congrats (vinh danh)` | `disqualified:recap_or_congrats (vinh danh)` | No | Yes | facebook (khoamoitruongkhtn) \| organizer: Khoa Môi trường - Trường Đại học Khoa học tự nhiên, ĐHQG-HCM |

## Non-Event Rule Triggered on Text (`fp_suspect_with_reg_url`) (0)

None.

## Weak-Signal Rows Even With Stored Metadata (`weak_signal_both`) (2)

| Event ID | Title | Strict Reason | Enriched Reason | Reg URL | Event Date | Source |
| ---: | :--- | :--- | :--- | :---: | :---: | :--- |
| `38` | SEE THE BIGGER PICTURE – SYSTEMS THINKING & STAKEHOLDER MANAGEMENT | `disqualified:corporate_job_posting` | `disqualified:corporate_job_posting` | Yes | Yes | facebook (doanhoihcmus) \| organizer: MT Mentoring 2026 phối hợp cùng Liên Chi hội Khoa Công nghệ Sinh học |
| `83` | [THI THỬ TOEIC] THI THỬ, TRẢI NGHIỆM THẬT | `disqualified:scholarship_dossier_without_live_session` | `disqualified:scholarship_dossier_without_live_session` | Yes | Yes | facebook (doankhoa.lienchihoi.hoahoc.khtn) \| organizer: Chi hội 25HOHTN và Chi hội 25HOH1 |

## Rescued by Stored Metadata (`rescued_by_stored_metadata`) (42)

| Event ID | Title | Strict Reason | Enriched Reason | Reg URL | Event Date | Source |
| ---: | :--- | :--- | :--- | :---: | :---: | :--- |
| `1` | THI THỬ TOEIC - 2 KỸ NĂNG NGHE VÀ ĐỌC | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (beeclub.khtn) \| organizer: CLB Sinh viên 5 Tốt, CLB Kỹ Năng, CLB Anh Văn BEE, Trung tâm Anh ngữ Ehouse |
| `7` | Trường hè FIT@HCMUS Summer School on Intelligent Agents and Agentic AI | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (fit.hcmus) \| organizer: Khoa Công nghệ Thông tin, Trường Đại học Khoa học tự nhiên, ĐHQG-HCM |
| `13` | Thi Thử TOEIC Cơ Sở Phường Chợ Quán | `disqualified:insufficient_event_signals (count=2)` | `qualified:keyword_density (count=4)` | No | Yes | facebook (doankhoalienchihoi.cntt.khtn) |
| `16` | Kỳ thi thử TOEIC | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoihcmus) |
| `17` | USCC \| Teacher Appreciation Tournament 2026 | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoihcmus) \| organizer: USCC |
| `24` | Buổi giới thiệu về các chương trình học bổng trường Đại học Quốc gia Seoul (Hàn Quốc) dành cho Sinh viên Việt Nam | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (fit.hcmus.hoatdong) |
| `28` | SẮC MÀU QUÂN NGŨ - NƠI NHỊP ĐẬP THANH XUÂN HÒA QUYỆN | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (fit.hcmus.hoatdong) \| organizer: FIT HCMUS |
| `29` | Chương trình Hành trang tân sinh viên khóa tuyển 2026 | `disqualified:insufficient_event_signals (count=0)` | `qualified:moderate_keywords_with_schedule_or_link (count=2)` | No | Yes | facebook (fit.hcmus.hoatdong) \| organizer: Khoa Công nghệ thông tin |
| `33` | Nghiên cứu Khoa học trong Kỷ nguyên AI: Đạo đức, Bản quyền, Dữ liệu và Sở hữu trí tuệ | `disqualified:insufficient_event_signals (count=0)` | `qualified:moderate_keywords_with_schedule_or_link (count=2)` | No | Yes | facebook (doanhoihcmus) \| organizer: Ban Tổ chức |
| `35` | Lớp Lý luận chính trị năm 2026 | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoihcmus) \| organizer: Đoàn trường Đại học Khoa học tự nhiên, ĐHQG-HCM |
| `36` | Lớp Phương pháp Nghiên cứu Khoa học 2026 | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doankhoa.lienchihoi.hoahoc.khtn) \| organizer: Đoàn khoa Hóa học |
| `42` | Hành trình đồng hành với sinh viên trong học tập - Chuyên đề 05 & 06 | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoihcmus) \| organizer: Đoàn thanh niên - Hội Sinh viên Trường Đại học Khoa học tự nhiên, ĐHQG-HCM |
| `43` | Đăng ký lịch khám sức khỏe định kỳ cho sinh viên đợt 1 năm 2026 | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (osa.hcmus) \| organizer: Trường ĐH KHTN, ĐHQG-HCM |
| `46` | Hội nghị Khoa học lần thứ XV - Tiểu ban Công nghệ Thông tin và Truyền thông (ICT) | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | email (Email Inbox) \| organizer: Tiểu ban Công nghệ thông tin và Truyền thông - Trường Đại học Khoa học tự nhiên, ĐHQG-HCM |
| `48` | Buổi giới thiệu về các chương trình PhD và hoạt động nghiên cứu của Nanyang Technological University (NTU), Singapore | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | email (Email Inbox) \| organizer: FIT.HCMUS |
| `53` | Chương trình Họp mặt kỷ niệm Ngày Nhà giáo Việt Nam 20/11 | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (truongdhbachkhoa) \| organizer: Trường Đại học Bách khoa |
| `58` | [🕹️ HOẠT ĐỘNG THỂ THAO ĐIỆN TỬ “LUNIX 2026” 🕹️] | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doankhoalienchihoi.cntt.khtn) \| organizer: Đoàn Khoa / Liên Chi Hội Khoa CNTT |
| `59` | Hành Trình Tự Nhiên 2026 - Chặng 2: Colors Of ASEAN | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doankhoalienchihoi.cntt.khtn) \| organizer: Đoàn Khoa / Liên Chi Hội Khoa CNTT |
| `61` | Đêm Nhạc Chào Đón Tân Sinh Viên: 'Đón Gió' | `disqualified:insufficient_event_signals (count=0)` | `qualified:moderate_keywords_with_schedule_or_link (count=2)` | No | Yes | facebook (doanhoihcmus) \| organizer: Đoàn khối cán bộ trẻ và Câu lạc bộ Âm nhạc Acousphys, Khoa Vật lý - Vật lý kỹ thuật, Trường Đại học Khoa học tự nhiên, ĐHQG-HCM |
| `64` | KỸ NĂNG ĐỊNH VỊ BẢN THÂN VÀ XÂY DỰNG THƯƠNG HIỆU CÁ NHÂN TRONG KỶ NGUYÊN SỐ | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoihcmus) \| organizer: Đoàn - Hội Khoa học Tự nhiên |
| `67` | [UITSPORTS2026] TẬP HỢP ĐỒNG ĐỘI - SẴN SÀNG KÉO CO! | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoikhmt) \| organizer: Khoa Khoa học Máy tính |
| `68` | [Hội trại Truyền thống khoa Khoa học Máy tính - CS2 - Connecting Our Hearts] - VÙNG LỘNG GIÓ | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doanhoikhmt) \| organizer: Khoa Khoa học Máy tính |
| `71` | Đăng ký tham quan Công ty TNHH Netcompany Việt Nam | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (tuoitre.uit) \| organizer: Công ty TNHH Netcompany Việt Nam |
| `75` | Hành trình Bản lĩnh – Hạt giống Xanh lần thứ II, năm 2026 | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (Tuổi trẻ Trường Đại học Khoa học tự nhiên) |
| `76` | Hoạt động kỹ năng số “Công dân số thông thái – Lướt mạng an toàn” | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (Đoàn khoa x Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật, ĐH KHTN TP.HCM) \| organizer: Đoàn khoa x Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật, ĐH KHTN TP.HCM và CLB Sinh viên 5 Tốt HCMUS |
| `84` | LẬP ĐỘI CHƠI TEAMBUILDING CÙNG NHÀ HỘI HÓA | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doankhoa.lienchihoi.hoahoc.khtn) \| organizer: Liên chi Hội Hóa học |
| `89` | Challenge “Unveiling the Secrets of the Americas” | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | No | facebook (Đoàn khoa x Liên chi Hội Khoa Vật lý - Vật lý Kỹ thuật, ĐH KHTN TP.HCM) |
| `91` | [36H KHÁC BIỆT MÙA 5 - NĂM 2026] | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doankhoa.lienchihoi.khoasinhhoc.dhkhtn) \| organizer: Liên chi Hội Khoa Sinh học - Công nghệ Sinh học |
| `92` | MICROBIOLOGY NOVA 2026 | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (doankhoa.lienchihoi.khoasinhhoc.dhkhtn) \| organizer: Đoàn Khoa & Liên Chi Hội Khoa Sinh Học - Công nghệ Sinh học ĐH KHTN |
| `95` | ẤM ÁP MÙA ĐÔNG - GIỚI THIỆU ĐỊA ĐIỂM THIỆN NGUYỆN | `disqualified:insufficient_event_signals (count=2)` | `qualified:keyword_density (count=3)` | No | Yes | facebook (1939999247162144) \| organizer: SAB |
| `97` | [CiEMC - GIAO LƯU ÂM NHẠC] TRỐN KHỎI DEADLINE, VỀ "DƯỚI HIÊN NHÀ" CÙNG CiEMC! | `disqualified:insufficient_event_signals (count=0)` | `qualified:moderate_keywords_with_schedule_or_link (count=2)` | No | Yes | facebook (nvhsvtphcm) \| organizer: CiEMC |
| `98` | DU KIỀU MỘNG NGUYỆT – KHÁM PHÁ TIẾNG LÒNG TRĂM NĂM | `disqualified:insufficient_event_signals (count=1)` | `qualified:keyword_density (count=3)` | No | Yes | facebook (Du Kiều Mộng Nguyệt) |
| `100` | GIAN HÀNG VĂN HÓA – KHÁM PHÁ NÉT ĐẸP TRUYỀN THỐNG, THỬ THÁCH TÀI NĂNG! | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (Đoàn Khoa - Liên Chi Hội Khoa Toán - Tin học HCMUS) |
| `101` | [THAM QUAN THƯ VIỆN] MỞ ĐĂNG KÝ THAM QUAN THƯ VIỆN CHUYẾN SỐ 2: THƯ VIỆN TRƯỜNG ĐẠI HỌC KINH TẾ - LUẬT | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | No | facebook (Câu lạc bộ Sách Trường Đại học Khoa học tự nhiên) |
| `102` | Phiên họp giả định Hội đồng Thanh niên năm 2026 | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | No | facebook (doanhoihcmus) \| organizer: Đoàn - Hội Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM |
| `103` | THI THỬ TOEIC 2 KỸ NĂNG – LISTENING & READING | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (CLB Kỹ năng – Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM) \| organizer: CLB Kỹ năng – Trường Đại học Khoa học Tự nhiên, ĐHQG-HCM và WESET English Center |
| `105` | PHÁT THUỐC TẨY GIUN ĐỢT 2 NĂM 2026 | `disqualified:insufficient_event_signals (count=2)` | `qualified:keyword_density (count=4)` | No | Yes | facebook (doanhoihcmus) \| organizer: Trường Đại học Khoa học tự nhiên, ĐHQG-HCM |
| `106` | CHÍNH THỨC CÔNG BỐ THỜI GIAN VÀ ĐỊA ĐIỂM VÒNG CHUNG KẾT LIÊN HOAN VỌNG CỔ VÀ CÁC CA KHÚC MANG ÂM HƯỞNG DÂN CA NĂM 2026 | `disqualified:insufficient_event_signals (count=2)` | `qualified:moderate_keywords_with_schedule_or_link (count=2)` | No | Yes | facebook (nvhsvtphcm) \| organizer: Nhà Văn hóa Sinh viên TP. Hồ Chí Minh |
| `107` | ĐẠI NHẠC HỘI BCONS BESTIVAL 2026 - NHẠC ĐA TẦNG, SỐNG ĐA BEST! | `disqualified:insufficient_event_signals (count=2)` | `qualified:keyword_density (count=4)` | No | Yes | facebook (nvhsvtphcm) \| organizer: Tập đoàn Bcons |
| `108` | Không gian trưng bày, giới thiệu và trải nghiệm trang phục dân tộc và trang phục truyền thống | `disqualified:insufficient_event_signals (count=1)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (nvhsvtphcm) \| organizer: Nhà Văn hóa Sinh viên TP. Hồ Chí Minh |
| `110` | SERIES “BẢN ĐỒ VĂN HÓA” - SỐ [12]: CÀ MAU | `disqualified:insufficient_event_signals (count=2)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | facebook (nvhsvtphcm) \| organizer: Nhà Văn hóa Sinh viên TP. Hồ Chí Minh |
| `117` | Bí quyết giúp sinh viên HCMUS lọt "mắt xanh" phòng QA/QC & R&D ngay từ vòng lọc CV | `disqualified:insufficient_event_signals (count=0)` | `qualified:strong_event_signal (link dang ky)` | Yes | Yes | email (Trung tâm Phát triển Thương hiệu và Kết nối Cộng đồng (U-SciHub) <U-SciHub@mso.hcmus.edu.vn>) |

## Manual Labeling Workflow

Open `evaluation/db_fp_audit/results.csv` in Excel or Google Sheets and fill `manual_gt_is_event` (`true` / `false`) to compute human-verified DB precision on all rows.
