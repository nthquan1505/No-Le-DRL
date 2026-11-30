# HCMUS DRL Isolated 3×3 Classification Benchmark (`evaluation/benchmark_3x3`)

## Purpose
This self-contained package evaluates the **9 combinations** of Sample-Branch and Rubric-Branch query text representations (`V1: Title`, `V2: Title + Description`, `V3: Title + Description + Format`) over the **unchanged production HCMUS DRL two-stage hierarchical kNN classification pipeline** and **Rubric v2**, using a leakage-safe grouped Train / Dev / Locked Test methodology.

## Architecture & Production Reuse
- **Zero Production Edits:** The package lives strictly under `evaluation/benchmark_3x3/` and writes outputs exclusively under `outputs/benchmark_3x3_v2/runs/<run_id>/`.
- **Reused Unchanged:** `SampleRetriever`, `RubricRetriever`, `HierarchicalTwoStageKNN`, score fusion weights, `ConfidenceAndDecisionHandler` thresholds and boundary guards (`Q10`, `3.3`, `1.9`), `build_classification_profile_text`, and `E5Embedder`.
- **Evaluation-Only Adapter:** `ProductionPipelineEvalAdapter` (`pipeline_adapter.py`) injects the Train-only sliced Sample index directly into `SampleRetriever` and runs Rubric v2 without opening `drl_database.db` or modifying any `src/` or `configs/` file.

## Directory Layout
```text
evaluation/benchmark_3x3/
├── README.md
├── VERSION
├── pyproject.toml
├── cli.py
├── config/
│   ├── benchmark_config.example.yaml
│   └── benchmark_config.yaml
├── benchmark_3x3/
│   ├── __init__.py
│   ├── cli.py
│   ├── config.py
│   ├── preflight.py
│   ├── artifact_inventory.py
│   ├── data_loader.py
│   ├── cohort.py
│   ├── event_family.py
│   ├── splitting.py
│   ├── leakage_audit.py
│   ├── sample_index.py
│   ├── query_builder.py
│   ├── query_embeddings.py
│   ├── pipeline_adapter.py
│   ├── benchmark_runner.py
│   ├── configuration_selection.py
│   ├── metrics.py
│   ├── error_analysis.py
│   ├── report.py
│   ├── integrity.py
│   └── schemas/
├── tests/
└── examples/
    └── example_run_commands.md
```

## Configuration Structure (`config/benchmark_config.yaml`)
- `paths`: explicit paths to Sample CSV, Sample metadata/embeddings, Rubric v2 YAML/prototypes/embeddings/metadata/embedding_config, production `classification_config.yaml`, and `output_root` (no silent fallback if a path is missing).
- `dataset.columns`: maps CSV column names (`record_id`, `title`, `description`, `format`, `label`, `organizer`, `role`, optional URLs/dates/pre-existing `event_family_id`). Set unavailable optional columns to `null`.
- `split`: `train_ratio` (0.70), `dev_ratio` (0.15), `test_ratio` (0.15), `random_seed` (42), `reuse_frozen_split_from` (`null` or prior run directory).
- `query_variants`: `["V1", "V2", "V3"]`.

## Input Artifact Requirements
1. Active Sample CSV (`dtype=str`; `Ma_Muc` values like `"3.10"` preserved verbatim as strings).
2. Precomputed Sample embeddings `.npy` (`float32`, L2-normalized, 384d) + `.parquet` metadata aligned 1:1 with CSV rows via `source_stt` / `record_id`.
3. Rubric v2 YAML (`criteria` list with `event_matchable` flags), prototypes `.jsonl`, `.npy` embeddings, `.parquet` metadata, and embedding config `.json`.

## Methodology
### Primary Cohort
Includes Sample rows whose `Ma_Muc` maps dynamically to a Rubric v2 criterion with `event_matchable: true` and has non-empty event text. Out-of-scope records (`event_matchable: false` / `null`, invalid labels) are logged to `cohort_exclusion_report.csv` and never treated as negative examples.

