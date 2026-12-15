"""Unit and integration tests for the independent Only-Rubric v3.2 classifier.

Covers all required contracts:
  1. `event_matchable` true / false / null / invalid handling (dynamic scope)
  2. Criterion-to-group mapping and strict string criterion IDs ("3.1" != "3.10")
  3. Group scoring (DIRECT_GROUP, CHILD_AGGREGATION, HYBRID_GROUP) & criterion retrieval
     (GLOBAL_CRITERION, SOFT_HIERARCHICAL, max / top_k_mean / family_weighted)
  4. Positive vs negative / contrastive evidence & conflict guards
  5. Margins, boundary guards, 3.3 mobilization guard, edge-case guard, non-event guard
  6. NO_MATCH behavior and SKIPPED_NOT_EVENT behavior
  7. Deterministic execution across repeated runs
  8. Zero access to Sample branch (both AST static check & runtime poisoned-retriever test)
  9. Zero leakage from DB `category` or label fields in event dicts
 10. Cache invalidation whenever Rubric SHA-256 changes
 11. Edge cases: empty fields, long text, Vietnamese/English, empty format, criteria without anchors
 12. Real Rubric v3.2 file schema verification & AlgorithmRegistry integration
"""

from __future__ import annotations

import ast
import copy
import hashlib
import json
import math
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Sequence

import numpy as np
import pytest
import yaml

from src.classification.algorithms.algorithm_registry import build_default_registry
from src.classification.only_rubric import (
    DecisionPolicyConfig,
    OnlyRubricAlgorithmAdapter,
    OnlyRubricClassifier,
    OnlyRubricConfig,
    RubricEmbeddingCache,
    RubricPrototypeBuilder,
    RubricV32Loader,
)
from src.embedder import BaseEmbedder

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RUBRIC_V32_PATH = PROJECT_ROOT / "experiments" / "rubric_v3_2_owner_refined" / "rubric_v3_2.yaml"


class _DeterministicTopicEmbedder(BaseEmbedder):
    """Fast deterministic bag-of-concepts embedder for unit tests (zero network/model overhead)."""

    dimension: int = 16
    model_version: str = "deterministic-test-embedder-v1"
    model_revision: str = "test-rev-001"

    _CONCEPTS: List[Sequence[str]] = [
        ("học thuật", "olympic", "icpc", "cuộc thi học thuật", "1.6"),
        ("hội thảo", "seminar", "workshop", "hướng nghiệp", "cv", "doanh nghiệp", "1.9"),
        ("khảo sát", "điều tra xã hội", "2.3"),
        ("chính trị", "mác", "lịch sử", "văn nghệ", "thể thao", "3.1"),
        ("chạy bộ", "sức khỏe", "thanh niên khỏe", "3.2"),
        ("huy động lực lượng", "huy động sinh viên", "triệu tập", "3.3"),
        ("cấp lớp", "minigame", "phong trào", "trà chiều", "e-sports", "3.5"),
        ("tư vấn tuyển sinh", "ngày hội việc làm", "job fair", "3.8"),
        ("hiến máu", "4.2"),
        ("tình nguyện", "mùa hè xanh", "chủ nhật xanh", "chiến dịch", "4.3"),
        ("quyên góp", "gây quỹ", "ủng hộ", "4.5"),
        ("pháp luật", "hiến pháp", "tệ nạn", "dịch bệnh", "4.6"),
        ("công nghệ", "machine learning", "ai", "research", "english"),
        ("cộng đồng", "xã hội", "thiện nguyện"),
        ("clb", "chi hội", "đoàn khoa"),
        ("không liên quan", "quảng cáo bán nhà", "bất động sản", "xyzzy"),
    ]

    def _encode_one(self, text: str) -> List[float]:
        low = (text or "").lower()
        vec = np.zeros(self.dimension, dtype=np.float32)
        for idx, terms in enumerate(self._CONCEPTS):
            score = 0.0
            for t in terms:
                if t in low:
                    score += 1.0
            vec[idx] = score
        # Add tiny deterministic hash residual so orthogonal unrelated texts stay low-cosine
        digest = hashlib.sha256(low.encode("utf-8")).digest()
        if float(np.linalg.norm(vec)) < 1e-8:
            for i in range(self.dimension):
                vec[i] = ((digest[i] / 255.0) - 0.5) * 0.1
            vec[15] = 1.0
        norm = float(np.linalg.norm(vec))
        if norm > 1e-12:
            vec = vec / norm
        return [float(x) for x in vec.tolist()]

    def encode_queries(self, texts: Sequence[str]) -> List[List[float]]:
        return [self._encode_one(t) for t in texts]

    def encode_passages(self, texts: Sequence[str]) -> List[List[float]]:
        return [self._encode_one(t) for t in texts]


