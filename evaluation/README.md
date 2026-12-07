# Extraction & Classification Evaluation (`evaluation/`)

## Why `evaluation/` Is Separate from `tests/`

- **`tests/` (Software Unit Tests):** Fast, mocked CI checks proving that Python functions, schemas, and DB adapters run without crashing on synthetic inputs. They cannot catch real Vietnamese regex traps (`"Cơ sở 227"` matching CS2 Linh Trung, `\bai\b` matching `"ai"`), cross-item LLM URL leakage, or data-leakage bias.
- **`evaluation/` (Empirical Quality & Reliability):** Benchmarks deterministic rules, grounding checks, end-to-end extraction, deduplication/lifecycle updates, and downstream Module 3 (`CLF`) accuracy against **frozen, split datasets** — organized into modular subfolders where each benchmark owns its runner script, exported `results.csv`, and Markdown `REPORT.md`.

---

## Modular Folder Structure

```text
evaluation/
├── README.md
├── datasets/                          # Frozen JSON datasets (dev_001_100.json, dedup_101_150, test_151_250)
│   └── build_from_posts.py            # Converts posts/sample_001..100 + posts/non_event.txt -> dev_001_100.json
├── regex_sanity/
│   ├── eval_regex_sanity.py           # Zero-cost prefilter, geocoder, heuristics & read-only DB sanity traps
│   └── REPORT.md                      # Generated pass/fail matrix & DB anomaly counts
├── extraction_bench/
│   ├── eval_extraction_bench.py       # End-to-end ExtractionPipeline Precision/Recall/F1 + CSV + anomalies
│   ├── compare_before_after.py        # Before (4267a86) vs. After (HEAD) diff benchmark on dev_001_100.json
│   ├── results.csv                    # UTF-8-BOM CSV for Excel / Google Sheets manual review
│   ├── REPORT.md                      # Generated confusion matrix, completeness & failure table
│   └── BEFORE_AFTER_POSTS_REPORT.md   # Before/After comparison report on 100 labeled posts (+ 150 unlabeled shift)
└── dedup_bench/
    ├── eval_dedup_bench.py            # Sequential NEW/DUPLICATE/UPDATE/CANCEL + notification benchmark
    ├── results.csv                    # UTF-8-BOM CSV sequence trace
    └── REPORT.md                      # Generated per-action metrics & trace
└── email_ingestion_sanity/
    ├── fixtures.json                  # Shared language-agnostic email privacy & parsing fixtures
    ├── eval_email_ingestion_sanity.py # Zero-cost email_ingestion regex, HTML/URL, hash & query checks
    └── REPORT.md                      # Generated pass/fail matrix & failure diagnostics
└── db_fp_audit/
    ├── eval_db_fp_audit.py            # Read-only pre-filter FP audit across all rows in drl_database.db
    ├── results.csv                    # UTF-8-BOM CSV for Excel / Google Sheets manual GT labeling
    └── REPORT.md                      # Generated pass/flag breakdown & suspect tables
└── url_safety_bench/
    ├── eval_url_safety_bench.py       # Tier 1/2A traps, live Safe Browsing test URLs & real-world FPR audit
    ├── results.csv                    # UTF-8-BOM CSV across dev_001_100 + drl_database.db URLs
    └── REPORT.md                      # Generated adversarial, Safe Browsing & Tier 2C trust report
```

*(Planned next modular subfolder after these fixes are committed: `description_clf/` + standalone `json_to_csv` helper if needed for Tân's raw dumps.)*

---

## How to Run Each Benchmark

Run from `/Users/son/Documents/PythonAPI/everyone directory`:

```bash
# 1. Zero-cost regex, grounding & read-only drl_database.db audit
python3 evaluation/regex_sanity/eval_regex_sanity.py --report-only

# 2. End-to-end ExtractionPipeline benchmark (offline heuristic smoke/dev dataset, or real dataset + LLM)
python3 evaluation/extraction_bench/eval_extraction_bench.py --smoke --mode heuristic
python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/dev_001_100.json --mode heuristic
python3 evaluation/extraction_bench/compare_before_after.py
python3 evaluation/extraction_bench/eval_extraction_bench.py --input evaluation/datasets/test_151_250.json --mode llm

# 3. Sequential Deduplication, Update, Soft-Cancel & Notification benchmark
python3 evaluation/dedup_bench/eval_dedup_bench.py --smoke
python3 evaluation/dedup_bench/eval_dedup_bench.py --input evaluation/datasets/dedup_101_150.json

# 4. Zero-cost email_ingestion privacy, HTML/URL, hash & provider query checks
python3 evaluation/email_ingestion_sanity/eval_email_ingestion_sanity.py --report-only

# 5. Read-only false-positive audit on existing drl_database.db rows
python3 evaluation/db_fp_audit/eval_db_fp_audit.py

# 6. URL Safety benchmark (Tier 1/2A traps, live Safe Browsing test URLs & real-world FPR audit)
python3 evaluation/url_safety_bench/eval_url_safety_bench.py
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
