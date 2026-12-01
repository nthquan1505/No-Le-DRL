"""Synthetic fixtures for evaluation.benchmark_3x3 tests (never reads/writes production artifacts)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Sequence

import numpy as np
import pandas as pd
import pytest
import yaml


class DeterministicFakeEmbedder:
    """Fast deterministic 384d embedder that verifies single 'query: ' prefixing."""

    def __init__(self, dimension: int = 384) -> None:
        self.dimension = dimension
        self.recorded_raw_inputs: List[str] = []

    @staticmethod
    def _vec_for_text(text: str, dim: int = 384) -> np.ndarray:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        seed = int.from_bytes(digest[:8], "big")
        rng = np.random.default_rng(seed)
        v = rng.normal(size=dim).astype(np.float32)
        norm = float(np.linalg.norm(v))
        if norm > 0:
            v = (v / norm).astype(np.float32)
        return v

    def encode_queries(self, texts: Sequence[str]) -> List[List[float]]:
        out: List[List[float]] = []
        for t in texts:
            s = str(t)
            if s.lower().startswith("query:"):
                raise AssertionError(f"Caller doubled query prefix: {s!r}")
            self.recorded_raw_inputs.append(f"query: {s}")
            out.append(self._vec_for_text(f"query: {s}", self.dimension).tolist())
        return out

    def encode_passages(self, texts: Sequence[str]) -> List[List[float]]:
        return [self._vec_for_text(f"passage: {t}", self.dimension).tolist() for t in texts]


def _make_norm_vec(seed_int: int, dim: int = 384) -> np.ndarray:
    rng = np.random.default_rng(seed_int)
    v = rng.normal(size=dim).astype(np.float32)
    return (v / float(np.linalg.norm(v))).astype(np.float32)


@pytest.fixture()
def synthetic_workspace(tmp_path: Path) -> Dict[str, Any]:
    """Build a self-contained mini repo tree with synthetic CSV, Rubric v2, Sample & Rubric embeddings."""
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "configs").mkdir(parents=True)
    (root / "data" / "raw").mkdir(parents=True)
    (root / "data" / "processed" / "cls_index").mkdir(parents=True)
    (root / "outputs" / "rubric_rebuild_v2").mkdir(parents=True)
    (root / "outputs" / "bench_runs").mkdir(parents=True)

    # Synthetic Rubric v2 (4 groups, 4 matchable criteria incl. '3.10', 1 non-matchable)
    rubric_v2 = {
        "meta": {"version": "2.0-test"},
        "groups": [
            {"group_ref": "C1", "official_name": "Hoc thuat", "max_points": 20, "sign": "positive", "tieu_chi": []},
            {"group_ref": "C2", "official_name": "Y thuc", "max_points": 25, "sign": "positive", "tieu_chi": []},
            {"group_ref": "C3", "official_name": "Phong trao", "max_points": 20, "sign": "positive", "tieu_chi": []},
            {"group_ref": "C4", "official_name": "Cong dong", "max_points": 25, "sign": "positive", "tieu_chi": []},
        ],
        "criteria": [
            {
                "ref": "1.6",
                "group_ref": "C1",
                "tieu_chi_ref": "TC1",
                "official_name": "Cuộc thi học thuật",
                "official_text": "Tham gia cuộc thi học thuật",
                "event_matchable": True,
            },
            {
                "ref": "1.9",
                "group_ref": "C1",
                "tieu_chi_ref": "TC1",
                "official_name": "Hội thảo chuyên đề",
                "official_text": "Tham gia hội thảo chuyên đề",
                "event_matchable": True,
            },
            {
                "ref": "3.5",
                "group_ref": "C3",
                "tieu_chi_ref": "TC3",
                "official_name": "Hoạt động phong trào",
                "official_text": "Tham gia hoạt động văn nghệ thể thao",
                "event_matchable": True,
            },
            {
                "ref": "3.10",
                "group_ref": "C3",
                "tieu_chi_ref": "TC3",
                "official_name": "Hoạt động kỹ năng thực hành xã hội",
                "official_text": "Tham gia tập huấn kỹ năng",
                "event_matchable": True,
            },
            {
                "ref": "1.1",
                "group_ref": "C1",
                "tieu_chi_ref": "TC1",
                "official_name": "Không vi phạm quy chế",
                "official_text": "Không vi phạm quy chế",
                "event_matchable": False,
            },
        ],
        "open_questions": [],
    }
    rubric_yaml_path = root / "outputs/rubric_rebuild_v2/rubric_v2.yaml"
    rubric_yaml_path.write_text(yaml.safe_dump(rubric_v2, sort_keys=False, allow_unicode=True), encoding="utf-8")

    # Rubric prototypes (4 groups + 4 matchable criteria = 8 rows)
    proto_rows = [
        {"prototype_id": "group_C1_main", "level": "group", "stage": "stage1", "group_ref": "C1", "group_id": "C1", "official_group_code": "1", "tieu_chi_ref": None, "criterion_ref": None, "prototype_type": "official_definition", "event_matchable": True, "text": "C1 Hoc thuat", "embedding_text": "passage: C1", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "group_C2_main", "level": "group", "stage": "stage1", "group_ref": "C2", "group_id": "C2", "official_group_code": "2", "tieu_chi_ref": None, "criterion_ref": None, "prototype_type": "official_definition", "event_matchable": True, "text": "C2 Y thuc", "embedding_text": "passage: C2", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "group_C3_main", "level": "group", "stage": "stage1", "group_ref": "C3", "group_id": "C3", "official_group_code": "3", "tieu_chi_ref": None, "criterion_ref": None, "prototype_type": "official_definition", "event_matchable": True, "text": "C3 Phong trao", "embedding_text": "passage: C3", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "group_C4_main", "level": "group", "stage": "stage1", "group_ref": "C4", "group_id": "C4", "official_group_code": "4", "tieu_chi_ref": None, "criterion_ref": None, "prototype_type": "official_definition", "event_matchable": True, "text": "C4 Cong dong", "embedding_text": "passage: C4", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "criterion_1.6_main", "level": "criterion", "stage": "stage2", "group_ref": "C1", "group_id": "C1", "official_group_code": "1", "tieu_chi_ref": "TC1", "criterion_ref": "1.6", "prototype_type": "criterion_definition", "event_matchable": True, "text": "Cuộc thi học thuật", "embedding_text": "passage: 1.6", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "criterion_1.9_main", "level": "criterion", "stage": "stage2", "group_ref": "C1", "group_id": "C1", "official_group_code": "1", "tieu_chi_ref": "TC1", "criterion_ref": "1.9", "prototype_type": "criterion_definition", "event_matchable": True, "text": "Hội thảo chuyên đề", "embedding_text": "passage: 1.9", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "criterion_3.5_main", "level": "criterion", "stage": "stage2", "group_ref": "C3", "group_id": "C3", "official_group_code": "3", "tieu_chi_ref": "TC3", "criterion_ref": "3.5", "prototype_type": "criterion_definition", "event_matchable": True, "text": "Hoạt động phong trào", "embedding_text": "passage: 3.5", "source_support": "official_definition", "source_refs_json": "[]"},
        {"prototype_id": "criterion_3.10_main", "level": "criterion", "stage": "stage2", "group_ref": "C3", "group_id": "C3", "official_group_code": "3", "tieu_chi_ref": "TC3", "criterion_ref": "3.10", "prototype_type": "criterion_definition", "event_matchable": True, "text": "Kỹ năng thực hành", "embedding_text": "passage: 3.10", "source_support": "official_definition", "source_refs_json": "[]"},
    ]
    for i, r in enumerate(proto_rows):
        r["embedding_row"] = i
    proto_path = root / "outputs/rubric_rebuild_v2/rubric_prototypes_v2.jsonl"
    proto_path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in proto_rows) + "\n", encoding="utf-8")
    pd.DataFrame(proto_rows).to_parquet(root / "outputs/rubric_rebuild_v2/rubric_embeddings_metadata_v2.parquet", index=False)
    rubric_vecs = np.stack([_make_norm_vec(1000 + i) for i in range(len(proto_rows))], axis=0).astype(np.float32)
    np.save(root / "outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy", rubric_vecs)

    emb_cfg = {
        "model_name": "intfloat/multilingual-e5-small",
        "model_revision": "test-rev-1",
        "embedding_dimension": 384,
        "dtype": "float32",
        "prefixes": {"query": "query: ", "passage": "passage: "},
    }
    (root / "outputs/rubric_rebuild_v2/rubric_embedding_config_v2.json").write_text(
        json.dumps(emb_cfg, indent=2), encoding="utf-8"
    )

    # Synthetic Sample CSV with populated description AND format + duplicate/series families + 1 excluded 1.1
    raw_rows = []
    specs = [
        ("1", "1.6", "LCH", "Cuộc thi lập trình ACM 2025", "Thi lập trình thuật toán cho sinh viên", "Cuộc thi"),
        ("2", "1.6", "LCH", "Cuộc thi lập trình ACM 2026", "Thi lập trình thuật toán mùa mới", "Cuộc thi"),
        ("3", "1.6", "CLB", "Thách thức an toàn thông tin 2025", "Đấu trường CTF sinh viên", "Cuộc thi"),
        ("4", "1.6", "CLB", "Cuộc thi Hackathon AI 2026", "Phát triển ứng dụng trí tuệ nhân tạo", "Cuộc thi"),
        ("5", "1.6", "FIT", "Olympic Toán học sinh viên 2026", "Cuộc thi Olympic Toán cấp trường", "Cuộc thi"),
        ("6", "1.6", "FIT", "Cuộc thi Thiết kế Web sáng tạo", "Thiết kế giao diện web hiện đại", "Cuộc thi"),
        ("7", "1.9", "FIT", "Hội thảo Khoa học dữ liệu ứng dụng", "Chia sẻ kinh nghiệm phân tích dữ liệu", "Hội thảo"),
        ("8", "1.9", "FIT", "Hội thảo Khoa học dữ liệu ứng dụng", "Chia sẻ kinh nghiệm phân tích dữ liệu", "Hội thảo"),
        ("9", "1.9", "CLB", "Talkshow Hướng nghiệp ngành bán dẫn", "Tọa đàm cùng kỹ sư thiết kế vi mạch", "Tọa đàm"),
        ("10", "1.9", "FIT", "Seminar An ninh mạng hiện đại", "Giới thiệu phòng thủ hệ thống mạng", "Hội thảo"),
        ("11", "1.9", "FIT", "Workshop Viết CV kỹ sư phần mềm", "Hướng dẫn phỏng vấn kỹ thuật", "Workshop"),
        ("12", "1.9", "FIT", "Diễn đàn Khởi nghiệp công nghệ", "Gặp gỡ nhà đầu tư khởi nghiệp", "Diễn đàn"),
        ("13", "3.5", "ĐTN", "Đêm nhạc hội chào tân sinh viên 2025", "Giao lưu văn nghệ truyền thống", "Văn nghệ"),
        ("14", "3.10", "ĐTN", "Đêm nhạc hội chào tân sinh viên 2025", "Hỗ trợ kỹ năng tổ chức sân khấu", "Tập huấn"),
        ("15", "3.5", "HSV", "Giải bóng đá sinh viên mở rộng", "Thi đấu bóng đá nam nữ cấp khoa", "Thể thao"),
        ("16", "3.5", "HSV", "Ngày hội sắc màu văn hóa", "Biểu diễn nghệ thuật sinh viên", "Văn nghệ"),
        ("17", "3.5", "HSV", "Giải chạy bộ sức trẻ HCMUS", "Chạy việt dã gây quỹ phong trào", "Thể thao"),
        ("18", "3.5", "HSV", "Cuộc thi ảnh Nét đẹp giảng đường", "Gửi ảnh khoảnh khắc sinh viên", "Cuộc thi"),
        ("19", "3.10", "HSV", "Tập huấn kỹ năng lãnh đạo nhóm", "Rèn luyện kỹ năng quản lý câu lạc bộ", "Tập huấn"),
        ("20", "3.10", "HSV", "Workshop Kỹ năng giao tiếp thuyết trình", "Thực hành nói trước đám đông", "Tập huấn"),
        ("21", "3.10", "HSV", "Lớp kỹ năng sơ cấp cứu cơ bản", "Hướng dẫn xử lý tình huống khẩn cấp", "Tập huấn"),
        ("22", "3.10", "HSV", "Khóa rèn luyện tư duy phản biện", "Thực hành tranh biện học thuật", "Tập huấn"),
        ("23", "1.1", "PDT", "Không vi phạm quy chế thi cuối kỳ", "Tuân thủ quy định phòng thi", ""),
    ]
    for stt, mm, org, title, desc, fmt in specs:
        raw_rows.append(
            {
                "STT": stt,
                "Ma_Muc": mm,
                "Organizer": org,
                "Ten_Hoat_Dong": title,
                "Description": desc,
                "Format": fmt,
                "Vai_Tro": "Tham gia",
                "Tieu_Chi_Quy_Che": f"GOLD_SECRET_{mm}",
                "Diem_Toi_Da": "5",
            }
        )
    csv_path = root / "data/raw/activities_sample.csv"
    pd.DataFrame(raw_rows).to_csv(csv_path, index=False, encoding="utf-8-sig")

    # Sample metadata & embeddings aligned for the 22 matchable rows (1..22)
    sample_meta_rows = []
    sample_vecs = []
    for emb_idx, row in enumerate(raw_rows[:22]):
        mm = row["Ma_Muc"]
        grp = "C1" if mm.startswith("1.") else "C3"
        sample_meta_rows.append(
            {
                "embedding_row": emb_idx,
                "sample_id": f"activities_sample_row_{int(row['STT']):04d}",
                "source_row_index": int(row["STT"]),
                "source_stt": row["STT"],
                "source_dataset": "data/raw/activities_sample.csv",
                "event_title": row["Ten_Hoat_Dong"],
                "event_description": "",
                "embedding_text": f"passage: {row['Ten_Hoat_Dong']}",
                "original_label": mm,
                "criterion_ref": mm,
                "criterion_key": f"{grp}.item_{mm.replace('.', '_')}",
                "group_id": grp,
                "tieu_chi": f"TC{grp[1:]}",
                "role": row["Vai_Tro"],
                "organizer": row["Organizer"],
                "label_status": "valid_event_matchable",
                "embedding_model": "intfloat/multilingual-e5-small",
                "embedding_dimension": 384,
                "normalization": "l2",
                "source_metadata": "{}",
            }
        )
        sample_vecs.append(_make_norm_vec(2000 + emb_idx))

    pd.DataFrame(sample_meta_rows).to_parquet(root / "data/processed/cls_index/sample_metadata.parquet", index=False)
    np.save(root / "data/processed/cls_index/sample_embeddings.npy", np.stack(sample_vecs, axis=0).astype(np.float32))

    # Minimal production classification_config.yaml inside temp repo
    prod_cfg = {
        "algorithm": {
            "name": "hierarchical_two_stage_knn",
            "params": {
                "k1": 5,
                "candidate_group_count": 2,
                "stage1_fusion_beta": 0.5,
                "stage1_similarity_weighting": "positive_clip",
                "stage1_weight_temperature": 0.1,
                "stage1_weight_power": 2.0,
                "stage1_score_normalization": "min_max",
                "k2": 5,
                "stage2_fusion_alpha": 0.5,
                "stage2_similarity_weighting": "positive_clip",
                "stage2_weight_temperature": 0.1,
                "stage2_weight_power": 2.0,
                "stage2_score_normalization": "min_max",
                "rubric_prototype_type_weights": {"official_definition": 1.0, "criterion_definition": 1.0},
                "missing_branch_reference_policy": "reweight_available_branch",
                "top_sample_neighbors_in_output": 3,
                "top_rubric_prototypes_in_output": 3,
                "max_suggested_candidates": 5,
            },
        },
        "decision": {
            "no_match_max_raw_similarity": 0.10,
            "min_top_raw_similarity_for_predict": 0.20,
            "min_group_margin": 0.01,
            "min_criterion_margin": 0.01,
            "require_branch_agreement_when_both_available": False,
            "route_draft_only_to_review": False,
        },
    }
    prod_cfg_path = root / "configs/classification_config.yaml"
    prod_cfg_path.write_text(yaml.safe_dump(prod_cfg, sort_keys=False), encoding="utf-8")

    # Minimal dummy production source file for integrity verification tests
    (root / "src/dummy_prod.py").write_text("VALUE = 1\n", encoding="utf-8")

    bench_cfg = {
        "project": {"name": "TEST_HCMUS_DRL", "benchmark_version": "3x3-v2"},
        "paths": {
            "sample_dataset": "data/raw/activities_sample.csv",
            "sample_metadata": "data/processed/cls_index/sample_metadata.parquet",
            "sample_embeddings": "data/processed/cls_index/sample_embeddings.npy",
            "rubric_yaml": "outputs/rubric_rebuild_v2/rubric_v2.yaml",
            "rubric_prototypes": "outputs/rubric_rebuild_v2/rubric_prototypes_v2.jsonl",
            "rubric_embeddings": "outputs/rubric_rebuild_v2/rubric_embeddings_v2.npy",
            "rubric_metadata": "outputs/rubric_rebuild_v2/rubric_embeddings_metadata_v2.parquet",
            "embedding_config": "outputs/rubric_rebuild_v2/rubric_embedding_config_v2.json",
            "production_config": "configs/classification_config.yaml",
            "output_root": "outputs/bench_runs",
            "baseline_snapshot_path": "outputs/production_baseline_snapshot.json",
            "pipeline_inventory_path": "outputs/pipeline_reuse_inventory.md",
        },
        "dataset": {
            "columns": {
                "record_id": "STT",
                "title": "Ten_Hoat_Dong",
                "description": "Description",
                "format": "Format",
                "label": "Ma_Muc",
                "organizer": "Organizer",
                "role": "Vai_Tro",
                "source_post_id": None,
                "source_url": None,
                "registration_url": None,
                "event_date": None,
                "semester": None,
                "event_family_id": None,
            }
        },
        "split": {
            "train_ratio": 0.70,
            "dev_ratio": 0.15,
            "test_ratio": 0.15,
            "random_seed": 42,
            "group_column": "event_family_id",
            "stratify_column": "Ma_Muc",
            "reuse_frozen_split_from": None,
        },
        "event_family": {
            "fuzzy_high_threshold": 0.88,
            "fuzzy_jaccard_threshold": 0.75,
            "fuzzy_review_threshold": 0.82,
            "min_stem_chars": 6,
            "min_stem_tokens": 2,
        },
        "query_variants": ["V1", "V2", "V3"],
        "benchmark": {
            "run_all_nine_on_dev": True,
            "run_selected_only_on_test": True,
            "selected_configuration": None,
            "embedding_device": "cpu",
            "embedding_batch_size": 8,
            "l2_tolerance": 1e-4,
        },
        "integrity": {"verify_production_hashes": True, "fail_on_unexpected_modification": True},
    }
    bench_cfg_path = root / "benchmark_config.yaml"
    bench_cfg_path.write_text(yaml.safe_dump(bench_cfg, sort_keys=False), encoding="utf-8")

    return {
        "root": root,
        "bench_cfg_path": bench_cfg_path,
        "csv_path": csv_path,
        "rubric_yaml_path": rubric_yaml_path,
        "embedder": DeterministicFakeEmbedder(),
    }