def _make_synthetic_v32_dict() -> Dict[str, Any]:
    """Minimal v3.2-schema dict exercising true/false/null/invalid, '3.1' vs '3.10', edge_case, contrastive."""
    return {
        "meta": {"version": "khtn-drl-rubric-v3.2-test"},
        "groups": [
            {
                "group_ref": "C1",
                "official_name": "Học tập và nghiên cứu khoa học",
                "group_semantic_summary": "Hội thảo seminar hướng nghiệp và cuộc thi học thuật Olympic ICPC",
            },
            {
                "group_ref": "C3",
                "official_name": "Hoạt động chính trị xã hội văn nghệ thể thao",
                "group_semantic_summary": "Cuộc thi văn nghệ thể thao, huy động lực lượng, hoạt động cấp lớp phong trào",
            },
            {
                "group_ref": "C4",
                "official_name": "Cộng đồng",
                "group_semantic_summary": "Hiến máu, tình nguyện mùa hè xanh, quyên góp gây quỹ, tuyên truyền pháp luật",
            },
            {
                "group_ref": "C5",
                "official_name": "Khuyến khích (không match event)",
                "group_semantic_summary": "",
            },
            {
                "group_ref": "P",
                "official_name": "Điểm trừ",
                "group_semantic_summary": "",
            },
        ],
        "criteria": [
            {
                "ref": "1.9",
                "group_ref": "C1",
                "official_name": "Hội thảo chuyên đề học thuật, kỹ năng, tư vấn hướng nghiệp",
                "official_text": "Tham gia hội thảo chuyên đề học thuật, kỹ năng, nghiên cứu khoa học, tư vấn hướng nghiệp",
                "plain_language_summary": "Seminar bộ môn, workshop kỹ năng viết CV, talkshow hướng nghiệp doanh nghiệp",
                "event_matchable": True,
                "semantic_description": "Hội thảo seminar workshop chuyên đề học thuật hướng nghiệp",
                "inclusion_rules": ["Seminar học thuật, workshop hướng nghiệp, chia sẻ CV doanh nghiệp"],
                "exclusion_rules": ["Không bao gồm trà chiều minigame e-sports phong trào cấp lớp"],
                "archetypes": [
                    {
                        "name": "Academic Seminar",
                        "core_purpose": "Trao đổi nghiên cứu học thuật",
                        "main_activity": "Tham dự seminar hội thảo chuyên đề",
                    }
                ],
                "positive_anchors": ["Workshop kỹ năng viết CV và định hướng nghề nghiệp doanh nghiệp"],
                "contrastive_examples": ["Trà chiều giải trí minigame e-sports phong trào cấp lớp"],
            },
            {
                "ref": "3.1",
                "group_ref": "C3",
                "official_name": "Cuộc thi chính trị, lịch sử, văn nghệ, thể thao",
                "official_text": "Tham gia cuộc thi về khoa học chính trị, lịch sử, văn hóa văn nghệ, thể dục thể thao",
                "plain_language_summary": "Cuộc thi văn nghệ thể thao lịch sử chính trị",
                "event_matchable": True,
                "semantic_description": "Cuộc thi văn nghệ thể thao lịch sử chính trị Mác Lênin",
                "inclusion_rules": ["Cuộc thi văn nghệ, thể thao, lịch sử"],
                "exclusion_rules": [],
                "archetypes": [],
                "positive_anchors": ["Cuộc thi văn nghệ thể thao sinh viên cấp khoa"],
                "contrastive_examples": [],
            },
            {
                "ref": "3.10",
                "group_ref": "C3",
                "official_name": "Tiêu chí 3.10 non-event",
                "official_text": "Đạt giải thưởng cấp thành trở lên",
                "event_matchable": False,
            },
            {
                "ref": "3.3",
                "group_ref": "C3",
                "official_name": "Tham gia các đợt huy động lực lượng cấp Trường, cấp Khoa",
                "official_text": "Tham gia các đợt huy động lực lượng cấp Trường, cấp Khoa",
                "plain_language_summary": "Huy động lực lượng sinh viên cổ vũ hỗ trợ sự kiện",
                "event_matchable": True,
                "semantic_description": "Huy động lực lượng huy động sinh viên triệu tập tham dự",
                "positive_anchors": ["Thông báo huy động lực lượng sinh viên tham dự lễ khai giảng"],
            },
            {
                "ref": "3.5",
                "group_ref": "C3",
                "official_name": "Hoạt động cấp lớp",
                "official_text": "Tham gia các hoạt động cấp lớp",
                "plain_language_summary": "Minigame, trà chiều, hoạt động phong trào cấp lớp CLB",
                "event_matchable": True,
                "semantic_description": "Hoạt động cấp lớp minigame phong trào CLB chi hội",
                "positive_anchors": ["Minigame phong trào cấp lớp trà chiều chi hội"],
                "contrastive_examples": ["Hội thảo seminar chuyên đề nghiên cứu học thuật doanh nghiệp"],
            },
            {
                "ref": "4.3",
                "group_ref": "C4",
                "official_name": "Tình nguyện viên vì cộng đồng",
                "official_text": "Là tình nguyện viên chiến dịch tình nguyện vì cộng đồng",
                "plain_language_summary": "Chiến dịch Mùa hè xanh, Chủ nhật xanh, tình nguyện trực tiếp",
                "event_matchable": True,
                "semantic_description": "Chiến dịch tình nguyện Mùa hè xanh Chủ nhật xanh vì cộng đồng",
                "positive_anchors": ["Chiến dịch tình nguyện Chủ nhật xanh vì cộng đồng"],
                "contrastive_examples": ["Hoạt động quyên góp gây quỹ ủng hộ không tham gia trực tiếp"],
            },
            {
                "ref": "4.5",
                "group_ref": "C4",
                "official_name": "Hoạt động quyên góp gây quỹ",
                "official_text": "Tham gia các hoạt động quyên góp gây quỹ",
                "plain_language_summary": "Quyên góp gây quỹ ủng hộ cộng đồng",
                "event_matchable": True,
                "semantic_description": "Quyên góp gây quỹ ủng hộ thiện nguyện cộng đồng",
                "positive_anchors": ["Chương trình quyên góp gây quỹ ủng hộ đồng bào"],
            },
            {
                "ref": "4.6",
                "group_ref": "C4",
                "official_name": "Tuyên truyền pháp luật, đẩy lùi tệ nạn, phòng chống dịch bệnh",
                "official_text": "Tuyên truyền Hiến pháp pháp luật tệ nạn phòng chống dịch bệnh",
                "plain_language_summary": "Tuyên truyền pháp luật và phòng chống dịch bệnh",
                "event_matchable": True,
                "edge_case": True,
                "operational_priority": "low_frequency_edge_case",
                "positive_anchors": [],  # Intentionally empty anchors to test no-anchor resilience
            },
            {
                "ref": "5.1",
                "group_ref": "C5",
                "official_name": "Chức vụ Ban cán sự lớp",
                "official_text": "Thành viên ban cán sự lớp",
                "event_matchable": False,
            },
            {
                "ref": "6.4",
                "group_ref": "P",
                "official_name": "Không tham gia Tuần sinh hoạt công dân",
                "official_text": "Không tham gia tuần sinh hoạt công dân",
                "event_matchable": False,
            },
            {
                "ref": "9.9",
                "group_ref": "C3",
                "official_name": "Tiêu chí chưa xác định event_matchable (null)",
                "official_text": "Chưa xác minh phạm vi sự kiện",
                "event_matchable": None,
            },
            {
                "ref": "9.8",
                "group_ref": "C3",
                "official_name": "Tiêu chí event_matchable giá trị lỗi",
                "official_text": "Giá trị không hợp lệ",
                "event_matchable": "maybe",
            },
        ],
        "open_questions": [
            {"id": "Q-009", "affected": ["3.3"], "summary": "Dấu hiệu nhận diện huy động lực lượng"},
        ],
        "resolved_questions": [
            {"id": "Q-001", "affected": ["3.5", "1.6"], "status": "resolved_by_project_owner"},
        ],
    }


