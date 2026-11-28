# Regex, Grounding & DB Sanity Evaluation Report

- **Generated at:** `2026-11-28T21:25:31+07:00`
- **Runtime:** `7.3 ms` (0 LLM / network calls)
- **Score:** **39 PASS / 6 FAIL** (45 checks)

## Summary by Suite

| Suite | Passed | Failed | Total |
| :--- | ---: | ---: | ---: |
| `1_prefilter` | 13 | 0 | 13 |
| `2_geocoder` | 12 | 0 | 12 |
| `3_heuristics` | 10 | 0 | 10 |
| `4_deduplicator` | 3 | 0 | 3 |
| `5_db_audit` | 1 | 6 | 7 |

## Failed Checks to Fix

| Suite | Check | Expected | Actual | Detail |
| :--- | :--- | :--- | :--- | :--- |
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