### Event-Family Grouping & Leakage Prevention
`event_family.py` groups records deterministically without looking at `Ma_Muc` or `Vai_Tro` using Union-Find across pre-supplied `event_family_id`, shared post/registration URLs, exact normalized titles, canonical edition stems (stripping years/semesters/edition numbers safely), and conservative fuzzy title/description matching. Same-event cross-role rows remain in the same family and partition. `leakage_audit.py` blocks freezing any split if any record ID, family ID, exact title, canonical stem, or high-confidence near-duplicate crosses partitions.

### Train / Dev / Locked Test & Sample Embeddings
- `splitting.py` assigns whole families using rare-first grouped stratification (`70/15/15`, fixed seed `42`).
- `sample_index.py` slices Train-only rows directly from existing `sample_embeddings.npy` without re-encoding, asserting bit-for-bit equality and 5 disjointness invariants.
- Because the production Sample corpus index uses title-only embeddings while Dev/Test queries evaluate `V1`, `V2`, and `V3`, any asymmetric pairing (e.g. `S-V2` against title-only Train corpus) is preserved unchanged and documented in `query_representation_audit.md`.

### Query Embedding Reuse & 3×3 Matrix
Dev/Test query embeddings are generated once per `(record_id, branch, variant, query_config_hash)` using `E5Embedder` (`query: ` added once, never doubled) and cached inside `<run_dir>/query_embeddings_cache/`.

| Config | Sample Branch | Rubric Branch |
|---|---|---|
| `E11` | `S-V1` (`title`) | `R-V1` (`title`) |
| `E12` | `S-V1` | `R-V2` |
| `E13` | `S-V1` | `R-V3` |
| `E21` | `S-V2` (`title_description`) | `R-V1` |
| `E22` | `S-V2` | `R-V2` |
| `E23` | `S-V2` | `R-V3` |
| `E31` | `S-V3` (`title_description_format`) | `R-V1` |
| `E32` | `S-V3` | `R-V2` |
| `E33` | `S-V3` | `R-V3` |

### Configuration Selection & Locked Test Protection
- `run-dev` runs all 9 configurations on `dev_queries.csv` (strictly gold-label-free) and computes `metrics_dev_all_runs.csv`.
- `select-config` requires an explicit operator `--config-id <E11-E33>` justified strictly on Dev metrics (`selected_configuration.json`, `configuration_selection.md`).
- `run-test` executes ONLY the selected configuration on `test_queries.csv`, logs `locked_test_access_log.json` (`status: CONSUMED`), blocks changing configs after Test consumption, and distinguishes exact reproduction (`--reproduce`).

## Environment Assumptions & Commands
- Working directory: repository root (`No-Le-DRL/`).
- Python environment: Anaconda Python containing `numpy`, `pandas`, `pyarrow`, `pyyaml`, `scikit-learn`, `torch`, `sentence_transformers`, `pytest`.

### Windows PowerShell Commands
```powershell
$PY = "C:\Users\Dell\anaconda3\python.exe"
$CFG = "evaluation/benchmark_3x3/config/benchmark_config.yaml"
$RUN = "2026-11-29_rubricv2_samplecurrent_seed42"

& $PY -m evaluation.benchmark_3x3.cli preflight --config $CFG
& $PY -m evaluation.benchmark_3x3.cli prepare --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli build-index --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli run-dev --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli select-config --config $CFG --run-id $RUN --config-id E11
& $PY -m evaluation.benchmark_3x3.cli run-test --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli verify-integrity --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli report --config $CFG --run-id $RUN
```

### Standard Bash / POSIX Shell Commands
```bash
CFG="evaluation/benchmark_3x3/config/benchmark_config.yaml"
RUN="2026-11-29_rubricv2_samplecurrent_seed42"

python -m evaluation.benchmark_3x3.cli preflight --config "$CFG"
python -m evaluation.benchmark_3x3.cli prepare --config "$CFG" --run-id "$RUN"
python -m evaluation.benchmark_3x3.cli build-index --config "$CFG" --run-id "$RUN"
python -m evaluation.benchmark_3x3.cli run-dev --config "$CFG" --run-id "$RUN"
python -m evaluation.benchmark_3x3.cli select-config --config "$CFG" --run-id "$RUN" --config-id E11
python -m evaluation.benchmark_3x3.cli run-test --config "$CFG" --run-id "$RUN"
python -m evaluation.benchmark_3x3.cli verify-integrity --config "$CFG" --run-id "$RUN"
python -m evaluation.benchmark_3x3.cli report --config "$CFG" --run-id "$RUN"
```