def test_01_event_matchable_true_false_null_and_dynamic_scope() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    assert rubric.validation.is_valid
    assert rubric.validation.matchable_true_count == 7
    assert rubric.validation.matchable_false_count == 3
    assert rubric.validation.matchable_null_count == 1
    assert rubric.validation.matchable_invalid_count == 1
    # Dynamic eligible groups must include ONLY C1, C3, C4 (C5 and P have zero true criteria)
    assert set(rubric.eligible_groups) == {"C1", "C3", "C4"}
    assert "C5" not in rubric.eligible_groups
    assert "P" not in rubric.eligible_groups
    # False / null / invalid criteria must NOT appear in eligible_criteria or positive prototypes
    for forbidden in ("3.10", "5.1", "6.4", "9.9", "9.8"):
        assert forbidden not in rubric.eligible_criteria
    bank = RubricPrototypeBuilder(composition="multi_prototype_contrastive").build(rubric)
    proto_refs = {p.criterion_ref for p in bank.prototypes if p.criterion_ref is not None}
    assert proto_refs.isdisjoint({"3.10", "5.1", "6.4", "9.9", "9.8"})


def test_02_criterion_to_group_mapping_and_string_ids() -> None:
    d = _make_synthetic_v32_dict()
    rubric = RubricV32Loader.load_from_dict(d, strict=True)
    # "3.1" and "3.10" MUST remain distinct string keys
    assert "3.1" in rubric.criteria and "3.10" in rubric.criteria
    assert rubric.criteria["3.1"].event_matchable is True
    assert rubric.criteria["3.10"].event_matchable is False
    assert rubric.criteria["1.9"].group_ref == "C1"
    assert rubric.criteria["4.3"].group_ref == "C4"

    # Invalid group mapping must fail strict validation
    bad = copy.deepcopy(d)
    bad["criteria"][0]["group_ref"] = "C99"
    with pytest.raises(ValueError, match="unknown group_ref"):
        RubricV32Loader.load_from_dict(bad, strict=True)


