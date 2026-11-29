# Email Ingestion Regex & Privacy Sanity Report

- **Generated at:** `2026-11-29T15:40:04+07:00`
- **Fixtures:** `fixtures.json`
- **Runtime:** `4.1 ms` (0 OAuth / network / LLM calls)
- **Score:** **39 PASS / 2 FAIL** (41 checks)

## Summary by Suite

| Suite | Passed | Failed | Total |
| :--- | ---: | ---: | ---: |
| `1_sender_allowlist` | 7 | 0 | 7 |
| `2_privacy_and_keyword_gate` | 11 | 2 | 13 |
| `3_html_media_and_links` | 8 | 0 | 8 |
| `4_content_hash_and_date` | 5 | 0 | 5 |
| `5_provider_query_builders` | 4 | 0 | 4 |
| `6_filter_config_audit` | 4 | 0 | 4 |

## Failed Checks to Fix

| Suite | Check | Expected | Actual | Detail |
| :--- | :--- | :--- | :--- | :--- |
| `2_privacy_and_keyword_gate` | `trap_recap_with_copy_pasted_footer_cta` | `passed=False` | `passed=True` | reason=passed, matched_kw=['link đăng ký', 'cuộc thi'] |
| `2_privacy_and_keyword_gate` | `trap_honor_roll_without_chuc_mung_phrase` | `passed=False` | `passed=True` | reason=passed, matched_kw=['cuộc thi'] |
