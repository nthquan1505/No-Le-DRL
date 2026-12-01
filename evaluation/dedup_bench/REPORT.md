# Deduplication & Lifecycle Benchmark Report

- **Generated at:** `2026-12-01T12:38:01+07:00`
- **Dataset:** `built-in smoke sequence (8 items)` (8 sequential items)
- **Runtime:** `5.4 ms`
- **Overall Action Accuracy:** **100.0%** (8/8 full lifecycle assertions passed)

## Per-Action Metrics

| Action | Support | Precision | Recall | F1 |
| :--- | ---: | ---: | ---: | ---: |
| `created` | 3 | 100.0% | 100.0% | 100.0% |
| `duplicate` | 2 | 100.0% | 100.0% | 100.0% |
| `updated` | 2 | 100.0% | 100.0% | 100.0% |
| `cancelled` | 1 | 100.0% | 100.0% | 100.0% |

## Sequence Trace

| Sample ID | GT Action | Pred Action | Event ID | Changed Fields | Notifs | Status |
| :--- | :--- | :--- | ---: | :--- | ---: | :--- |
| `seq_01_initial_create` | `created` | `created` | `1` | `*` | 0 | **PASS** |
| `seq_02_same_post_url_dup` | `duplicate` | `duplicate` | `1` | `-` | 0 | **PASS** |
| `seq_03_cross_channel_email_dup` | `duplicate` | `duplicate` | `1` | `-` | 0 | **PASS** |
| `seq_04_deadline_extension_update` | `updated` | `updated` | `1` | `reg_end_datetime` | 1 | **PASS** |
| `seq_05_reschedule_date_and_room` | `updated` | `updated` | `1` | `event_start_datetime, location` | 1 | **PASS** |
| `seq_06_soft_cancellation` | `cancelled` | `cancelled` | `1` | `is_cancelled` | 1 | **PASS** |
| `seq_07_series_episode_10` | `created` | `created` | `2` | `*` | 0 | **PASS** |
| `seq_08_series_episode_12_no_collision` | `created` | `created` | `3` | `*` | 0 | **PASS** |