def test_03_group_scoring_modes_and_criterion_retrieval_strategies() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    ev = {
        "event_id": 101,
        "title": "Workshop kỹ năng viết CV và hội thảo hướng nghiệp doanh nghiệp",
        "description": "Chương trình seminar định hướng nghề nghiệp dành cho sinh viên.",
        "format": "Workshop, Offline",
    }

    for g_mode in ("DIRECT_GROUP", "CHILD_AGGREGATION", "HYBRID_GROUP"):
        for c_strat in ("GLOBAL_CRITERION", "SOFT_HIERARCHICAL"):
            for agg in ("max", "top_k_mean", "family_weighted"):
                cfg = OnlyRubricConfig(
                    query_profile="Q3_TITLE_DESC_FORMAT",
                    group_scoring_mode=g_mode,
                    candidate_strategy=c_strat,
                    aggregation=agg,
                    top_k_groups=2,
                    decision_policy=DecisionPolicyConfig(
                        no_match_score_threshold=0.40,
                        min_predict_score=0.60,
                        min_criterion_margin=0.05,
                        min_group_margin=0.02,
                        min_supporting_families=1,
                    ),
                )
                clf = OnlyRubricClassifier(rubric=rubric, config=cfg, embedder=emb)
                out = clf.classify_event(ev)
                assert out["top1_candidate_group"] == "C1", (g_mode, c_strat, agg, out)
                assert out["top1_candidate_criterion"] == "1.9", (g_mode, c_strat, agg, out)
                assert out["status"] == "PREDICTED"
                assert out["metadata"]["sample_branch_used"] is False
                assert out["scores"]["score_semantics"] == "cosine_similarity_proxy_not_probability"
                assert out["calibration"]["calibrated"] is False
                assert out["calibration"]["calibrated_probability"] is None


