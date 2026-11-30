"""Pipeline reuse inventory and artifact inventory writers."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List


PIPELINE_COMPONENT_INVENTORY: List[Dict[str, str]] = [
    {
        "component": "Production orchestrator",
        "path": "src/classification/pipeline/classification_pipeline.py",
        "symbol": "ClassificationPipeline.run / ClassificationPipeline.run_from_database",
        "responsibility": "Loads production assets/DB, runs query embedding, orchestrates Stage 1/2 retrieval and writes production outputs.",
        "how_called": "Not called directly; replaced solely at orchestration boundary by ProductionPipelineEvalAdapter.",
        "adapter_needed": "Yes (orchestration boundary only)",
        "limitations": "Hardcodes production paths/DB access and reads the full production Sample index rather than a Train-only split.",
        "classification": "NOT_USED",
    },
    {
        "component": "Production prediction algorithm",
        "path": "src/classification/algorithms/hierarchical_two_stage_knn.py",
        "symbol": "HierarchicalTwoStageKNN.classify",
        "responsibility": "Two-stage hierarchical retrieval + branch fusion (Stage 1 Top-2 group selection, Stage 2 criterion retrieval & alignment by criterion_ref) supporting per-branch vector routing.",
        "how_called": "Instantiated via AlgorithmRegistry.create('hierarchical_two_stage_knn', ...) and invoked per Dev/Test event via ProductionPipelineEvalAdapter.",
        "adapter_needed": "Thin wrapper passes fixed params + branch vector profile mapping",
        "limitations": "None — natively accepts sample_branch_vector and rubric_branch_vector params and query_vectors_by_profile.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Algorithm registry",
        "path": "src/classification/algorithms/algorithm_registry.py",
        "symbol": "AlgorithmRegistry / build_default_registry",
        "responsibility": "Resolves algorithm name ('hierarchical_two_stage_knn') to implementation class.",
        "how_called": "Called directly by ProductionPipelineEvalAdapter.",
        "adapter_needed": "No",
        "limitations": "None.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Sample Branch retrieval",
        "path": "src/classification/retrieval/sample_retriever.py",
        "symbol": "SampleRetriever / retrieve_stage1_groups / retrieve_stage2_criteria",
        "responsibility": "Cosine Top-K nearest-neighbor search over Sample embeddings at Stage 1 (groups) and Stage 2 (criteria restricted to Top-2 groups).",
        "how_called": "Constructed directly with Train-only ReferenceBranchDataset(sample_embeddings_train, sample_metadata_train).",
        "adapter_needed": "No (accepts any valid ReferenceBranchDataset)",
        "limitations": "None — accepts ReferenceBranchDataset instance cleanly without touching production files.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Rubric Branch retrieval",
        "path": "src/classification/retrieval/rubric_retriever.py",
        "symbol": "RubricRetriever / retrieve_stage1_groups / retrieve_stage2_criteria",
        "responsibility": "Cosine similarity retrieval against Rubric v2 group and criterion prototypes with criterion_ref and type-stratified scoring.",
        "how_called": "Constructed directly from normalized Rubric v2 YAML and embeddings metadata.",
        "adapter_needed": "No",
        "limitations": "None.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Branch score fusion",
        "path": "src/classification/fusion/score_fusion.py",
        "symbol": "similarity_to_weight / normalize_score_map / fuse_stage1_groups / fuse_stage2_criteria",
        "responsibility": "Stage 1 & Stage 2 similarity weighting, min-max normalization, alpha/beta fusion, and missing-branch reweighting.",
        "how_called": "Called internally inside HierarchicalTwoStageKNN.classify.",
        "adapter_needed": "No",
        "limitations": "None.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Final decision & abstention policy",
        "path": "src/classification/decision/confidence_handler.py",
        "symbol": "ConfidenceAndDecisionHandler.decide / build_skipped_result",
        "responsibility": "Applies fixed thresholds and guards (NO_MATCH, NEEDS_REVIEW, PREDICTED, SKIPPED_NOT_EVENT, Q10 3.1 vs 3.5, 3.3 mobilization, 1.9 catch-all).",
        "how_called": "Instantiated with production decision config from configs/classification_config.yaml and called per prediction.",
        "adapter_needed": "No",
        "limitations": "None.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Query text builder",
        "path": "src/classification/embeddings/event_text_builder.py",
        "symbol": "build_classification_profile_text / check_event_classifiable / extract_activity_format_tokens",
        "responsibility": "Deterministic leakage-free formatting of V1 ('title'), V2 ('title_description'), and V3 ('title_description_format').",
        "how_called": "Called by query_builder.py and query_embeddings.py.",
        "adapter_needed": "No (pass query_prefix='' when passing to E5Embedder.encode_queries so prefix is not doubled)",
        "limitations": "Filters delivery-only format tokens ('online', 'offline', 'trực tiếp', 'trực tuyến') by design.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Embedding model & encoder",
        "path": "src/embedder.py",
        "symbol": "E5Embedder / create_embedder",
        "responsibility": "Loads local intfloat/multilingual-e5-small offline and produces L2-normalized 384d vectors with E5 prefixes.",
        "how_called": "Called via create_embedder in query_embeddings.py for Dev/Test query embedding generation only.",
        "adapter_needed": "No",
        "limitations": "encode_queries prepends 'query: ' automatically; callers must pass unprefixed body text.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Configuration & asset helpers",
        "path": "src/classification/data/loaders.py",
        "symbol": "load_classification_config / load_yaml_file / load_json_file / load_reference_branch / _normalize_rubric_v2 / _normalize_rubric_branch_v2 / ReferenceBranchDataset",
        "responsibility": "Reads YAML/JSON configs, mmap-loads branch embeddings/metadata, and normalizes Rubric v2 schema for retrievers.",
        "how_called": "Individual pure functions called by ProductionPipelineEvalAdapter (load_all_assets skipped to avoid SQLite DB access).",
        "adapter_needed": "Yes (bypass load_all_assets to avoid touching drl_database.db and inject Train-only Sample branch)",
        "limitations": "load_all_assets connects to SQLite when mode='database'; direct helper calls avoid touching DB files.",
        "classification": "REUSED_UNCHANGED",
    },
    {
        "component": "Sample corpus index & metadata",
        "path": "data/processed/cls_index/sample_embeddings.npy & sample_metadata.parquet",
        "symbol": "Production Sample Corpus (908 x 384)",
        "responsibility": "Pre-computed L2-normalized float32 title embeddings and metadata aligned 1:1 with data/raw/activities_sample.csv via source_stt.",
        "how_called": "Read-only sliced by Train record_ids in sample_index.py into outputs/benchmark_3x3_v2/runs/<run_id>/sample_branch_eval/.",
        "adapter_needed": "Yes (Train-only slicing wrapper without re-encoding)",
        "limitations": "Title-only corpus representation; source_row_index is 1-based while pandas CSV index is 0-based; matches 100% by source_stt.",
        "classification": "EVALUATION_ONLY_WRAPPER",
    },
    {
        "component": "Rubric v2 artifacts",
        "path": "outputs/rubric_rebuild_v2/rubric_v2.yaml, rubric_prototypes_v2.jsonl, rubric_embeddings_v2.npy, rubric_embeddings_metadata_v2.parquet, rubric_embedding_config_v2.json",
        "symbol": "Rubric v2 Prototypes & Embeddings (22 x 384)",
        "responsibility": "Source-verified DRL 2025 rubric criteria (51 criteria; 18 event_matchable=true) and 22 L2-normalized prototypes.",
        "how_called": "Loaded read-only unchanged by cohort.py and ProductionPipelineEvalAdapter.",
        "adapter_needed": "No",
        "limitations": "3 criteria (3.6, 3.11, 6.4) have event_matchable=null; 3.9 and 3.10 have 0 Sample rows.",
        "classification": "REUSED_UNCHANGED",
    },
]


def render_pipeline_reuse_inventory_md() -> str:
    """Render outputs/benchmark_3x3_v2/pipeline_reuse_inventory.md."""
    lines = [
        "# Pipeline Reuse Inventory",
        "",
        f"- Generated UTC: `{datetime.now(timezone.utc).isoformat()}`",
        "- Active production config: `configs/classification_config.yaml`",
        "- Policy: Absolute preservation of production source, config, Sample embeddings, and Rubric v2 artifacts.",
        "",
        "## Component Classification Matrix",
        "",
        "| Component | Path | Symbol / Class | Status | Adapter Needed | Limitations |",
        "|---|---|---|---|---|---|",
    ]
    for item in PIPELINE_COMPONENT_INVENTORY:
        lines.append(
            f"| {item['component']} | `{item['path']}` | `{item['symbol']}` | "
            f"`{item['classification']}` | {item['adapter_needed']} | {item['limitations']} |"
        )

    lines.extend(["", "## Detailed Component Notes", ""])
    for item in PIPELINE_COMPONENT_INVENTORY:
        lines.extend(
            [
                f"### {item['component']} (`{item['classification']}`)",
                f"- **Path:** `{item['path']}`",
                f"- **Function / Class:** `{item['symbol']}`",
                f"- **Responsibility:** {item['responsibility']}",
                f"- **Evaluation Call Mechanism:** {item['how_called']}",
                f"- **Adapter Needed:** {item['adapter_needed']}",
                f"- **Known Limitations:** {item['limitations']}",
                "",
            ]
        )
    return "\n".join(lines).rstrip() + "\n"


def write_pipeline_reuse_inventory(output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_pipeline_reuse_inventory_md(), encoding="utf-8")
    return output_path


def write_artifact_inventory_md(
    output_path: Path,
    *,
    dataset_stats: Dict[str, Any],
    sample_stats: Dict[str, Any],
    rubric_stats: Dict[str, Any],
    alignment_stats: Dict[str, Any],
) -> Path:
    """Write per-run artifact_inventory.md documenting verified input properties & missing fields."""
    lines = [
        "# Artifact Inventory",
        "",
        f"- Generated UTC: `{datetime.now(timezone.utc).isoformat()}`",
        "",
        "## 1. Active Sample Dataset",
        f"- **Path:** `{dataset_stats['path']}`",
        f"- **SHA-256:** `{dataset_stats['sha256']}`",
        f"- **Rows:** {dataset_stats['row_count']}",
        f"- **Columns:** `{', '.join(dataset_stats['columns'])}`",
        f"- **Configured Column Mapping:** `record_id={dataset_stats['col_record_id']}`, `title={dataset_stats['col_title']}`, "
        f"`description={dataset_stats['col_description']}`, `format={dataset_stats['col_format']}`, `label={dataset_stats['col_label']}`",
        f"- **Title Non-Empty Rate:** {dataset_stats['title_fill_rate']:.2%}",
        f"- **Description Non-Empty Rate:** {dataset_stats['description_fill_rate']:.2%}",
        f"- **Format Non-Empty Rate:** {dataset_stats['format_fill_rate']:.2%}",
        f"- **Distinct String `Ma_Muc` Labels:** {dataset_stats['unique_labels_count']} (zero float coercion; e.g. `'3.10'` preserved verbatim if present)",
        "",
        "## 2. Sample Branch Artifacts",
        f"- **Embeddings Path:** `{sample_stats['embeddings_path']}` (SHA-256: `{sample_stats['embeddings_sha256']}`)",
        f"- **Metadata Path:** `{sample_stats['metadata_path']}` (SHA-256: `{sample_stats['metadata_sha256']}`)",
        f"- **Shape / Dtype:** `{sample_stats['shape']}` / `{sample_stats['dtype']}`",
        f"- **Dimension / Normalization:** `{sample_stats['dimension']}` / L2 max abs error = `{sample_stats['l2_max_abs_error']:.3e}`",
        f"- **Model & Revision:** `{sample_stats['model_name']}` @ `{sample_stats['model_revision']}`",
        f"- **Prefixes:** query=`{sample_stats['query_prefix']}`, corpus=`{sample_stats['corpus_prefix']}`",
        f"- **CSV-to-Metadata 1:1 Alignment:** matched={alignment_stats['matched_count']}/{sample_stats['row_count']}, "
        f"title_mismatches={alignment_stats['title_mismatches']}, label_mismatches={alignment_stats['label_mismatches']}",
        "",
        "## 3. Rubric v2 Artifacts",
        f"- **Rubric YAML:** `{rubric_stats['yaml_path']}` (SHA-256: `{rubric_stats['yaml_sha256']}`)",
        f"- **Prototypes JSONL:** `{rubric_stats['prototypes_path']}` (SHA-256: `{rubric_stats['prototypes_sha256']}`, count={rubric_stats['prototype_count']})",
        f"- **Embeddings Matrix:** `{rubric_stats['embeddings_path']}` (SHA-256: `{rubric_stats['embeddings_sha256']}`, shape=`{rubric_stats['shape']}`, dtype=`{rubric_stats['dtype']}`)",
        f"- **Embeddings Metadata:** `{rubric_stats['metadata_path']}` (SHA-256: `{rubric_stats['metadata_sha256']}`)",
        f"- **L2 Max Abs Error:** `{rubric_stats['l2_max_abs_error']:.3e}`",
        f"- **Criteria Breakdown:** total={rubric_stats['total_criteria']}, `event_matchable=true`: {rubric_stats['event_matchable_true']}, "
        f"`event_matchable=false`: {rubric_stats['event_matchable_false']}, `event_matchable=null`: {rubric_stats['event_matchable_null']} (`{', '.join(rubric_stats['null_refs'])}`)",
        "",
        "## 4. Representation & Data Caveats",
        "- **Query Asymmetry:** Production Sample Branch corpus embeddings were generated from event titles only and are sliced unchanged (never re-encoded).",
        "- **Missing Query Fields Disclosure:** If Description or Format fill rates are 0%, V1 (`title`), V2 (`title_description`), and V3 (`title_description_format`) produce identical query text without synthesizing missing fields.",
        "",
    ]
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines), encoding="utf-8")
    return output_path
