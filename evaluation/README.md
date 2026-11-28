# Extraction & Classification Evaluation (`evaluation/`)

## Why `evaluation/` Is Separate from `tests/`

- **`tests/` (Software Unit Tests):** Fast, mocked CI checks proving that Python functions, schemas, and DB adapters execute without crashing when given synthetic inputs. Mocked unit tests *cannot* detect real Vietnamese regex misfires (`"Cơ sở 227"` matching CS2 Linh Trung, `\bai\b` matching the pronoun `"ai"`), cross-item LLM URL leakage, or data-leakage bias.
- **`evaluation/` (Empirical Quality & Reliability):** Benchmarks deterministic rules, grounding checks, real LLM extraction output, deduplication pairs, and downstream Module 3 (`CLF`) accuracy against **frozen, held-out real datasets** — preventing the "tune on 001–100 and grade on 001–100" overfitting trap.

---

## Current Components (Modular Slice 1)

| Path | Purpose & Justification | Cost / Speed |
| :--- | :--- | :--- |
| `datasets/.gitkeep` | Tracks the frozen dataset directory. Intended splits:<br>• `dev_001_100.json` — Error-analysis & rule/prompt development (`001–100`).<br>• `dedup_101_150.json` — Event update / duplicate / cancellation pairing (`101–150`).<br>• `test_151_250.json` — Strictly **held-out** unbiased benchmark (`151–250`). | Offline JSON files |
| [`eval_regex_sanity.py`](file:///Users/son/Documents/PythonAPI/everyone%20directory/evaluation/eval_regex_sanity.py) | Zero-LLM-cost diagnostic runner testing 5 adversarial suites:<br>1. **Pre-filter (`prefilter.py`):** Recaps, copy-pasted footers, admin notices, scholarships, lifecycle overrides.<br>2. **Geocoder (`geocoder.py`):** CS1 vs. CS2 prefix traps, online/Fanpage leaks, out-of-province HCMC suffix, known campuses.<br>3. **Heuristics & Grounding (`heuristics.py`):** `\bai\b` false positives, school-name topic inflation, controlled vocab enforcement, URLs in keywords, cross-item `registration_url` grounding, chronological fallbacks & inversions.<br>4. **Deduplicator (`deduplicator.py`):** Bracket prefix stripping vs. series episode non-collision.<br>5. **Read-only `drl_database.db` audit:** Counts existing DB rows exhibiting those exact anomalies before & after fixes. | `< 1s`, `0` LLM / network calls |

### Expected Frozen Dataset Schema (`datasets/*.json`)
```json
[
  {
    "sample_id": "001",
    "source_type": "facebook",
    "source_name": "fit.hcmus",
    "published_at": "2026-11-10T10:00:00+07:00",
    "subject": "",
    "content": "Raw Facebook post or cleaned email body...",
    "post_url": "https://www.facebook.com/...",
    "images_url": [],
    "ground_truth": {
      "classification": "new_or_active_event",
      "is_event": true,
      "title": "...",
      "registration_url": "https://forms.gle/...",
      "notes": ""
    }
  }
]
```

---

## Planned Modular Additions (Deferred Until Slice 1 Review & Commit)

Once `eval_regex_sanity.py` findings are reviewed and extractor bugs are fixed sequentially, the next modular scripts to add here are:
1. `json_to_csv.py` — Converts Tân's extracted JSON outputs to UTF-8-BOM (`.csv`) for side-by-side manual grading in Excel / Google Sheets.
2. `eval_extraction_bench.py` — Runs `ExtractionPipeline` on `dev_001_100.json` / `test_151_250.json` to measure Precision, Recall, F1, schema compliance, and grounding rate.
3. `eval_dedup_bench.py` — Benchmarks duplicate / update / cancellation accuracy on `dedup_101_150.json`.
4. `eval_description_clf.py` — Evaluates whether LLM-generated `description` improves downstream Module 3 `ClassificationPipeline` accuracy.