def test_04_positive_vs_negative_contrastive_evidence() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    # Mixed query containing BOTH 1.9 positive terms AND 1.9 contrastive/negative terms (trà chiều minigame e-sports)
    ev_conflict = {
        "event_id": 202,
        "title": "Workshop trà chiều minigame e-sports phong trào cấp lớp",
        "description": "Sinh hoạt giải trí minigame phong trào cùng kỹ năng.",
    }
    cfg = OnlyRubricConfig(
        prototype_composition="multi_prototype_contrastive",
        use_contrastive_reranking=True,
        contrastive_penalty_weight=0.35,
        contrastive_margin_offset=0.05,
        decision_policy=DecisionPolicyConfig(
            no_match_score_threshold=0.30,
            min_predict_score=0.50,
            min_criterion_margin=0.01,
            min_group_margin=0.0,
            min_supporting_families=1,
        ),
    )
    clf = OnlyRubricClassifier(rubric=rubric, config=cfg, embedder=emb)
    out = clf.classify_event(ev_conflict)
    # Criterion 3.5 should beat 1.9 OR conflict should be flagged via contrastive penalty/guard
    by_ref = {c["criterion_ref"]: c for c in out["top_k_criteria"]}
    assert by_ref["1.9"]["max_negative_similarity"] is not None
    assert by_ref["1.9"]["contrastive_penalty"] > 0.0


def test_05_margins_review_guards_3_3_edge_case_and_non_event() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    cfg = OnlyRubricConfig(
        decision_policy=DecisionPolicyConfig(
            no_match_score_threshold=0.30,
            min_predict_score=0.55,
            min_criterion_margin=0.01,
            min_group_margin=0.0,
            min_supporting_families=1,
        ),
        require_3_3_mobilization_cue=True,
    )
    clf = OnlyRubricClassifier(rubric=rubric, config=cfg, embedder=emb)

    # 3.3 WITH explicit mobilization cue -> allowed to PREDICT
    ev_33_ok = {
        "title": "Thông báo huy động lực lượng sinh viên tham dự lễ khai giảng",
        "description": "Đoàn trường huy động sinh viên cổ vũ hỗ trợ chương trình.",
    }
    out_33_ok = clf.classify_event(ev_33_ok)
    assert out_33_ok["top1_candidate_criterion"] == "3.3"
    assert out_33_ok["status"] == "PREDICTED"

    # Mandatory non-event (Tuần sinh hoạt công dân -> Q-002 -> 6.4 false) -> NO_MATCH
    ev_shcd = {
        "title": "Thông báo Tuần sinh hoạt công dân đầu khóa năm học 2026",
        "description": "Bắt buộc đối với toàn thể sinh viên chính quy.",
    }
    out_shcd = clf.classify_event(ev_shcd)
    assert out_shcd["status"] == "NO_MATCH"
    assert any(r["rule_id"] == "GUARD_NON_EVENT_SIGNAL" for r in out_shcd["triggered_rules"])

    # Insufficient evidence (<3 tokens) -> NEEDS_REVIEW
    ev_short = {"title": "Hội thảo", "description": ""}
    out_short = clf.classify_event(ev_short)
    assert out_short["status"] in ("NEEDS_REVIEW", "NO_MATCH")
    if out_short["status"] == "NEEDS_REVIEW":
        assert any("GUARD_INSUFFICIENT_EVIDENCE" in r for r in out_short["review_reasons"])

    # Edge-case criterion 4.6 (with no anchors) still runs cleanly without crashing
    ev_46 = {
        "title": "Chương trình tuyên truyền pháp luật Hiến pháp phòng chống dịch bệnh",
        "description": "Nâng cao nhận thức đẩy lùi tệ nạn xã hội.",
    }
    out_46 = clf.classify_event(ev_46)
    assert out_46["top1_candidate_criterion"] == "4.6"


