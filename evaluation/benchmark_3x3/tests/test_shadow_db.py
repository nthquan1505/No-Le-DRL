"""Isolated unit & smoke tests for Database Shadow Evaluation (Part 14 — all 11 checks).

Uses temporary WAL-mode SQLite databases and synthetic fixtures ONLY.
NEVER reads or modifies the real production database or production outputs.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd
import yaml

from evaluation.benchmark_3x3.benchmark_3x3.cli import main as cli_main
from evaluation.benchmark_3x3.benchmark_3x3.config import load_benchmark_config
from evaluation.benchmark_3x3.benchmark_3x3.integrity import load_json, sha256_file
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_analysis import run_shadow_analyses
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_overlap import run_sample_database_overlap_audit
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_report import (
    build_and_write_shadow_run_manifest,
    write_shadow_evaluation_report,
    write_shadow_reproduction_instructions,
)
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_runner import (
    build_shadow_queries_and_completeness,
    run_shadow_3x3_matrix,
    write_sample_and_rubric_inventories,
)
from evaluation.benchmark_3x3.benchmark_3x3.shadow_db_snapshot import (
    audit_database_schema,
    create_frozen_sqlite_snapshot,
    extract_database_query_cohort,
)


def _create_temp_wal_db(db_path: Path) -> sqlite3.Connection:
    """Create a temp SQLite DB in WAL mode keeping an active WAL file with committed rows."""
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA wal_autocheckpoint=0;")
    conn.execute(
        """
        CREATE TABLE events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            description TEXT,
            keywords TEXT NOT NULL DEFAULT '[]',
            is_online BOOLEAN NOT NULL DEFAULT 0,
            is_cancelled BOOLEAN NOT NULL DEFAULT 0,
            reg_start_datetime TEXT,
            reg_end_datetime TEXT,
            event_start_datetime TEXT,
            event_end_datetime TEXT,
            location TEXT,
            coordinate TEXT,
            fee TEXT,
            target_audience TEXT NOT NULL DEFAULT '[]',
            topic TEXT NOT NULL DEFAULT '[]',
            format TEXT NOT NULL DEFAULT '[]',
            award TEXT,
            registration_url TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            sources TEXT,
            post_url TEXT,
            images_url TEXT NOT NULL DEFAULT '[]',
            category INTEGER,
            min_credit INTEGER
        );
        """
    )
    rows = [
        # 1. Exact title match with synthetic Sample row 1
        (
            "Cuộc thi lập trình ACM 2025",
            "Thi lập trình thuật toán toàn trường dành cho sinh viên CNTT.",
            '["cuộc thi", "offline", "cá nhân"]',
            0,
            "facebook (fit) | organizer: Khoa CNTT",
            "https://fb.com/1",
            1,
        ),
        # 2. Same series different year (ACM 2027 vs Sample ACM 2025/2026)
        (
            "Cuộc thi lập trình ACM 2027",
            "Mùa giải mới của cuộc thi thuật toán năm 2027.",
            '["cuộc thi", "online"]',
            0,
            "facebook (fit) | organizer: Khoa CNTT",
            "https://fb.com/2",
            None,
        ),
        # 3. Brand-new unseen event with description + semantic format
        (
            "Ngày hội Robot tự hành HCMUS",
            "Triển lãm và giao lưu chế tạo robot tự hành cho sinh viên các khoa.",
            '["ngày hội", "triển lãm", "offline"]',
            0,
            "facebook (clb) | organizer: CLB Robot",
            "https://fb.com/3",
            None,
        ),
        # 4. Missing description & delivery-only format (tests clean missing-field handling)
        (
            "Buổi giao lưu kỹ năng mềm",
            None,
            '["offline"]',
            0,
            "facebook (hsv) | organizer: HSV",
            "https://fb.com/4",
            None,
        ),
        # 5. Cancelled event (must be excluded from eligible cohort)
        (
            "Sự kiện đã hủy thử nghiệm",
            "Thông báo hủy sự kiện.",
            '["workshop"]',
            1,
            "facebook (hsv)",
            "https://fb.com/5",
            None,
        ),
    ]
    for title, desc, fmt, cancelled, src, purl, cat in rows:
        conn.execute(
            """
            INSERT INTO events (title, description, format, is_cancelled, sources, post_url, category, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, '2026-11-28T03:51:50+07:00', '2026-11-28T03:52:00+07:00');
            """,
            (title, desc, fmt, cancelled, src, purl, cat),
        )
    conn.commit()
    return conn


def test_shadow_db_wal_readonly_snapshot_and_full_pipeline_isolation(synthetic_workspace) -> None:
    root = synthetic_workspace["root"]
    cfg_path = synthetic_workspace["bench_cfg_path"]

    # Create temporary WAL-mode SQLite DB inside synthetic repo
    temp_db = root / "temp_drl.db"
    live_conn = _create_temp_wal_db(temp_db)
    try:
        # Confirm WAL file actually exists and holds committed transactions
        wal_path = Path(str(temp_db) + "-wal")
        assert temp_db.is_file()
        assert wal_path.is_file() and wal_path.stat().st_size > 0

        # Add shadow_db config pointing ONLY to temp DB and temp output root
        cfg_raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
        cfg_raw["shadow_db"] = {
            "database_path": "temp_drl.db",
            "output_root": "outputs/shadow_runs",
            "exclude_cancelled": True,
        }
        cfg_path.write_text(yaml.safe_dump(cfg_raw, sort_keys=False), encoding="utf-8")

        # Record pre-run hashes of live DB, WAL, Sample embeddings, and Rubric embeddings
        db_sha_before = sha256_file(temp_db)
        wal_sha_before = sha256_file(wal_path)
        sample_emb_sha_before = sha256_file(root / "data/processed/cls_index/sample_embeddings.npy")
        rubric_emb_sha_before = sha256_file(root / "outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy")

        run_id = "syn_shadow_001"
        assert cli_main(["shadow-db", "preflight", "--config", str(cfg_path), "--project-root", str(root)]) == 0
        assert (
            cli_main(["shadow-db", "snapshot", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)])
            == 0
        )
        # Non-overwrite check: running snapshot again on existing run_id MUST fail
        assert (
            cli_main(["shadow-db", "snapshot", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)])
            != 0
        )

        # Verify live DB + WAL were NOT touched by snapshot AND WAL rows exist inside frozen snapshot
        assert sha256_file(temp_db) == db_sha_before
        assert sha256_file(wal_path) == wal_sha_before

        run_dir = root / "outputs/shadow_runs" / run_id
        snap_manifest = load_json(run_dir / "database_snapshot_manifest.json")
        assert snap_manifest["live_db_opened_by_sqlite"] is False
        assert snap_manifest["table_row_counts"]["events"] == 5

        assert (
            cli_main(["shadow-db", "prepare", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)])
            == 0
        )
        cohort_df = pd.read_csv(run_dir / "database_query_cohort.csv", dtype=str, keep_default_na=False)
        assert len(cohort_df) == 5
        eligible = cohort_df[cohort_df["eligible_for_shadow"].str.lower() == "true"]
        assert len(eligible) == 4  # 1 cancelled excluded

        # Verify V1/V2/V3 serialization and zero 'nan'/'None'/'null' literals
        q_man = pd.read_csv(run_dir / "query_representation_manifest.csv", dtype=str, keep_default_na=False)
        assert len(q_man) == 4
        # Event 1 has title + desc + semantic format -> V1 != V2 != V3
        r1 = q_man[q_man["record_id"] == "db_1"].iloc[0]
        assert len({r1["query_text_V1"], r1["query_text_V2"], r1["query_text_V3"]}) == 3
        assert "Hình thức: cuộc thi, cá nhân" in r1["query_text_V3"]
        # Event 4 has NULL description & delivery-only format -> no 'None'/'nan' literal
        r4 = q_man[q_man["record_id"] == "db_4"].iloc[0]
        for col in ("query_text_V1", "query_text_V2", "query_text_V3"):
            assert "None" not in r4[col] and "nan" not in r4[col]

        # Run all 9 configs + analyses using DeterministicFakeEmbedder
        loaded_cfg = load_benchmark_config(cfg_path, project_root=root)
        run_summary = run_shadow_3x3_matrix(
            loaded_cfg=loaded_cfg,
            run_dir=run_dir,
            embedder=synthetic_workspace["embedder"],
        )
        assert run_summary["configurations_executed"] == 9
        assert run_summary["sample_corpus_rows_used"] == 22  # Full synthetic Sample corpus untouched

        # Verify 6 separate caches generated (S-V1..S-V3, R-V1..R-V3)
        cache_keys = {c["cache_key"] for c in run_summary["cache_logs"]}
        assert cache_keys == {"S-V1", "S-V2", "S-V3", "R-V1", "R-V2", "R-V3"}

        # Verify overlap classification
        ov_df = pd.read_csv(run_dir / "sample_database_overlap_audit.csv", dtype=str, keep_default_na=False)
        ov_by_rid = dict(zip(ov_df["record_id"], ov_df["overlap_category"]))
        assert ov_by_rid["db_1"] == "EXACT_MATCH"
        assert ov_by_rid["db_2"] == "SAME_SERIES_DIFFERENT_EVENT"
        assert ov_by_rid["db_3"] == "NO_DETECTED_OVERLAP"

        # Run unlabeled shadow analyses
        run_shadow_analyses(run_dir=run_dir, sample_metadata_path=loaded_cfg.resolved_paths["sample_metadata"])
        metrics_df = pd.read_csv(run_dir / "metrics_shadow_all_runs.csv")
        all_rows = metrics_df[metrics_df["cohort"] == "ALL"]
        assert len(all_rows) == 9
        # Strictly NO accuracy/precision/recall/f1 columns!
        forbidden_labeled_cols = {"accuracy", "precision", "recall", "f1", "macro_f1", "selective_precision"}
        assert forbidden_labeled_cols.isdisjoint(set(metrics_df.columns))

        # Verify human_review_candidates.csv has blank human verification columns
        hr_df = pd.read_csv(run_dir / "human_review_candidates.csv", dtype=str, keep_default_na=False)
        assert len(hr_df) == 4
        for blank_col in ("human_verified_criterion", "reviewer_notes", "review_status"):
            assert (hr_df[blank_col] == "").all()

        # Verify production integrity & generate shadow report
        assert (
            cli_main(
                ["shadow-db", "verify-integrity", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)]
            )
            == 0
        )
        assert (
            cli_main(["shadow-db", "report", "--config", str(cfg_path), "--run-id", run_id, "--project-root", str(root)])
            == 0
        )

        # Verify hashes remained 100% byte-for-byte identical
        assert sha256_file(temp_db) == db_sha_before
        assert sha256_file(wal_path) == wal_sha_before
        assert sha256_file(root / "data/processed/cls_index/sample_embeddings.npy") == sample_emb_sha_before
        assert sha256_file(root / "outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy") == rubric_emb_sha_before

        report_md = (run_dir / "shadow_evaluation_report.md").read_text(encoding="utf-8")
        assert "## J. Final Status" in report_md
        assert "UNLABELED SHADOW EVALUATION" in report_md
    finally:
        live_conn.close()
