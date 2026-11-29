# Extraction & Classification Evaluation (`evaluation/`)

## Why `evaluation/` Is Separate from `tests/`

- **`tests/` (Software Unit Tests):** Fast, mocked CI checks proving that Python functions, schemas, and DB adapters run without crashing on synthetic inputs. They cannot catch real Vietnamese regex traps (`"Cơ sở 227"` matching CS2 Linh Trung, `\bai\b` matching `"ai"`), cross-item LLM URL leakage, or data-leakage bias.
- **`evaluation/` (Empirical Quality & Reliability):** Benchmarks deterministic rules, grounding checks, end-to-end extraction, deduplication/lifecycle updates, and downstream Module 3 (`CLF`) accuracy against **frozen, split datasets** — organized into modular subfolders where each benchmark owns its runner script, exported `results.csv`, and Markdown `REPORT.md`.

---

## Modular Folder Structure

```text
evaluation/
├── README.md
├── datasets/                          # Frozen JSON datasets (dev_001_100, dedup_101_150, test_151_250)
├── regex_sanity/
│   ├── eval_regex_sanity.py           # Zero-cost prefilter, geocoder, heuristics & read-only DB sanity traps
│   └── REPORT.md                      # Generated pass/fail matrix & DB anomaly counts
├── extraction_bench/
│   ├── eval_extraction_bench.py       # End-to-end ExtractionPipeline Precision/Recall/F1 + CSV + anomalies
│   ├── results.csv                    # UTF-8-BOM CSV for Excel / Google Sheets manual review
│   └── REPORT.md                      # Generated confusion matrix, completeness & failure table
└── dedup_bench/
    ├── eval_dedup_bench.py            # Sequential NEW/DUPLICATE/UPDATE/CANCEL + notification benchmark
    ├── results.csv                    # UTF-8-BOM CSV sequence trace
    └── REPORT.md                      # Generated per-action metrics & trace
└── email_ingestion_sanity/
    ├── fixtures.json                  # Shared language-agnostic email privacy & parsing fixtures
    ├── eval_email_ingestion_sanity.py # Zero-cost email_ingestion regex, HTML/URL, hash & query checks
    └── REPORT.md                      # Generated pass/fail matrix & failure diagnostics
```

*(Planned next modular subfolder after these fixes are committed: `description_clf/` + standalone `json_to_csv` helper if needed for Tân's raw dumps.)*

---

## How to Run Each Benchmark

Run from `/Users/son/Documents/PythonAPI/everyone directory`:

```bash
# 1. Zero-cost regex, grounding & read-only drl_database.db audit
python3 evaluation/regex_sanity/eval_regex_sanity.py --report-only

# 2. End-to-end ExtractionPipeline benchmark (offline heuristic smoke test, or real dataset + LLM)
python3 evaluation/extraction_bench/eval_extraction_bench.py --smoke --mode heuristic
python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/test_151_250.json --mode llm

# 3. Sequential Deduplication, Update, Soft-Cancel & Notification benchmark
python3 evaluation/dedup_bench/eval_dedup_bench.py --smoke
python3 evaluation/dedup_bench/eval_dedup_bench.py --input evaluation/datasets/dedup_101_150.json

# 4. Zero-cost email_ingestion privacy, HTML/URL, hash & provider query checks
python3 evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py --report-only
```

---

## Expected Frozen Dataset Schema (`datasets/*.json`)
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