def test_06_no_match_and_skipped_not_event() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    cfg = OnlyRubricConfig(
        decision_policy=DecisionPolicyConfig(
            no_match_score_threshold=0.50,
            min_predict_score=0.75,
        )
    )
    clf = OnlyRubricClassifier(rubric=rubric, config=cfg, embedder=emb)

    # Completely unrelated advertisement -> NO_MATCH
    ev_unrel = {
        "title": "Quảng cáo bán nhà bất động sản xyzzy",
        "description": "Không liên quan hoạt động sinh viên.",
    }
    out_unrel = clf.classify_event(ev_unrel)
    assert out_unrel["status"] == "NO_MATCH"
    assert out_unrel["predicted_criterion"] is None
    assert out_unrel["predicted_group"] is None
    assert len(out_unrel["no_match_reasons"]) >= 1

    # Cancelled or empty text -> SKIPPED_NOT_EVENT
    out_empty = clf.classify_event({"title": "   ", "description": None})
    assert out_empty["status"] == "SKIPPED_NOT_EVENT"
    out_cancel = clf.classify_event({"title": "Hội thảo AI", "description": "desc", "is_cancelled": True})
    assert out_cancel["status"] == "SKIPPED_NOT_EVENT"


def test_07_deterministic_execution() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    events = [
        {"event_id": 1, "title": "Seminar học thuật Machine Learning", "description": "Workshop hướng nghiệp CV"},
        {"event_id": 2, "title": "Chiến dịch Chủ nhật xanh tình nguyện", "description": "Tình nguyện viên vì cộng đồng"},
        {"event_id": 3, "title": "Chương trình quyên góp gây quỹ ủng hộ", "description": "Gây quỹ thiện nguyện"},
    ]
    clf1 = OnlyRubricClassifier(rubric=rubric, embedder=emb)
    clf2 = OnlyRubricClassifier(rubric=rubric, embedder=emb)
    out1 = clf1.classify_batch(events)
    out2 = clf2.classify_batch(events)
    assert json.dumps(out1, sort_keys=True, ensure_ascii=False) == json.dumps(out2, sort_keys=True, ensure_ascii=False)


def test_08_zero_access_to_sample_branch_static_and_runtime() -> None:
    # 1. Static AST check across all files in src/classification/only_rubric/
    pkg_dir = PROJECT_ROOT / "src" / "classification" / "only_rubric"
    forbidden_tokens = ("sample_retriever", "SampleRetriever", "sample_embeddings", "hierarchical_two_stage_knn")
    for py_file in pkg_dir.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    for bad in forbidden_tokens:
                        assert bad not in alias.name, f"Forbidden import {alias.name} in {py_file.name}"
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                for bad in forbidden_tokens:
                    assert bad not in mod, f"Forbidden import-from {mod} in {py_file.name}"

    # 2. Runtime poisoned SampleRetriever check via AlgorithmRegistry adapter
    class _PoisonedSampleRetriever:
        def __getattr__(self, item: str) -> Any:
            raise AssertionError(f"Only-Rubric adapter MUST NEVER touch SampleRetriever.{item}!")

    registry = build_default_registry()
    assert "only_rubric_v3_2" in registry.list_algorithms()
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    adapter = registry.create(
        "only_rubric_v3_2",
        sample_retriever=_PoisonedSampleRetriever(),  # type: ignore[arg-type]
        rubric_retriever=None,
        rubric_data={},
        params={"validated_rubric": rubric, "embedder": emb},
    )
    assert isinstance(adapter, OnlyRubricAlgorithmAdapter)
    qvec = np.asarray(emb.encode_query("Workshop kỹ năng viết CV hướng nghiệp"), dtype=np.float32)
    pred = adapter.classify(qvec, event_context={"title": "Workshop kỹ năng viết CV hướng nghiệp", "description": "Seminar"})
    assert pred.algorithm_name == "only_rubric_v3_2"
    assert pred.stage1_sample_scores == []
    assert pred.stage2_sample_scores == []
    assert pred.sample_neighbors == []
    assert pred.top_raw_sample_similarity is None
    assert pred.algorithm_metadata["sample_branch_used"] is False


def test_09_zero_use_of_db_category_as_input_or_gt() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    clf = OnlyRubricClassifier(rubric=rubric, embedder=emb)

    ev_clean = {
        "event_id": 55,
        "title": "Chiến dịch Mùa hè xanh tình nguyện vì cộng đồng",
        "description": "Tuyển tình nguyện viên tham gia hoạt động cộng đồng.",
    }
    ev_with_wrong_category = {
        **ev_clean,
        "category": "1",
        "db_category": "1",
        "Ma_Muc": "1.6",
        "predicted_criterion_ref": "1.6",
    }
    out_clean = clf.classify_event(ev_clean)
    out_dirty = clf.classify_event(ev_with_wrong_category)
    assert json.dumps(out_clean, sort_keys=True) == json.dumps(out_dirty, sort_keys=True)


