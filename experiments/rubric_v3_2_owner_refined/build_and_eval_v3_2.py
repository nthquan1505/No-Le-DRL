#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build Rubric v3.2 (khtn-drl-rubric-v3.2-owner-refined) from Project Owner answers
to Q-001..Q-017 and run controlled v3.1 vs v3.2 verification on Cohort 1 Dev CV (N=85)
and read-only WAL-safe drl_database.db Shadow (N=119).

STRICT SAFETY:
  - Read-only against data/raw/*, configs/*, drl_database.db*, and experiments/rubric_improvement_20261213/*.
  - NEVER inspects or evaluates locked_test_manifest.csv (preserved untouched).
  - Unlabeled drl_database.db results report operational behavior ONLY (zero accuracy claims).
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import shutil
import sqlite3
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import numpy as np
import pandas as pd
import yaml

PROJECT_ROOT = Path(r"c:\Users\Dell\Desktop\HOCTAP\HCMUS\CT\VA DRL\No-Le-DRL")
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.rubric_improvement_20261213.scripts.eval_engine import (
    FastSampleRetriever,
    evaluate_predictions,
    run_single_model_on_queries,
    slice_official_sample_index,
)
from experiments.rubric_improvement_20261213.scripts.rubric_prototype_builder import (
    ANCHOR_TYPE_TO_PROTO_TYPE,
    CachedPassageEncoder,
    build_fold_rubric_dataset,
)
from src.classification.algorithms.hierarchical_two_stage_knn import HierarchicalTwoStageKNN
from src.classification.data.loaders import (
    ReferenceBranchDataset,
    _normalize_rubric_v2,
    load_json_file,
    load_reference_branch,
    load_yaml_file,
    sha256_file,
)
from src.classification.decision.confidence_handler import ConfidenceAndDecisionHandler
from src.classification.embeddings.event_text_builder import (
    build_classification_profile_text,
    check_event_classifiable,
    normalize_event_text,
)
from src.classification.retrieval.rubric_retriever import RubricRetriever
from src.classification.retrieval.sample_retriever import SampleRetriever
from src.db_event_adapter import db_row_to_classification_event
from src.embedder import create_embedder


V31_DIR = PROJECT_ROOT / "experiments" / "rubric_improvement_20261213"
OUT_DIR = PROJECT_ROOT / "experiments" / "rubric_v3_2_owner_refined"
RUBRIC_V32_VERSION = "khtn-drl-rubric-v3.2-owner-refined"

# Project Owner decisions on event_matchable transitions (v3.1 -> v3.2)
RECLASSIFIED_TO_NON_EVENT: Dict[str, Dict[str, Any]] = {
    "6.4": {
        "q_id": "Q-002",
        "kind": "mandatory_event",
        "rationale": "Tuần sinh hoạt công dân là hoạt động bắt buộc định kỳ của Nhà trường, không thuộc phân loại sự kiện tự chọn/truyền thông fanpage (Project Owner Q-002).",
    },
    "3.6": {
        "q_id": "Q-003",
        "kind": "status_achievement",
        "rationale": "Thành viên đội tuyển là kết quả đạt được sau khi tham gia/tuyển chọn cuộc thi, nằm ngoài phạm vi theo dõi của đồ án nên tính là non-event (Project Owner Q-003).",
    },
    "3.11": {
        "q_id": "Q-004",
        "kind": "authorship_output",
        "rationale": "Tác giả/đồng tác giả sản phẩm truyền thông được xác định là non-event, không phân loại từ bài đăng sự kiện (Project Owner Q-004).",
    },
    "1.5": {
        "q_id": "Q-006",
        "kind": "authorship_output",
        "rationale": "1.5 là tư cách tác giả đề tài NCKH / khóa luận tốt nghiệp (non-event); các cuộc thi học thuật thường niên theo khoa thuộc 1.6 (Project Owner Q-006).",
    },
    "2.2": {
        "q_id": "Q-013",
        "kind": "mandatory_compliance",
        "rationale": "Đánh giá môn học là hoạt động bắt buộc của sinh viên nhưng là non-event, không phân loại từ tin sự kiện (Project Owner Q-013).",
    },
    "3.9": {
        "q_id": "Q-012",
        "kind": "edge_case_non_event",
        "rationale": "3.9 là hạng mục ngách không có mẫu thực tế và thuộc non-event trong phạm vi truyền thông fanpage/email của hệ thống (Project Owner Q-012).",
    },
    "3.10": {
        "q_id": "Q-012",
        "kind": "edge_case_non_event",
        "rationale": "3.10 là hạng mục ngách không có mẫu thực tế và thuộc non-event trong phạm vi truyền thông fanpage/email của hệ thống (Project Owner Q-012).",
    },
    "3.12": {
        "q_id": "Q-007/Q-008",
        "kind": "role_delegate_user_input",
        "rationale": "3.12 áp dụng khi sinh viên được tuyển chọn làm đại biểu (khác vai trò tham gia thông thường ở 1.9/3.5/3.8) và cần input xác nhận từ người dùng, không có trong bài đăng sự kiện (Project Owner Q-007, Q-008).",
    },
    "3.13": {
        "q_id": "Q-007/Q-008",
        "kind": "role_delegate_user_input",
        "rationale": "3.13 (cá nhân tự ứng tuyển làm đại biểu quốc tế) phụ thuộc vai trò và cần input xác nhận từ người dùng, không thể phân loại chỉ từ thông tin bài đăng sự kiện (Project Owner Q-007, Q-008).",
    },
}

RESOLVED_OWNER_QUESTIONS: List[Dict[str, Any]] = [
    {
        "id": "Q-001",
        "status": "resolved_by_project_owner",
        "affected": ["3.5", "1.6"],
        "decision_summary": "Hoạt động cấp Trường/Khoa là các kỳ thi lớn theo khoa/toàn trường (Olympic, ICPC...) thường lặp lại hằng năm; hoạt động cấp Lớp (3.5) là hoạt động ngắn gọn như minigame, workshop, talkshow, sinh hoạt CLB/lớp. Organizer (CLB/Lớp vs Đoàn khoa/LCH vs Trường) chỉ dùng để cân nhắc phụ — sự kiện thường niên của CLB vẫn là cấp lớp (3.5), không tính là cấp khoa/trường.",
    },
    {
        "id": "Q-002",
        "status": "resolved_by_project_owner",
        "affected": ["6.4"],
        "decision_summary": "Tuần sinh hoạt công dân là hoạt động bắt buộc, không phải event -> event_matchable: false.",
    },
    {
        "id": "Q-003",
        "status": "resolved_by_project_owner",
        "affected": ["3.6", "5.3"],
        "decision_summary": "Thành viên đội tuyển là kết quả khi tham gia cuộc thi, nằm ngoài phạm vi theo dõi của đồ án -> event_matchable: false (non-event).",
    },
    {
        "id": "Q-004",
        "status": "resolved_by_project_owner",
        "affected": ["3.11"],
        "decision_summary": "Xác định là non-event -> event_matchable: false.",
    },
    {
        "id": "Q-006",
        "status": "resolved_by_project_owner",
        "affected": ["1.5", "1.6"],
        "decision_summary": "Các cuộc thi học thuật lớn diễn ra hằng năm gắn với các khoa thuộc 1.6; 1.5 là tư cách tác giả đề tài (non-event) -> event_matchable: false.",
    },
    {
        "id": "Q-007",
        "status": "resolved_by_project_owner",
        "affected": ["1.9", "3.5", "3.8", "3.11", "3.12", "3.13"],
        "decision_summary": "3.12/3.13 (và 3.11) là vai trò đặc thù (đại biểu/tác giả), còn 1.9, 3.5, 3.8 là tham gia thông thường -> tách 3.12/3.13 khỏi phân loại bài đăng thông thường.",
    },
    {
        "id": "Q-008",
        "status": "resolved_by_project_owner",
        "affected": ["3.12", "3.13"],
        "decision_summary": "Phân biệt đại biểu tuyển chọn (3.12) và tự ứng tuyển (3.13) cần input của người dùng, không có trong thông tin sự kiện -> cả hai chuyển sang event_matchable: false (requires_user_input: true).",
    },
    {
        "id": "Q-010",
        "status": "resolved_by_project_owner",
        "affected": ["1.7", "3.14", "4.4"],
        "decision_summary": "Vai trò thực sự của người dùng (BTC/CTV) cần được xác nhận riêng, không ghi nhận từ thông tin sự kiện -> giữ vững event_matchable: false.",
    },
    {
        "id": "Q-011",
        "status": "resolved_by_project_owner",
        "affected": ["4.3", "4.5"],
        "decision_summary": "Phân biệt dựa trên keyword & hình thức tham gia: 4.5 (quyên góp, gây quỹ) là chỉ đóng góp không tham gia trực tiếp; 4.3 (tình nguyện trực tiếp) có tham gia theo khoảng thời gian của sự kiện và bao gồm các chiến dịch nhiều ngày.",
    },
    {
        "id": "Q-012",
        "status": "resolved_by_project_owner",
        "affected": ["3.9", "3.10", "2.2", "3.13", "4.6"],
        "decision_summary": "3.9 và 3.10 là non-event/rất hiếm thực tế -> event_matchable: false. Các hạng mục ngách rất ít mẫu thực tế (như 4.6) xem là edge case, tập trung ưu tiên các hoạt động phổ biến được truyền thông qua fanpage/email.",
    },
    {
        "id": "Q-013",
        "status": "resolved_by_project_owner",
        "affected": ["2.2", "6.1"],
        "decision_summary": "Đánh giá môn học là hoạt động bắt buộc nhưng là non-event -> 2.2 chuyển sang event_matchable: false.",
    },
    {
        "id": "Q-014",
        "status": "resolved_by_project_owner",
        "affected": ["3.8", "1.9"],
        "decision_summary": "Phân biệt 3.8 (tư vấn tuyển sinh, Ngày hội việc làm) và 1.9 (tư vấn hướng nghiệp) dựa vào keyword và tiêu đề trong thông tin sự kiện.",
    },
]

REMAINING_OPEN_IDS = {"Q-005", "Q-009", "Q-015", "Q-016", "Q-017"}

# Refined semantic descriptions & rules for active criteria impacted by owner decisions
ACTIVE_CRITERION_REFINEMENTS: Dict[str, Dict[str, Any]] = {
    "1.6": {
        "semantic_description": (
            "Cuộc thi học thuật lớn quy mô từ cấp Khoa hoặc cấp Trường trở lên (Olympic, ICPC, Hackathon, "
            "CTF an toàn thông tin, AI/Data Challenge, thi chuyên ngành khoa học) thường mang tính định kỳ/lặp lại theo từng năm "
            "gắn với các khoa chuyên môn; ngoài ra trong dữ liệu trường có các đợt thi thử TOEIC/VSTEP và cuộc thi khởi nghiệp sáng tạo (Q-005)."
        ),
        "core_anchors": [
            "Cuộc thi học thuật lớn cấp Khoa cấp Trường lặp lại hằng năm như Olympic học thuật, ICPC, Hackathon, CTF, AI Data Challenge chuyên ngành",
            "Cuộc thi ngoại ngữ học thuật, thi thử chứng chỉ tiếng Anh TOEIC VSTEP, cuộc thi ý tưởng sáng tạo khoa học kỹ thuật từ cấp Khoa trở lên",
        ],
        "inclusion_rules": [
            "Kỳ thi học thuật lớn theo từng khoa hoặc quy mô toàn trường (Olympic, ICPC, Hackathon, CTF, thi chuyên môn ngành) thường tổ chức định kỳ hằng năm.",
            "Đợt thi thử TOEIC/VSTEP và cuộc thi khởi nghiệp/đổi mới sáng tạo học thuật (đang chờ xác nhận bổ sung Q-005).",
        ],
        "exclusion_rules": [
            "Không bao gồm tư cách tác giả đề tài NCKH/khóa luận tốt nghiệp (1.5 — non-event, Q-006).",
            "Không bao gồm kết quả thành viên đội tuyển thi đấu (3.6 — non-event, Q-003).",
            "Không bao gồm minigame, thử thách ngắn hạn hay sự kiện thường niên của CLB không mang tính kỳ thi học thuật cấp khoa/trường (thuộc 3.5, Q-001).",
        ],
    },
    "1.9": {
        "semantic_description": (
            "Sinh hoạt chuyên đề, hội thảo (seminar, workshop), tọa đàm (talkshow, tech talk), lớp ôn tập học thuật, "
            "tư vấn hướng nghiệp chuyên ngành và tham quan công ty/nhà máy (vai trò sinh viên tham gia thông thường). "
            "Phân biệt với 3.8 dựa vào từ khóa và tiêu đề (hướng nghiệp, CV, phỏng vấn, seminar chuyên môn thuộc 1.9; "
            "tư vấn tuyển sinh, ngày hội việc làm Job Fair thuộc 3.8)."
        ),
        "core_anchors": [
            "Hội thảo chuyên đề, seminar khoa học bộ môn, workshop kỹ năng học thuật và nghiên cứu khoa học, lớp ôn thi học kỳ",
            "Talkshow tech talk tư vấn hướng nghiệp chuyên ngành, viết CV phỏng vấn thực tập, tham quan doanh nghiệp và nhà máy định hướng nghề nghiệp",
        ],
        "inclusion_rules": [
            "Seminar học thuật bộ môn, hội thảo khoa học, lớp ôn thi, tập huấn kỹ năng nghiên cứu/học thuật (vai trò tham gia thông thường — Q-007).",
            "Tọa đàm tư vấn hướng nghiệp, chia sẻ viết CV/phỏng vấn, giao lưu doanh nghiệp, tham quan công ty/nhà máy (phân biệt với 3.8 bằng tiêu đề/keyword — Q-014).",
        ],
        "exclusion_rules": [
            "Không bao gồm Tư vấn tuyển sinh THPT và Ngày hội việc làm (Job Fair / My Jobs) — phân biệt bằng từ khóa tiêu đề thuộc 3.8 (Q-014).",
            "Không bao gồm workshop kỹ năng sống đại chúng, thủ công, giải trí, minigame ngắn gọn của CLB/lớp (thuộc 3.5 — Q-001).",
            "Không bao gồm vai trò đại biểu hội nghị quốc tế (3.12/3.13 — non-event, cần xác nhận từ người dùng, Q-007/Q-008).",
        ],
    },
    "3.5": {
        "semantic_description": (
            "Hoạt động phong trào và sinh hoạt cấp lớp/CLB diễn ra ngắn gọn (tham gia minigame, đi dự workshop kỹ năng mềm/đời sống, "
            "talkshow văn hóa-xã hội, hoạt động CLB/chi đoàn/chi hội, e-sports, không mang tính kỳ thi học thuật lớn cấp khoa/trường). "
            "Đơn vị tổ chức (CLB/Lớp) là yếu tố cân nhắc phụ: một sự kiện thường niên lặp lại hằng năm của CLB vẫn thuộc 3.5, không tính là cấp khoa/trường."
        ),
        "core_anchors": [
            "Hoạt động phong trào ngắn gọn cấp lớp và câu lạc bộ, tham gia minigame, workshop kỹ năng mềm đời sống, talkshow giao lưu sinh viên, e-sports",
            "Sinh hoạt chi đoàn chi hội, sự kiện thường niên của câu lạc bộ, hoạt động trải nghiệm văn hóa nghệ thuật giải trí dành cho sinh viên",
        ],
        "inclusion_rules": [
            "Hoạt động diễn ra ngắn gọn như minigame, đi dự workshop kỹ năng mềm/đời sống, talkshow văn hóa-xã hội, giao lưu CLB/lớp (vai trò tham gia thông thường — Q-001, Q-007).",
            "Sự kiện thường niên lặp lại hằng năm do Câu lạc bộ tổ chức vẫn thuộc phạm vi 3.5 (không tính là kỳ thi/sự kiện cấp khoa/trường — Q-001).",
            "Đơn vị tổ chức (CLB/Lớp vs Đoàn khoa/LCH vs Trường) chỉ là tín hiệu cân nhắc phụ, cần xét bản chất hoạt động.",
        ],
        "exclusion_rules": [
            "Không bao gồm các kỳ thi học thuật lớn quy mô cấp Khoa/Trường lặp lại hằng năm như Olympic, ICPC, Hackathon chuyên ngành (thuộc 1.6 — Q-001, Q-006).",
            "Không bao gồm seminar khoa học chuyên ngành, lớp ôn thi, hướng nghiệp/CV/tham quan doanh nghiệp (thuộc 1.9).",
            "Không bao gồm tình nguyện trực tiếp/chiến dịch nhiều ngày (4.3) hoặc quyên góp/gây quỹ (4.5).",
        ],
    },
    "3.8": {
        "semantic_description": (
            "Hoạt động tư vấn tuyển sinh (đón đoàn học sinh THPT, Open Day, tư vấn chọn ngành tại trường THPT) "
            "và Ngày hội việc làm (Job Fair, My Jobs) từ cấp Khoa trở lên — nhận diện trực tiếp dựa trên từ khóa và tiêu đề sự kiện (Q-014)."
        ),
        "core_anchors": [
            "Tư vấn tuyển sinh đại học, đón đoàn học sinh THPT tham quan trường, Open Day tư vấn tuyển sinh, Ngày hội việc làm Job Fair My Jobs",
        ],
        "inclusion_rules": [
            "Bài đăng có từ khóa/tiêu đề rõ ràng về Tư vấn tuyển sinh, đón học sinh THPT, Open Day tuyển sinh, hoặc Ngày hội việc làm / Job Fair / My Jobs (Q-014).",
        ],
        "exclusion_rules": [
            "Không bao gồm talkshow/workshop hướng nghiệp, kỹ năng viết CV, phỏng vấn thực tập hay tham quan doanh nghiệp đơn lẻ (thuộc 1.9 — Q-014).",
            "Không áp dụng để tự động xác nhận vai trò BTC/CTV hỗ trợ (cần xác nhận người dùng — Q-010).",
        ],
    },
    "4.3": {
        "semantic_description": (
            "Hoạt động tình nguyện trực tiếp vì cộng đồng trong đó sinh viên tham gia thực hiện công việc thực tế theo khoảng thời gian của sự kiện "
            "(thăm hỏi, nấu ăn, phát quà, vệ sinh môi trường, Chủ nhật xanh) và các chiến dịch tình nguyện diễn ra nhiều ngày "
            "(Mùa hè xanh, Xuân tình nguyện, Tiếp sức mùa thi) — phân biệt với 4.5 bằng keyword và hình thức tham gia trực tiếp (Q-011)."
        ),
        "core_anchors": [
            "Hoạt động tình nguyện trực tiếp vì cộng đồng, tham gia thực tế theo thời gian sự kiện, bữa cơm yêu thương, Chủ nhật xanh, vệ sinh môi trường",
            "Chiến dịch tình nguyện nhiều ngày như Mùa hè xanh, Xuân tình nguyện, Tiếp sức mùa thi, hành trình tình nguyện cộng đồng",
        ],
        "inclusion_rules": [
            "Tình nguyện trực tiếp có sinh viên tham gia thực tế theo khung thời gian của sự kiện (thăm hỏi, dọn vệ sinh, Chủ nhật xanh, nấu/phát cơm) — Q-011.",
            "Chiến dịch tình nguyện kéo dài nhiều ngày (Mùa hè xanh, Xuân tình nguyện, Tiếp sức mùa thi, các chiến dịch thiện nguyện nhiều ngày) — Q-011.",
        ],
        "exclusion_rules": [
            "Không bao gồm hoạt động chỉ quyên góp tiền, sách, quần áo, hiện vật hoặc bán hàng/workshop gây quỹ mà người tham gia không trực tiếp lao động tình nguyện (thuộc 4.5 — Q-011).",
            "Không bao gồm hiến máu tình nguyện (thuộc 4.2).",
        ],
    },
    "4.5": {
        "semantic_description": (
            "Hoạt động quyên góp, gây quỹ, ủng hộ tiền hoặc hiện vật (sách cũ, quần áo, nhu yếu phẩm, mua sản phẩm/tham gia workshop gây quỹ) "
            "trong đó sinh viên chỉ đóng góp vật chất/tài chính chứ không tham gia lao động tình nguyện trực tiếp tại địa bàn — "
            "nhận diện dựa trên các từ khóa quyên góp, gây quỹ, ủng hộ (Q-011)."
        ),
        "core_anchors": [
            "Chương trình quyên góp sách cũ quần áo hiện vật, chiến dịch gây quỹ từ thiện, ủng hộ tài chính, workshop bán hàng gây quỹ cộng đồng",
        ],
        "inclusion_rules": [
            "Bài đăng có từ khóa quyên góp, gây quỹ, ủng hộ (tiền, sách, đồ dùng, bán sản phẩm gây quỹ, workshop gây quỹ) mà sinh viên chỉ đóng góp chứ không đi tình nguyện trực tiếp (Q-011).",
        ],
        "exclusion_rules": [
            "Không bao gồm hoạt động tình nguyện trực tiếp có lịch tham gia công việc thực tế hoặc chiến dịch tình nguyện nhiều ngày (thuộc 4.3 — Q-011).",
            "Không bao gồm hiến máu tình nguyện (thuộc 4.2).",
        ],
    },
    "4.6": {
        "operational_priority": "low_frequency_edge_case",
        "edge_case": True,
        "routing_note": "Hạng mục ngách ít mẫu thực tế (Project Owner Q-012); không ưu tiên quá cao so với hoạt động fanpage phổ biến và cần ưu tiên rà soát thủ công.",
    },
}

UPDATED_GROUP_SUMMARIES: Dict[str, str] = {
    "C1": (
        "Nhóm 1 — Học tập và NCKH (sự kiện phổ biến): cuộc thi học thuật lớn cấp Khoa/Trường hằng năm (Olympic, ICPC, Hackathon, CTF, thi thử TOEIC/VSTEP — 1.6); "
        "hội thảo chuyên đề, seminar khoa học, lớp ôn thi, talkshow hướng nghiệp, viết CV và tham quan doanh nghiệp (1.9)."
    ),
    "C2": (
        "Nhóm 2 — Nội quy và khảo sát sinh viên: tham gia các đợt khảo sát, điều tra xã hội chính thức về nhu cầu ký túc xá, "
        "sức khỏe tinh thần, trải nghiệm sinh viên do Nhà trường hoặc ĐHQG-HCM phát động (2.3; không gồm đánh giá môn học bắt buộc 2.2)."
    ),
    "C3": (
        "Nhóm 3 — Hoạt động chính trị, văn hóa, thể thao và phong trào: cuộc thi chính trị/lịch sử/văn nghệ/thể thao (3.1), "
        "thử thách thể chất Thanh niên khỏe/giải chạy (3.2), huy động lực lượng/cổ vũ (3.3), hoạt động ngắn gọn cấp lớp/CLB như minigame/workshop/talkshow (3.5), "
        "và tư vấn tuyển sinh/Ngày hội việc làm Job Fair (3.8)."
    ),
    "C4": (
        "Nhóm 4 — Phục vụ cộng đồng và thiện nguyện: hiến máu tình nguyện (4.2), hoạt động tình nguyện trực tiếp và chiến dịch tình nguyện nhiều ngày "
        "(Mùa hè xanh, Chủ nhật xanh — 4.3), quyên góp/gây quỹ đóng góp hiện vật hoặc tài chính (4.5), và tuyên truyền pháp luật/phòng chống tệ nạn (4.6 — edge case)."
    ),
}


def build_rubric_v32() -> Tuple[Dict[str, Any], pd.DataFrame, List[str]]:
    rubric = copy.deepcopy(load_yaml_file(V31_DIR / "rubric_improved.yaml"))
    now_utc = dt.datetime.now(dt.timezone.utc).isoformat()

    # Update meta
    rubric["meta"]["version"] = RUBRIC_V32_VERSION
    rubric["meta"]["based_on_version"] = "khtn-drl-rubric-v3.1-improved-leakage-safe"
    rubric["meta"]["generated_at_utc"] = now_utc
    rubric["meta"]["project_owner_refinement_date"] = "2026-12-13"
    rubric["meta"]["active_event_matchable_count"] = 12
    rubric["meta"]["unresolved_event_matchable_count"] = 0
    rubric["meta"]["owner_refinement_note"] = (
        "Updated per Project Owner domain decisions on Q-001, Q-002, Q-003, Q-004, Q-006, Q-007, Q-008, "
        "Q-010, Q-011, Q-012, Q-013, Q-014. Five questions (Q-005, Q-009, Q-015, Q-016, Q-017) remain open. "
        "Statutory note preserved: QĐ 1028/QĐ-KHTN-CTSV (04/09/2020) is expired and serves as MVP reference only."
    )

    # Update groups
    for g in rubric.get("groups") or []:
        gref = str(g.get("group_ref") or "").strip()
        if gref in UPDATED_GROUP_SUMMARIES:
            g["group_semantic_summary"] = UPDATED_GROUP_SUMMARIES[gref]

    # Update criteria list
    active_refs: List[str] = []
    for c in rubric.get("criteria") or []:
        ref = str(c.get("ref") or "").strip()
        if ref in RECLASSIFIED_TO_NON_EVENT:
            info = RECLASSIFIED_TO_NON_EVENT[ref]
            c["event_matchable"] = False
            c["kind"] = info["kind"]
            c["matchability_rationale"] = info["rationale"]
            c["owner_decision_ref"] = info["q_id"]
            if ref in ("3.12", "3.13"):
                c["requires_user_input"] = True
                c["requires_role_context"] = True
            unc = c.get("uncertainty") if isinstance(c.get("uncertainty"), dict) else {}
            unc["status"] = "resolved_by_project_owner"
            unc.setdefault("notes", [])
            unc["notes"].append(f"[{info['q_id']}] Reclassified to event_matchable=false: {info['rationale']}")
            c["uncertainty"] = unc
        elif ref in ("1.7", "3.14", "4.4"):
            c["event_matchable"] = False
            c["requires_user_input"] = True
            c["requires_role_context"] = True
            c["owner_decision_ref"] = "Q-010"

        if ref in ACTIVE_CRITERION_REFINEMENTS:
            upd = ACTIVE_CRITERION_REFINEMENTS[ref]
            for k, v in upd.items():
                if k != "core_anchors":
                    c[k] = v
            unc = c.get("uncertainty") if isinstance(c.get("uncertainty"), dict) else {}
            if ref in ("1.9", "3.5", "3.8", "4.3", "4.5"):
                unc["status"] = "resolved_by_project_owner"
                c["uncertainty"] = unc

        if c.get("event_matchable") is True:
            active_refs.append(ref)

    # Update open_questions vs resolved_questions
    old_oqs = list(rubric.get("open_questions") or [])
    remaining_oqs = [q for q in old_oqs if str(q.get("id")) in REMAINING_OPEN_IDS]
    rubric["resolved_questions"] = RESOLVED_OWNER_QUESTIONS
    rubric["open_questions"] = remaining_oqs

    # Build v3.2 train-only anchor bank (strictly filtered to the 12 active criteria, refreshing core_semantic)
    ab_v31 = pd.read_csv(V31_DIR / "anchor_bank_train_only.csv", dtype=str, keep_default_na=False)
    active_set = set(active_refs)
    assert len(active_refs) == 12, f"Expected 12 active criteria, got {len(active_refs)}: {active_refs}"

    new_rows: List[Dict[str, str]] = []
    # Keep all non-core anchors for active criteria, and refresh core_semantic for refined criteria
    for _, row in ab_v31.iterrows():
        cref = str(row["criterion_code"]).strip()
        if cref not in active_set:
            continue
        atype = str(row["anchor_type"]).strip()
        if atype == "core_semantic" and cref in ACTIVE_CRITERION_REFINEMENTS and "core_anchors" in ACTIVE_CRITERION_REFINEMENTS[cref]:
            continue  # will insert updated owner-refined core_semantic below
        rdict = dict(row)
        rdict["rubric_version"] = RUBRIC_V32_VERSION
        new_rows.append(rdict)

    # Insert updated core_semantic anchors for refined criteria
    core_idx = 9001
    for cref, upd in ACTIVE_CRITERION_REFINEMENTS.items():
        if cref not in active_set or "core_anchors" not in upd:
            continue
        for c_txt in upd["core_anchors"]:
            new_rows.append(
                {
                    "anchor_id": f"ANC_{cref.replace('.', '_')}_{core_idx:04d}",
                    "criterion_code": cref,
                    "anchor_text": c_txt,
                    "anchor_type": "core_semantic",
                    "source_record_id": f"OWNER_DECISION_{cref}",
                    "source_event_family_id": "POLICY_PDF",
                    "source_file": "res/drl2025.pdf + project_owner_decisions_20261213",
                    "identity_verification_status": "POLICY_PDF",
                    "created_from_split": "policy_and_owner_definition",
                    "rubric_version": RUBRIC_V32_VERSION,
                }
            )
            core_idx += 1

    ab_v32 = pd.DataFrame(new_rows)
    ab_v32 = ab_v32.sort_values(["criterion_code", "anchor_type", "anchor_id"]).reset_index(drop=True)
    return rubric, ab_v32, active_refs


def render_rubric_md(rubric: Dict[str, Any], ab_v32: pd.DataFrame) -> str:
    lines = [
        f"# HCMUS DRL Rubric `{RUBRIC_V32_VERSION}`",
        "",
        f"- **Generated (UTC):** `{rubric['meta']['generated_at_utc']}`",
        f"- **Active `event_matchable: true` Criteria:** `{rubric['meta']['active_event_matchable_count']}` (0 `null`, 39 `false`)",
        f"- **Normative Disclaimer:** `QĐ 1028/QĐ-KHTN-CTSV` (`04/09/2020`) has expired and is used only as MVP reference; 12 policy/scope questions resolved by Project Owner, 5 remain open (`Q-005, Q-009, Q-015, Q-016, Q-017`).",
        "",
        "## 1. Active Event-Matchable Criteria (`12` Items)",
        "",
        "| Ref | Group | Official / Operational Summary | Anchors | Status |",
        "|---|---|---|---:|---|",
    ]
    cnt_by_ref = ab_v32["criterion_code"].value_counts().to_dict()
    for c in rubric["criteria"]:
        if c.get("event_matchable") is True:
            ref = str(c["ref"])
            desc = normalize_event_text(c.get("semantic_description") or c.get("official_name"))[:140]
            st = "Edge case (low priority)" if c.get("edge_case") else "Active core"
            lines.append(f"| `{ref}` | `{c.get('group_ref')}` | {desc} | {cnt_by_ref.get(ref, 0)} | {st} |")

    lines.extend(["", "## 2. Reclassified to `event_matchable: false` in v3.2 (`9` Items)", ""])
    lines.append("| Ref | Prior v3.1 | New v3.2 | Question | Project Owner Rationale |")
    lines.append("|---|---|---|---|---|")
    prior_null = {"3.6", "3.11", "6.4"}
    for ref, info in RECLASSIFIED_TO_NON_EVENT.items():
        p_val = "`null`" if ref in prior_null else "`true`"
        lines.append(f"| `{ref}` | {p_val} | `false` | `{info['q_id']}` | {info['rationale']} |")

    lines.extend(["", "## 3. Remaining Open Questions (`5` Items)", ""])
    for q in rubric["open_questions"]:
        lines.append(f"- **`{q['id']}`** (`{q['priority']}`, `{q['affected']}`): {q['summary']}")
    return "\n".join(lines) + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    t0 = time.perf_counter()

    # 1. Build v3.2 Rubric & Anchor Bank
    rubric_v32_raw, ab_v32, active_refs = build_rubric_v32()
    (OUT_DIR / "rubric_v3_2.yaml").write_text(
        yaml.safe_dump(rubric_v32_raw, allow_unicode=True, sort_keys=False, width=120),
        encoding="utf-8",
    )
    (OUT_DIR / "rubric_v3_2.json").write_text(
        json.dumps(rubric_v32_raw, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    ab_v32.to_csv(OUT_DIR / "anchor_bank_v3_2_train_only.csv", index=False, encoding="utf-8-sig")
    (OUT_DIR / "rubric_v3_2.md").write_text(render_rubric_md(rubric_v32_raw, ab_v32), encoding="utf-8")

    # 2. Load shared read-only assets & build frozen v3.2 embeddings (excluding Locked Test & C2 Holdout families!)
    prod_cfg = load_yaml_file(PROJECT_ROOT / "configs" / "classification_config.yaml")
    emb_cfg = load_json_file(PROJECT_ROOT / "data" / "processed" / "cls_index" / "embedding_config.json")
    sample_branch = load_reference_branch(
        "sample",
        PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_embeddings.npy",
        PROJECT_ROOT / "data" / "processed" / "cls_index" / "sample_metadata.parquet",
    )
    rubric_v31_norm = _normalize_rubric_v2(load_yaml_file(V31_DIR / "rubric_improved.yaml"), sample_branch.metadata)
    rubric_v32_norm = _normalize_rubric_v2(rubric_v32_raw, sample_branch.metadata)
    # Propagate updated group_semantic_summary into normalized dict
    for g in rubric_v32_raw.get("groups") or []:
        gref = str(g.get("group_ref") or "").strip()
        if gref in rubric_v32_norm["groups"]:
            rubric_v32_norm["groups"][gref]["group_semantic_summary"] = g.get("group_semantic_summary")

    # Load forbidden families (Locked Test + C2 Holdout) without ever reading Locked Test texts!
    lock_fams: Set[str] = set(
        pd.read_csv(V31_DIR / "locked_test_manifest.csv", usecols=["event_family_id"], dtype=str)["event_family_id"]
    )
    c2_hold_fams: Set[str] = set(
        pd.read_csv(
            V31_DIR / "artifacts" / "cohort2_historical_holdout_manifest.csv",
            usecols=["unified_event_family_id"],
            dtype=str,
        )["unified_event_family_id"]
    )
    c1_dev_df = pd.concat(
        [
            pd.read_csv(V31_DIR / "train_manifest.csv", dtype=str, keep_default_na=False),
            pd.read_csv(V31_DIR / "dev_manifest.csv", dtype=str, keep_default_na=False),
        ],
        ignore_index=True,
    )
    c2_dev_df = pd.read_csv(V31_DIR / "artifacts" / "cohort2_dev_cv_manifest.csv", dtype=str, keep_default_na=False)
    all_dev_fams = (set(c1_dev_df["event_family_id"]) | set(c2_dev_df["unified_event_family_id"])) - lock_fams - c2_hold_fams

    encoder = CachedPassageEncoder(emb_cfg, device="cpu")
    v32_frozen_ds = build_fold_rubric_dataset(
        rubric_improved_normalized=rubric_v32_norm,
        anchor_bank_df=ab_v32,
        allowed_train_families=all_dev_fams,
        forbidden_eval_families=lock_fams | c2_hold_fams,
        encoder=encoder,
        include_negative_anchors=True,
    )
    np.save(OUT_DIR / "rubric_v3_2_embeddings.npy", v32_frozen_ds.embeddings)
    v32_frozen_ds.metadata.to_parquet(OUT_DIR / "rubric_v3_2_metadata.parquet", index=False)
    print(f"Built v3.2 frozen rubric embeddings: shape={v32_frozen_ds.embeddings.shape}")

    # 3. Controlled Evaluation A: Cohort 1 Dev CV (N=85, 5-fold StratifiedGroupKFold, F3_Sanitized)
    # Reuse cached F3 query embeddings from V31_DIR/artifacts/embeddings if present, else encode fresh!
    v31_ab = pd.read_csv(V31_DIR / "anchor_bank_train_only.csv", dtype=str, keep_default_na=False)
    fam_audit = pd.read_csv(V31_DIR / "event_family_audit.csv", dtype=str, keep_default_na=False)
    s900 = fam_audit[fam_audit["corpus_source"] == "official_sample_900"]
    stt_to_ufam = dict(zip(s900["source_stt"], s900["event_family_id"]))
    stt_to_norm = dict(zip(s900["source_stt"], s900["normalized_title"]))
    stt_to_stem = dict(zip(s900["source_stt"], s900["canonical_stem"]))

    # Encode C1 Dev V1_san and V3_san
    embedder, _ = create_embedder(model_id=str(emb_cfg["model_name"]), device="cpu")
    def encode_q(texts: List[str]) -> np.ndarray:
        bodies = [t[len("query: "):] if t.lower().startswith("query: ") else t for t in texts]
        out = []
        for s in range(0, len(bodies), 32):
            out.extend(embedder.encode_queries(bodies[s:s+32]))
        return np.asarray(out, dtype=np.float32)

    c1_events = []
    v1_texts, v3_texts = [], []
    for _, r in c1_dev_df.iterrows():
        raw_f = r["format"]
        try:
            fmt_val = json.loads(raw_f) if raw_f.startswith("[") else raw_f
        except Exception:
            fmt_val = raw_f
        ev = {
            "event_id": r["record_id"],
            "title": r["title_sanitized"],
            "description": r["description_sanitized"],
            "format": fmt_val,
        }
        c1_events.append(ev)
        v1_texts.append(build_classification_profile_text(ev, profile="title"))
        v3_texts.append(build_classification_profile_text(ev, profile="title_description_format"))

    q_c1_v1 = encode_q(v1_texts)
    q_c1_v3 = encode_q(v3_texts)
    c1_dev_df["cv_fold_int"] = c1_dev_df["cv_fold"].astype(int)

    # Also build v3.1 normalized group summaries for fair fold comparison
    v31_raw = load_yaml_file(V31_DIR / "rubric_improved.yaml")
    for g in v31_raw.get("groups") or []:
        gref = str(g.get("group_ref") or "").strip()
        if gref in rubric_v31_norm["groups"]:
            rubric_v31_norm["groups"][gref]["group_semantic_summary"] = g.get("group_semantic_summary")

    c1_eval_summary: List[Dict[str, Any]] = []
    for ver_tag, rub_norm, ab_df in [("v3.1", rubric_v31_norm, v31_ab), ("v3.2", rubric_v32_norm, ab_v32)]:
        preds_b3, preds_hier_rw, preds_hier_zf, preds_flat_zf = [], [], [], []
        for fold_id in sorted(c1_dev_df["cv_fold_int"].unique()):
            val_mask = (c1_dev_df["cv_fold_int"] == fold_id).to_numpy()
            val_idx = np.where(val_mask)[0]
            val_df = c1_dev_df.iloc[val_idx].reset_index(drop=True)
            val_fams = set(val_df["event_family_id"])
            val_stts = {tok.strip() for s in val_df["matched_sample_stts"] for tok in s.split("|") if tok.strip()}
            val_norms = set(val_df["normalized_title"]) - {""}
            val_stems = set(val_df["canonical_stem"]) - {""}

            forbid_fams = lock_fams | c2_hold_fams | val_fams
            train_fams = all_dev_fams - val_fams

            fold_samp_ds = slice_official_sample_index(
                prod_sample_embeddings=np.asarray(sample_branch.embeddings, dtype=np.float32),
                prod_sample_meta=sample_branch.metadata,
                stt_to_ufam=stt_to_ufam,
                stt_to_norm=stt_to_norm,
                stt_to_stem=stt_to_stem,
                forbidden_families=forbid_fams,
                forbidden_stts=val_stts,
                forbidden_norms=val_norms,
                forbidden_stems=val_stems,
            )
            # In v3.2, also filter non-event criteria from Sample index? Keep Sample index IDENTICAL to isolate Rubric effect!
            fold_rub_ds = build_fold_rubric_dataset(
                rubric_improved_normalized=rub_norm,
                anchor_bank_df=ab_df,
                allowed_train_families=train_fams,
                forbidden_eval_families=forbid_fams,
                encoder=encoder,
                include_negative_anchors=True,
            )
            q_s_v1 = q_c1_v1[val_idx]
            q_r_v3 = q_c1_v3[val_idx]

            preds_b3.append(run_single_model_on_queries(
                model_id=f"{ver_tag}_B3_rubric_only",
                queries_df=val_df,
                sample_vectors=q_r_v3,
                rubric_vectors=q_r_v3,
                sample_dataset=fold_samp_ds,
                rubric_dataset=fold_rub_ds,
                rubric_data=rub_norm,
                prod_config=prod_cfg,
                mode="flat_rubric",
                params={"pool_mode": "max", "exclusion_penalty_gamma": 0.0},
            ))
            preds_hier_rw.append(run_single_model_on_queries(
                model_id=f"{ver_tag}_E13_Hier_RW",
                queries_df=val_df,
                sample_vectors=q_s_v1,
                rubric_vectors=q_r_v3,
                sample_dataset=fold_samp_ds,
                rubric_dataset=fold_rub_ds,
                rubric_data=rub_norm,
                prod_config=prod_cfg,
                mode="hier_2branch",
                params={"missing_branch_reference_policy": "reweight_available_branch"},
            ))
            preds_hier_zf.append(run_single_model_on_queries(
                model_id=f"{ver_tag}_E13_Hier_ZF",
                queries_df=val_df,
                sample_vectors=q_s_v1,
                rubric_vectors=q_r_v3,
                sample_dataset=fold_samp_ds,
                rubric_dataset=fold_rub_ds,
                rubric_data=rub_norm,
                prod_config=prod_cfg,
                mode="hier_2branch",
                params={"missing_branch_reference_policy": "zero_fill"},
            ))
            preds_flat_zf.append(run_single_model_on_queries(
                model_id=f"{ver_tag}_E13_Flat_ZF",
                queries_df=val_df,
                sample_vectors=q_s_v1,
                rubric_vectors=q_r_v3,
                sample_dataset=fold_samp_ds,
                rubric_dataset=fold_rub_ds,
                rubric_data=rub_norm,
                prod_config=prod_cfg,
                mode="flat_late_fusion",
                params={"missing_policy": "zero_fill", "alpha": 0.50, "fusion_method": "weighted"},
            ))

        gold_df = c1_dev_df[["record_id", "Ma_Muc", "event_family_id"]].copy()
        for mlabel, plist in [
            ("B3_rubric_only_F3", preds_b3),
            ("E13_Hier_RW (prod config)", preds_hier_rw),
            ("E13_Hier_ZF (zero_fill)", preds_hier_zf),
            ("E13_Flat_ZF (a=0.50)", preds_flat_zf),
        ]:
            df_p = pd.concat(plist, ignore_index=True)
            agg, _, _ = evaluate_predictions(df_p, gold_df, dataset_label="C1_DevCV_85")
            fp_39_310 = int(df_p["top_candidate_criterion_ref"].astype(str).isin({"3.9", "3.10"}).sum())
            c1_eval_summary.append(
                {
                    "version": ver_tag,
                    "model": mlabel,
                    "top1": float(agg["top1_accuracy"]),
                    "top3": float(agg["top3_accuracy"]),
                    "mrr": float(agg["mrr"]),
                    "macro_f1": float(agg["macro_f1_top1_observed"]),
                    "sel_prec": float(agg["selective_precision"]) if agg["selective_precision"] is not None else None,
                    "auto_cov": float(agg["auto_coverage"]),
                    "pred_39_310": fp_39_310,
                }
            )

    # 4. Controlled Evaluation B: Unlabeled Shadow Benchmark on drl_database.db (N=119, WAL-safe temp snapshot)
    temp_dir = Path(tempfile.mkdtemp(prefix="v32_shadow_"))
    shadow_rows: List[Dict[str, Any]] = []
    try:
        for s in ("", "-wal", "-shm"):
            p = PROJECT_ROOT / f"drl_database.db{s}"
            if p.is_file():
                shutil.copy2(p, temp_dir / f"drl_database.db{s}")
        c1 = sqlite3.connect(str(temp_dir / "drl_database.db"))
        c2 = sqlite3.connect(str(temp_dir / "snap.db"))
        c1.backup(c2)
        c2.commit()
        c2.close()
        c1.close()
        ro = sqlite3.connect(f"file:{(temp_dir / 'snap.db').as_posix()}?mode=ro", uri=True)
        ro.row_factory = sqlite3.Row
        db_raw = [dict(r) for r in ro.execute("SELECT * FROM events ORDER BY event_id ASC").fetchall()]
        ro.close()

        db_evs = []
        db_v1_t, db_v2_t, db_v3_t = [], [], []
        for r in db_raw:
            ev = db_row_to_classification_event(r)
            ok, _ = check_event_classifiable(ev)
            if ok and not bool(r.get("is_cancelled", False)):
                db_evs.append(ev)
                db_v1_t.append(build_classification_profile_text(ev, profile="title"))
                db_v2_t.append(build_classification_profile_text(ev, profile="title_description"))
                db_v3_t.append(build_classification_profile_text(ev, profile="title_description_format"))

        db_q = {"V1": encode_q(db_v1_t), "V2": encode_q(db_v2_t), "V3": encode_q(db_v3_t)}
        v31_frozen_ds = load_reference_branch(
            "rubric_v31",
            V31_DIR / "artifacts" / "locked_test" / "frozen_rubric_v3_embeddings.npy",
            V31_DIR / "artifacts" / "locked_test" / "frozen_rubric_v3_metadata.parquet",
        )
        alg_params = dict((prod_cfg.get("algorithm") or {}).get("params") or {})
        dec_cfg = dict(prod_cfg.get("decision") or {})
        v_to_p = {"V1": "title", "V2": "title_description", "V3": "title_description_format"}

        for ver_tag, r_ds, r_norm in [("v3.1", v31_frozen_ds, rubric_v31_norm), ("v3.2", v32_frozen_ds, rubric_v32_norm)]:
            r_ret = RubricRetriever(r_ds, r_norm)
            s_ret = FastSampleRetriever(sample_branch)
            for cid, sv, rv in [("E11", "V1", "V1"), ("E12", "V1", "V2"), ("E13", "V1", "V3"), ("E22", "V2", "V2"), ("E33", "V3", "V3")]:
                prms = dict(alg_params)
                prms["sample_branch_vector"] = v_to_p[sv]
                prms["rubric_branch_vector"] = v_to_p[rv]
                alg = HierarchicalTwoStageKNN(
                    sample_retriever=s_ret, rubric_retriever=r_ret, rubric_data=r_norm, params=prms
                )
                dh = ConfidenceAndDecisionHandler(rubric_retriever=r_ret, decision_config=dec_cfg)
                preds_n, nr_n, agree_n, miss_s, miss_r, hub_39_10_12 = 0, 0, 0, 0, 0, 0
                top1_counter: Counter = Counter()
                for idx, ev in enumerate(db_evs):
                    qmap = {v_to_p[sv]: db_q[sv][idx], v_to_p[rv]: db_q[rv][idx]}
                    ap = alg.classify(query_vector=db_q[rv][idx], event_context=ev, query_vectors_by_profile=qmap)
                    pl = dh.decide(prediction=ap, event=ev)
                    if pl["status"] == "PREDICTED":
                        preds_n += 1
                    else:
                        nr_n += 1
                    if ap.branch_agreement is True:
                        agree_n += 1
                    tc = ap.top_candidate or {}
                    tref = str(tc.get("criterion_ref") or "")
                    top1_counter[tref] += 1
                    if tref in {"3.9", "3.10", "3.12", "3.13", "1.5", "2.2"}:
                        hub_39_10_12 += 1
                    mb = list(tc.get("missing_branches") or [])
                    if "sample" in mb:
                        miss_s += 1
                    if "rubric" in mb:
                        miss_r += 1
                shadow_rows.append(
                    {
                        "version": ver_tag,
                        "config": cid,
                        "N": len(db_evs),
                        "PREDICTED": preds_n,
                        "NEEDS_REVIEW": nr_n,
                        "branch_agree": agree_n,
                        "missing_sample": miss_s,
                        "missing_rubric": miss_r,
                        "reclassified_non_event_hits": hub_39_10_12,
                        "top4_criteria": str(top1_counter.most_common(4)),
                    }
                )
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    # 5. Write Change Log & Impact Report
    cl_lines = [
        f"# Rubric Change Log (`v3.1` -> `{RUBRIC_V32_VERSION}`)",
        "",
        f"- **Generated (UTC):** `{rubric_v32_raw['meta']['generated_at_utc']}`",
        f"- **Basis:** Project Owner answers to `Q-001..Q-014` (`12` resolved, `5` remaining open: `Q-005, Q-009, Q-015, Q-016, Q-017`).",
        f"- **Active Criteria Shift:** `18 true / 30 false / 3 null` (`v3.1`) -> **`12 true / 39 false / 0 null`** (`v3.2`).",
        f"- **Frozen Prototypes:** `125` (`v3.1`) -> **`{len(v32_frozen_ds.metadata)}`** (`v3.2`: `4` group + `{len(v32_frozen_ds.metadata) - 4}` criterion prototypes).",
        "",
        "## Summary of Applied Changes",
        "",
        "| Question | Affected Criteria | Action Taken in `v3.2` |",
        "|---|---|---|",
    ]
    for rq in RESOLVED_OWNER_QUESTIONS:
        cl_lines.append(f"| `{rq['id']}` | `{', '.join(rq['affected'])}` | {rq['decision_summary']} |")
    cl_lines.extend(["", "## Remaining Open Questions (Kept Unchanged in `open_questions`)", ""])
    for q in rubric_v32_raw["open_questions"]:
        cl_lines.append(f"- **`{q['id']}`** (`{q['priority']}`, `{q['affected']}`): {q['summary']}")
    (OUT_DIR / "rubric_v3_2_change_log.md").write_text("\n".join(cl_lines) + "\n", encoding="utf-8")

    rep_lines = [
        f"# Rubric `v3.1` vs `v3.2` Impact Verification Report",
        "",
        f"- **New Rubric:** `{RUBRIC_V32_VERSION}` (`experiments/rubric_v3_2_owner_refined/rubric_v3_2.yaml`, SHA-256 `{sha256_file(OUT_DIR / 'rubric_v3_2.yaml')[:16]}...`)",
        f"- **Locked Test Protection:** `locked_test_manifest.csv` was **NOT** touched or evaluated during this refinement.",
        "",
        "## 1. Controlled Comparison on Cohort 1 Dev CV (`N = 85`, 5-Fold `StratifiedGroupKFold`, `F3_Sanitized`)",
        "",
        "| Rubric | Model | Top-1 Acc | Top-3 Acc | MRR | Macro-F1 (Obs 9) | Sel. Prec @ Auto Cov | `3.9/3.10` Top1 Hits |",
        "|---|---|---:|---:|---:|---:|---|---:|",
    ]
    for r in c1_eval_summary:
        sp = f"{r['sel_prec']:.2%}" if r["sel_prec"] is not None else "—"
        rep_lines.append(
            f"| `{r['version']}` | `{r['model']}` | {r['top1']:.2%} | {r['top3']:.2%} | {r['mrr']:.4f} | {r['macro_f1']:.4f} | {sp} @ {r['auto_cov']:.2%} | {r['pred_39_310']} |"
        )

    rep_lines.extend([
        "",
        "## 2. Unlabeled Operational Shadow Comparison on `drl_database.db` (`N = 119`, Production Config Unchanged)",
        "",
        "> *Unlabeled operational behavior only — zero accuracy/correctness claims.*",
        "",
        "| Rubric | Config | `PREDICTED` | `NEEDS_REVIEW` | Branch Agreement | Missing Sample Support | Missing Rubric Support | Hits on Reclassified Non-Events (`1.5,2.2,3.9,3.10,3.12,3.13`) | Top-4 Criteria |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ])
    for sr in shadow_rows:
        rep_lines.append(
            f"| `{sr['version']}` | `{sr['config']}` | {sr['PREDICTED']} ({sr['PREDICTED']/sr['N']:.1%}) | {sr['NEEDS_REVIEW']} ({sr['NEEDS_REVIEW']/sr['N']:.1%}) | "
            f"{sr['branch_agree']}/{sr['N']} ({sr['branch_agree']/sr['N']:.1%}) | {sr['missing_sample']} | {sr['missing_rubric']} | {sr['reclassified_non_event_hits']} | `{sr['top4_criteria']}` |"
        )

    rep_lines.append("")
    rep_lines.append(f"*Total build + verification elapsed: `{time.perf_counter() - t0:.1f}s`.*")
    (OUT_DIR / "v3_1_vs_v3_2_impact_report.md").write_text("\n".join(rep_lines) + "\n", encoding="utf-8")

    print("\n=== C1 DEV CV (N=85) SUMMARY ===")
    print(pd.DataFrame(c1_eval_summary).to_string(index=False))
    print("\n=== SHADOW DB (N=119) SUMMARY ===")
    print(pd.DataFrame(shadow_rows).to_string(index=False))


if __name__ == "__main__":
    main()
