# Extraction Benchmark Report

- **Generated at:** `2026-11-30T19:04:43+07:00`
- **Dataset:** `built-in smoke (8 samples)` (8 items)
- **Mode:** `heuristic` | **Runtime:** `7.7 ms`

## Metrics Summary

| Metric | Value |
| :--- | ---: |
| **Binary Precision (`is_event`)** | 100.0% |
| **Binary Recall (`is_event`)** | 100.0% |
| **Binary F1 (`is_event`)** | 100.0% |
| **False-Positive Rate (FPR)** | 0.0% |
| **4-Class Accuracy** | 100.0% (8/8) |
| **Confusion (`TP / FP / FN / TN`)** | `5 / 0 / 0 / 3` |

## Anomaly Flags Observed

| Anomaly Flag | Count |
| :--- | ---: |
| `missing_vi_diacritics_in_desc` | 1 |

## Field Completeness (Predicted Events)

| Field | Populated % |
| :--- | ---: |
| `title` | 100.0% |
| `description` | 100.0% |
| `event_start_datetime` | 100.0% |
| `reg_start_datetime` | 100.0% |
| `reg_end_datetime` | 100.0% |
| `location` | 80.0% |
| `coordinate` | 60.0% |
| `registration_url` | 100.0% |
| `fee` | 0.0% |
| `award` | 0.0% |
| `topic` | 100.0% |
| `format` | 100.0% |

## Per-Item Results

| ID | GT Class | Pred Class | Action | Title | Coordinate | Anomalies |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `smoke_001` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Workshop Kỹ năng Phỏng vấn IT 2026 | `10.762622,106.682172` | `-` |
| `smoke_002` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Academic Seminar on Agentic AI | `-` | `missing_vi_diacritics_in_desc` |
| `smoke_003` | `new_or_active_event` | `new_or_active_event` (OK) | `created` | Chiến dịch Tình nguyện Mùa Thu 2026 | `-` | `-` |
| `smoke_004` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `smoke_005` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `smoke_006` | `not_event` | `not_event` (OK) | `ignored` |  | `-` | `-` |
| `smoke_007` | `event_update` | `event_update` (OK) | `updated` | Workshop Kỹ năng Phỏng vấn IT 2026 | `10.762622,106.682172` | `-` |
| `smoke_008` | `event_cancellation` | `event_cancellation` (OK) | `cancelled` | Workshop Kỹ năng Phỏng vấn IT 2026 | `10.762622,106.682172` | `-` |