def test_10_cache_invalidation_on_rubric_sha_change() -> None:
    emb = _DeterministicTopicEmbedder()
    with tempfile.TemporaryDirectory(prefix="only_rubric_cache_test_") as td:
        cache = RubricEmbeddingCache(embedder=emb, cache_dir=Path(td))
        d1 = _make_synthetic_v32_dict()
        r1 = RubricV32Loader.load_from_dict(d1, strict=True)
        b1 = RubricPrototypeBuilder().build(r1)

        idx1 = cache.get_or_build_prototype_index(b1)
        assert not idx1.reused_from_cache
        assert cache.proto_cache_misses == 1
        assert cache.proto_cache_hits == 0

        # Same Rubric SHA -> cache HIT
        idx1_again = cache.get_or_build_prototype_index(b1)
        assert idx1_again.reused_from_cache
        assert cache.proto_cache_hits == 1

        # Modify Rubric content -> different SHA -> cache MISS (invalidated!)
        d2 = copy.deepcopy(d1)
        d2["criteria"][0]["plain_language_summary"] += " (updated v3.2.1)"
        r2 = RubricV32Loader.load_from_dict(d2, strict=True)
        assert r2.rubric_sha256 != r1.rubric_sha256
        b2 = RubricPrototypeBuilder().build(r2)
        idx2 = cache.get_or_build_prototype_index(b2)
        assert not idx2.reused_from_cache
        assert idx2.cache_key != idx1.cache_key
        assert cache.proto_cache_misses == 2


def test_11_edge_cases_long_text_bilingual_empty_format() -> None:
    rubric = RubricV32Loader.load_from_dict(_make_synthetic_v32_dict(), strict=True)
    emb = _DeterministicTopicEmbedder()
    clf = OnlyRubricClassifier(
        rubric=rubric,
        config=OnlyRubricConfig(query_profile="Q3_TITLE_DESC_FORMAT"),
        embedder=emb,
    )
    ev_long = {
        "title": "International AI Research Seminar & English Workshop 2026",
        "description": ("Hội thảo học thuật nghiên cứu khoa học " * 300).strip(),
        "format": "Online, Offline",  # delivery-only -> stripped cleanly -> empty semantic format tokens
    }
    q_body = clf.build_query_body(ev_long, "Q3_TITLE_DESC_FORMAT")
    assert "Hình thức:" not in q_body  # delivery-only tokens stripped
    out = clf.classify_event(ev_long)
    assert out["status"] in ("PREDICTED", "NEEDS_REVIEW", "NO_MATCH")


def test_12_real_rubric_v32_file_verification() -> None:
    if not RUBRIC_V32_PATH.exists():
        pytest.skip("Real Rubric v3.2 file not present")
    rubric = RubricV32Loader.load(RUBRIC_V32_PATH, expected_version_substring="v3.2", strict=True)
    assert rubric.version == "khtn-drl-rubric-v3.2-owner-refined"
    assert rubric.validation.is_valid
    assert rubric.validation.total_criteria == 51
    assert rubric.validation.matchable_true_count == 12
    assert rubric.validation.matchable_false_count == 39
    assert rubric.validation.matchable_null_count == 0
    assert list(rubric.eligible_groups) == ["C1", "C2", "C3", "C4"]
    assert rubric.validation.resolved_questions_count == 12
    assert rubric.validation.open_questions_count == 5
    assert rubric.criteria["4.6"].edge_case is True
    assert rubric.criteria["3.1"].event_matchable is True
    assert rubric.criteria["3.10"].event_matchable is False


