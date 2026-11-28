# Extraction Benchmark Report

- **Generated at:** `2026-11-28T20:51:59+07:00`
- **Dataset:** `built-in smoke (8 samples)` (8 items)
- **Mode:** `heuristic` | **Runtime:** `9.8 ms`

## Metrics Summary

| Metric | Value |
| :--- | ---: |
| **Binary Precision (`is_event`)** | 71.4% |
| **Binary Recall (`is_event`)** | 100.0% |
| **Binary F1 (`is_event`)** | 83.3% |
| **False-Positive Rate (FPR)** | 66.7% |
| **4-Class Accuracy** | 75.0% (6/8) |
| **Confusion (`TP / FP / FN / TN`)** | `5 / 2 / 0 / 1` |

## Anomaly Flags Observed

| Anomaly Flag | Count |
| :--- | ---: |
| `cs1_misgeocoded_to_cs2` | 3 |
| `false_AI_topic` | 1 |
| `missing_vi_diacritics_in_desc` | 1 |

## Field Completeness (Predicted Events)

| Field | Populated % |
| :--- | ---: |
| `title` | 100.0% |
| `description` | 100.0% |
| `event_start_datetime` | 85.7% |
| `reg_start_datetime` | 0.0% |
| `reg_end_datetime` | 42.9% |
| `location` | 71.4% |
| `coordinate` | 57.1% |
| `registration_url` | 85.7% |
| `fee` | 0.0% |
| `award` | 0.0% |
| `topic` | 85.7% |
| `format` | 100.0% |

## Per-Item Results

| ID | GT Class | Pred Class | Action | Title | Coordinate | Anomalies |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `smoke_001` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Workshop Kỹ năng Phỏng vấn IT 2026 | `10.875809,106.799178` | `cs1_misgeocoded_to_cs2` |
| `smoke_002` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Academic Seminar on Agentic AI | `-` | `missing_vi_diacritics_in_desc` |
| `smoke_003` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Chiến dịch Tình nguyện Mùa Thu 2026 | `-` | `false_AI_topic` |
| `smoke_004` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `smoke_005` | `not_event` | `new_or_active_event` (MISMATCH) | `created` | Xin chúc mừng Đội tuyển Olympic Tin học HCMUS | `-` | `-` |
| `smoke_006` | `not_event` | `new_or_active_event` (MISMATCH) | `created` | BEHIND THE FINAL STAGE | `10.762622,106.682172` | `-` |
| `smoke_007` | `event_update` | `event_update` (OK) | `updated` | Workshop Kỹ năng Phỏng vấn IT 2026 | `10.875809,106.799178` | `cs1_misgeocoded_to_cs2` |
| `smoke_008` | `event_cancellation` | `event_cancellation` (OK) | `cancelled` | Workshop Kỹ năng Phỏng vấn IT 2026 | `10.875809,106.799178` | `cs1_misgeocoded_to_cs2` |