## Reproducing vs Starting a New Run
- **Reproduce an old run's exact split:** pass `--reuse-split-from outputs/benchmark_3x3_v2/runs/<old_run_id>` to `prepare` under a new `--run-id`. The CLI verifies the SHA-256 of the source dataset, `event_family_mapping.csv`, and `split_manifest.csv`, failing fast if anything changed.
- **Create a new run after dataset updates:** update `evaluation/benchmark_3x3/config/benchmark_config.yaml` with the new paths/columns and run `prepare` through `report` with a new `--run-id`.

## Output Artifacts (`outputs/benchmark_3x3_v2/runs/<run_id>/`)
Includes `production_baseline_snapshot.json`, `pipeline_reuse_inventory.md`, `artifact_inventory.md`, `cohort_exclusion_report.csv`, `event_family_mapping.csv`, `split_manifest.csv`, `split_summary.md`, `leakage_audit.md`, `sample_branch_eval/`, `dev_queries.csv`, `dev_gold_labels.csv`, `test_queries.csv`, `test_gold_labels.csv`, `query_representation_audit.md`, `benchmark_configurations.json`, `predictions_dev_all_runs.parquet`, `predictions_test_selected.parquet`, `metrics_dev_all_runs.csv`, `metrics_test_selected.csv`, `per_criterion_metrics.csv`, `confusion_matrices/`, `error_analysis.csv`, `selected_configuration.json`, `configuration_selection.md`, `locked_test_access_log.json`, `run_manifest.json`, `production_integrity_after.json`, `benchmark_report.md`, and `reproduction_instructions.md`.

## Known Limitations & Troubleshooting
- **Title-only Sample CSV (`activities_sample.csv`):** Because `description` and `format` columns do not exist in the current CSV, `V1 == V2 == V3` empirically on Dev/Test for this dataset. Use a richer labeled CSV with populated description and format fields to differentiate `V1`, `V2`, and `V3`.
- **Single-family & zero-support criteria:** Criteria with only 1 family (`2.2`, `3.13`, `4.6`) remain in Train; criteria with 0 Sample rows (`3.9`, `3.10`) have 0 Sample support.
- **No verified negative examples:** `NO_MATCH` open-world specificity cannot be measured on an all-positive Sample dataset.
- **`Run directory already exists` error:** Choose a unique `--run-id` rather than overwriting an archived benchmark run.
- **`Frozen split reuse rejected` error:** The dataset or family mapping changed; create a fresh split instead of reusing an old lock.

## Database Shadow Evaluation Mode (`shadow-db`)
Evaluates all 9 configurations (`E11`–`E33`) on **unlabeled scraped database events** (`drl_database.db`) while preserving the **exact full existing Sample corpus** (`data/processed/cls_index/sample_embeddings.npy`) and **Rubric v2** unchanged. Live SQLite DB/WAL/SHM files are copied via pure binary read before consolidation and are never opened by SQLite directly.

```powershell
$PY = "C:\Users\Dell\anaconda3\python.exe"
$CFG = "evaluation/benchmark_3x3/config/benchmark_config.yaml"
$RUN = "2026-11-30_db_shadow_rubricv2_samplefull"

& $PY -m evaluation.benchmark_3x3.cli shadow-db preflight --config $CFG
& $PY -m evaluation.benchmark_3x3.cli shadow-db snapshot --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli shadow-db prepare --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli shadow-db run-all --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli shadow-db verify-integrity --config $CFG --run-id $RUN
& $PY -m evaluation.benchmark_3x3.cli shadow-db report --config $CFG --run-id $RUN
```

Outputs are written exclusively to `outputs/benchmark_3x3_v2/db_shadow/runs/<run_id>/`. Never run root `pytest tests/` during evaluation; run only `pytest evaluation/benchmark_3x3/tests -v`.