def test_13_boundary_pair_reranker_four_pairs_and_mixed_abstention() -> None:
    from src.classification.only_rubric import BoundaryPairReranker, CriterionScoreEntry

    reranker = BoundaryPairReranker(activation_gap=0.04, max_rerank_shift=0.025)

    def _entry(ref: str, grp: str, score: float) -> CriterionScoreEntry:
        return CriterionScoreEntry(
            rank=1,
            criterion_ref=ref,
            group_ref=grp,
            official_name=ref,
            final_score=score,
            positive_score=score,
            max_raw_positive_similarity=score,
            max_negative_similarity=None,
            contrastive_penalty=0.0,
            family_scores={"official_definition": score},
            family_contributions={"official_definition": score},
            supporting_families_count=1,
            positive_prototype_count=1,
            top_positive_hits=(),
            top_negative_hits=(),
        )

    # 1) 1.9 vs 3.5: academic seminar (C1 > C3 + academic cues) should flip 3.5 -> 1.9
    res_19, evs_19 = reranker.rerank(
        event={"title": "Seminar học thuật nghiên cứu khoa học bộ môn", "description": "Báo cáo viên giảng viên chia sẻ chuyên đề"},
        global_entries=[_entry("3.5", "C3", 0.850), _entry("1.9", "C1", 0.845)],
        direct_group_scores={"C1": 0.86, "C3": 0.82},
    )
    assert res_19[0].criterion_ref == "1.9"
    assert any(e.pair == "1.9<->3.5" and e.winner == "1.9" for e in evs_19)

    # 2) 1.6 vs 3.5: Olympic faculty academic competition should flip 3.5 -> 1.6
    res_16, evs_16 = reranker.rerank(
        event={"title": "Kỳ thi Olympic Toán sinh viên cấp Khoa", "description": "Cuộc thi học thuật vòng loại toàn trường"},
        global_entries=[_entry("3.5", "C3", 0.850), _entry("1.6", "C1", 0.844)],
        direct_group_scores={"C1": 0.85, "C3": 0.81},
    )
    assert res_16[0].criterion_ref == "1.6"
    assert any(e.pair == "1.6<->3.5" and e.winner == "1.6" for e in evs_16)

    # 3) 3.1 vs 3.5: organizational level — cấp trường + cuộc thi văn nghệ -> 3.1; cấp lớp chi đoàn -> 3.5
    res_31, _ = reranker.rerank(
        event={"title": "Hội thi Văn nghệ truyền thống cấp Trường", "description": "Đoàn trường tổ chức vòng chung kết"},
        global_entries=[_entry("3.5", "C3", 0.850), _entry("3.1", "C3", 0.845)],
        direct_group_scores={"C3": 0.85},
    )
    assert res_31[0].criterion_ref == "3.1"

    res_35, _ = reranker.rerank(
        event={"title": "Sinh hoạt Chi đoàn cấp lớp giao lưu văn nghệ", "description": "Ban cán sự lớp tổ chức minigame"},
        global_entries=[_entry("3.1", "C3", 0.850), _entry("3.5", "C3", 0.846)],
        direct_group_scores={"C3": 0.85},
    )
    assert res_35[0].criterion_ref == "3.5"

    # 4) 4.3 vs 4.5: pure donation -> 4.5; direct volunteering -> 4.3; mixed -> zero shift!
    res_45, _ = reranker.rerank(
        event={"title": "Chương trình quyên góp gây quỹ ủng hộ đồng bào", "description": "Đóng góp qua số tài khoản STK hoặc mua hàng gây quỹ"},
        global_entries=[_entry("4.3", "C4", 0.850), _entry("4.5", "C4", 0.844)],
        direct_group_scores={"C4": 0.86},
    )
    assert res_45[0].criterion_ref == "4.5"

    res_43, _ = reranker.rerank(
        event={"title": "Chiến dịch tình nguyện Mùa hè xanh ra quân dọn rác", "description": "Tuyển chiến sĩ tình nguyện tham gia trực tiếp"},
        global_entries=[_entry("4.5", "C4", 0.850), _entry("4.3", "C4", 0.844)],
        direct_group_scores={"C4": 0.86},
    )
    assert res_43[0].criterion_ref == "4.3"

    res_mix, evs_mix = reranker.rerank(
        event={"title": "Chiến dịch Xuân tình nguyện vừa tuyển chiến sĩ vừa bán hàng gây quỹ", "description": "Tham gia trực tiếp và quyên góp STK"},
        global_entries=[_entry("4.3", "C4", 0.850), _entry("4.5", "C4", 0.848)],
        direct_group_scores={"C4": 0.86},
    )
    assert res_mix[0].criterion_ref == "4.3"  # unchanged (zero shift)
    assert len(evs_mix) == 0

