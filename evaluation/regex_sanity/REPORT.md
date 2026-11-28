# Regex, Grounding & DB Sanity Evaluation Report

- **Generated at:** `2026-11-28T20:50:54+07:00`
- **Runtime:** `7.9 ms` (0 LLM / network calls)
- **Score:** **24 PASS / 21 FAIL** (45 checks)

## Summary by Suite

| Suite | Passed | Failed | Total |
| :--- | ---: | ---: | ---: |
| `1_prefilter` | 11 | 2 | 13 |
| `2_geocoder` | 8 | 4 | 12 |
| `3_heuristics` | 1 | 9 | 10 |
| `4_deduplicator` | 3 | 0 | 3 |
| `5_db_audit` | 1 | 6 | 7 |

## Failed Checks to Fix

| Suite | Check | Expected | Actual | Detail |
| :--- | :--- | :--- | :--- | :--- |
| `1_prefilter` | `trap_congrats_honor_roll` | `is_candidate=False` | `is_candidate=True` | qualified:strong_event_signal (cuoc thi) |
| `1_prefilter` | `trap_behind_scenes_with_copy_pasted_footer` | `is_candidate=False` | `is_candidate=True` | qualified:strong_event_signal (cuoc thi) |
| `2_geocoder` | `cs1_prefix_trap_227` | `'10.762622,106.682172'` | `'10.875809,106.799178'` | school_rule:Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM - Cơ sở 2 (Linh Trung / Đông Hòa) \| loc='Cơ sở 227 Nguyễn Văn Cừ, Quận 5' |
| `2_geocoder` | `cs1_hall_i_227` | `'10.762622,106.682172'` | `'10.875809,106.799178'` | school_rule:Trường ĐH Khoa học Tự nhiên, ĐHQG-HCM - Cơ sở 2 (Linh Trung / Đông Hòa) \| loc='Hội trường I, Cơ sở 227 Nguyễn Văn Cừ, TP.HCM' |
| `2_geocoder` | `suffix_guard_vinh_long` | `no forced ', Thành phố Hồ Chí Minh' suffix` | `candidates=['Trường THCS Phú Khánh, huyện Thạnh Phú, tỉnh Vĩnh Long, Thành phố Hồ Chí Minh', 'Trường THCS Phú Khánh, huyện Thạnh Phú, tỉnh Vĩnh Long']` |  |
| `2_geocoder` | `suffix_guard_vung_tau` | `no forced ', Thành phố Hồ Chí Minh' suffix` | `candidates=['Biển Hồ Cốc, Xã Xuyên Mộc, Bà Rịa - Vũng Tàu, Thành phố Hồ Chí Minh', 'Biển Hồ Cốc, Xã Xuyên Mộc, Bà Rịa - Vũng Tàu']` |  |
| `3_heuristics` | `pronoun_ai_no_false_topic` | `'AI' not in topics` | `topics=['AI', 'thiện nguyện']` |  |
| `3_heuristics` | `school_name_no_khoa_hoc_pollution` | `'khoa học' not injected solely from university name` | `topics=['khoa học', 'văn nghệ', 'cộng đồng']` |  |
| `3_heuristics` | `sinh_vien_no_cong_dong_inflation` | `'cộng đồng' not injected solely from 'sinh viên'` | `topics=['khoa học', 'văn nghệ', 'cộng đồng']` |  |
| `3_heuristics` | `controlled_vocab_enforced` | `all topics in ALLOWED_TOPICS and formats in ALLOWED_FORMATS` | `invalid_topics=['văn hóa'], invalid_formats=['ngoại khóa']` |  |
| `3_heuristics` | `keywords_exclude_raw_urls` | `no URL strings in keywords` | `keywords=['workshop', 'https://forms.gle/abc123', 'kỹ năng']` |  |
| `3_heuristics` | `registration_url_grounded_in_post_text` | `'https://forms.gle/REAL_FORM_1'` | `'https://forms.gle/LEAKED_FROM_ITEM_2'` |  |
| `3_heuristics` | `inverted_reg_end_after_event_start_handled` | `reg_end_datetime cleared or <= event_start_datetime` | `reg_end=2026-11-17T23:59:00+07:00, event_start=2026-10-19T08:00:00+07:00` |  |
| `3_heuristics` | `fallback_reg_start_from_published_at` | `'2026-11-01T10:00:00+07:00'` | `None` |  |
| `3_heuristics` | `fallback_reg_end_from_event_start` | `'2026-11-20T14:00:00+07:00'` | `None` |  |
| `5_db_audit` | `db_cs1_227_misgeocoded_to_cs2` | `0 rows` | `14/116 rows` | sample_ids=[7, 8, 23, 24, 30, 31, 37, 44, 46, 47] |
| `5_db_audit` | `db_false_AI_topic_without_ai_mention` | `0 rows` | `13/116 rows` | sample_ids=[11, 46, 48, 49, 53, 57, 73, 76, 87, 90] |
| `5_db_audit` | `db_raw_urls_in_keywords` | `0 rows` | `19/116 rows` | sample_ids=[1, 3, 4, 5, 18, 21, 22, 32, 34, 35] |
| `5_db_audit` | `db_out_of_vocab_topic_or_format` | `0 rows` | `6/116 rows` | sample_ids=[68, 98, 100, 108, 109, 110] |
| `5_db_audit` | `db_reg_end_after_event_start` | `0 rows` | `13/116 rows` | sample_ids=[24, 27, 54, 58, 60, 72, 74, 75, 76, 80] |
| `5_db_audit` | `db_invalid_rubric_max_credit_json` | `0 rows` | `1/116 rows` | sample_ids=[1] |

## Read-Only `drl_database.db` Audit (116 events)

| Anomaly | Count | Sample Event IDs |
| :--- | ---: | :--- |
| `db_cs1_227_misgeocoded_to_cs2` | 14 | `[7, 8, 23, 24, 30, 31, 37, 44, 46, 47, 48, 49, 85, 87]` |
| `db_online_events_with_coordinate` | 0 | `[]` |
| `db_false_AI_topic_without_ai_mention` | 13 | `[11, 46, 48, 49, 53, 57, 73, 76, 87, 90, 94, 96, 109]` |
| `db_raw_urls_in_keywords` | 19 | `[1, 3, 4, 5, 18, 21, 22, 32, 34, 35, 36, 86, 87, 90, 91]` |
| `db_out_of_vocab_topic_or_format` | 6 | `[68, 98, 100, 108, 109, 110]` |
| `db_reg_end_after_event_start` | 13 | `[24, 27, 54, 58, 60, 72, 74, 75, 76, 80, 81, 112, 114]` |
| `db_invalid_rubric_max_credit_json` | 1 | `[1]` |
