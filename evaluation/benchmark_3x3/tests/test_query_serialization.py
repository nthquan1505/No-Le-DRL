"""Tests 6 & 7: Deterministic V1/V2/V3 serialization, missing fields, no labels, no double E5 prefix."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from evaluation.benchmark_3x3.benchmark_3x3.query_builder import (
    assert_queries_contain_no_labels,
    build_partition_queries_and_gold,
    serialize_query_variants,
)
from evaluation.benchmark_3x3.benchmark_3x3.query_embeddings import generate_or_load_partition_query_vectors


def test_query_variants_handle_populated_and_missing_fields_without_labels() -> None:
    full_row = {
        "record_id": "rec_1",
        "title": "Hội thảo An toàn thông tin",
        "description": "Chia sẻ kiến thức bảo mật web",
        "format": "Hội thảo",
        "Ma_Muc": "1.9",
        "Tieu_Chi_Quy_Che": "GOLD_RUBRIC_TEXT_SECRET",
        "Vai_Tro": "Ban tổ chức",
    }
    variants = serialize_query_variants(full_row)
    assert variants["V1"] == "query: Hội thảo An toàn thông tin"
    assert variants["V2"] == "query: Hội thảo An toàn thông tin Chia sẻ kiến thức bảo mật web"
    assert (
        variants["V3"]
        == "query: Hội thảo An toàn thông tin. Hình thức: Hội thảo. Chia sẻ kiến thức bảo mật web"
    )
    assert len({variants["V1"], variants["V2"], variants["V3"]}) == 3
    for qtext in variants.values():
        assert "1.9" not in qtext
        assert "GOLD_RUBRIC_TEXT_SECRET" not in qtext
        assert "Ban tổ chức" not in qtext

    missing_row = {
        "record_id": "rec_2",
        "title": "Ngày hội Hiến máu",
        "description": "",
        "format": "",
        "Ma_Muc": "4.3",
    }
    mvars = serialize_query_variants(missing_row)
    assert mvars["V1"] == mvars["V2"] == mvars["V3"] == "query: Ngày hội Hiến máu"


def test_single_query_prefix_passed_to_embedder(tmp_path: Path, synthetic_workspace) -> None:
    df = pd.DataFrame(
        [
            {
                "record_id": "rec_1",
                "source_stt": "1",
                "event_family_id": "FAM_0001",
                "group_ref": "C1",
                "title": "Hội thảo AI",
                "description": "Giới thiệu mô hình ngôn ngữ lớn",
                "format": "Hội thảo",
                "Ma_Muc": "1.9",
            }
        ]
    )
    qdf, gdf = build_partition_queries_and_gold(df)
    assert_queries_contain_no_labels(qdf)
    assert list(gdf["Ma_Muc"]) == ["1.9"]

    fake_emb = synthetic_workspace["embedder"]
    vecs = generate_or_load_partition_query_vectors(
        queries_df=qdf,
        partition="dev",
        branch="sample",
        variant="V3",
        run_dir=tmp_path / "run",
        embedding_config={"model_name": "intfloat/multilingual-e5-small", "embedding_dimension": 384},
        query_config_hash="abc123def456",
        embedder=fake_emb,
    )
    assert vecs.shape == (1, 384)
    # DeterministicFakeEmbedder raises if prefix was doubled; recorded_raw_inputs confirms exact single prefix
    assert fake_emb.recorded_raw_inputs == [
        "query: Hội thảo AI. Hình thức: Hội thảo. Giới thiệu mô hình ngôn ngữ lớn"
    ]
