# Regex, Grounding & DB Sanity Evaluation Report

- **Generated at:** `2026-11-30T19:36:49+07:00`
- **Runtime:** `5.1 ms` (0 LLM / network calls)
- **Score:** **45 PASS / 0 FAIL** (45 checks)

## Summary by Suite

| Suite | Passed | Failed | Total |
| :--- | ---: | ---: | ---: |
| `1_prefilter` | 13 | 0 | 13 |
| `2_geocoder` | 12 | 0 | 12 |
| `3_heuristics` | 10 | 0 | 10 |
| `4_deduplicator` | 3 | 0 | 3 |
| `5_db_audit` | 7 | 0 | 7 |

## Failed Checks to Fix

All sanity checks passed.

## Read-Only `drl_database.db` Audit (116 events)

| Anomaly | Count | Sample Event IDs |
| :--- | ---: | :--- |
| `db_cs1_227_misgeocoded_to_cs2` | 0 | `[]` |
| `db_online_events_with_coordinate` | 0 | `[]` |
| `db_false_AI_topic_without_ai_mention` | 0 | `[]` |
| `db_raw_urls_in_keywords` | 0 | `[]` |
| `db_out_of_vocab_topic_or_format` | 0 | `[]` |
| `db_reg_end_after_event_start` | 0 | `[]` |
| `db_invalid_rubric_max_credit_json` | 0 | `[]` |
