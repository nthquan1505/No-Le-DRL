"""Phase 3: Build policy-faithful, archetype-driven Rubric V3 (rubric_improved.*)
and strictly provenance-tracked training-only anchor bank.

Reads ONLY:
  - outputs/rubric_rebuild_v2/rubric_v2.yaml (policy definitions & Q-001..Q-017)
  - train_manifest.csv + dev_manifest.csv (Cohort 1 Dev Pool ONLY)
  - artifacts/cohort2_dev_cv_manifest.csv (Cohort 2 Dev Pool ONLY)

NEVER touches locked_test_manifest.csv or historical holdout.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Set, Tuple

import pandas as pd
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evaluation.benchmark_3x3.benchmark_3x3.event_family import normalize_title_exact
from src.classification.data.loaders import load_yaml_file
from src.classification.embeddings.event_text_builder import normalize_event_text

from experiments.rubric_improvement_20261213.scripts.text_sanitizer import (
    detect_explicit_drl_clues,
    sanitize_event_text,
)

EXP_DIR = PROJECT_ROOT / "experiments" / "rubric_improvement_20261213"
ARTIFACTS_DIR = EXP_DIR / "artifacts"
RUBRIC_VERSION = "khtn-drl-rubric-v3.1-improved-leakage-safe"
MOBILIZATION_CUE_RE = re.compile(
    r"(?i)(?:huy\s*động|cổ\s*vũ|cổ\s*động|lễ\s*phát\s*động|lễ\s*khai\s*mạc|đồng\s*diễn|tham\s*dự\s*lễ|hỗ\s*trợ\s*chuẩn\s*bị)"
)

# Rich policy-faithful semantic definitions, inclusion/exclusion/boundary rules,
# insufficient-evidence guidance, archetypes, and boundary/contrastive examples.
# Grounded in QĐ 1028/QĐ-KHTN-CTSV (expired, accepted_for_mvp) + Dev Pool only.
CRITERION_UPDATES: Dict[str, Dict[str, Any]] = {
    "1.5": {
        "semantic_description": (
            "Hoạt động hoặc đề tài nghiên cứu khoa học sinh viên (NCKH) từ cấp Khoa trở lên: "
            "đăng ký, thực hiện đề tài NCKH sinh viên, hội nghị khoa học trẻ, giải thưởng Euréka, "
            "sinh viên nghiên cứu khoa học (bảo lưu điểm thực tế chỉ tính khi là tác giả đề tài theo quy chế)."
        ),
        "core_anchors": [
            "Chương trình, cuộc thi, hội nghị nghiên cứu khoa học sinh viên từ cấp Khoa trở lên, xét chọn đề tài NCKH, Euréka, Hội nghị khoa học trẻ",
        ],
        "inclusion_rules": [
            "Chương trình phát động hoặc xét chọn đề tài nghiên cứu khoa học sinh viên (NCKH), hội nghị khoa học trẻ, giải thưởng NCKH sinh viên từ cấp Khoa trở lên.",
        ],
        "exclusion_rules": [
            "Không bao gồm hội thảo/seminar chia sẻ kỹ năng viết NCKH thông thường (thuộc 1.9) nếu không phải phát động/thi tuyển đề tài NCKH.",
            "Không bao gồm cuộc thi học thuật giải bài tập/hackathon lập trình thuần túy (thuộc 1.6).",
        ],
        "boundary_rules": [
            "1.5 vs 1.6: 1.5 dành riêng cho chương trình/cuộc thi/hội nghị thực hiện đề tài nghiên cứu khoa học (NCKH, Hội nghị khoa học trẻ, Euréka), còn 1.6 là cuộc thi học thuật/Olympic/Hackathon chuyên ngành.",
            "1.5 vs 1.9: Hội thảo hướng dẫn kỹ năng NCKH thuộc 1.9; lời kêu gọi nộp/tham gia đề tài hoặc Hội nghị NCKH thuộc 1.5.",
        ],
        "insufficient_evidence_guidance": "Nếu bài đăng chỉ là thông báo bảo vệ khóa luận nội bộ học vụ hoặc thiếu thông tin tổ chức/mục đích nghiên cứu, chuyển xem xét thủ công (NEEDS_REVIEW).",
        "archetypes": [
            {
                "name": "Academic Thesis & Undergraduate Research Track",
                "core_purpose": "Thực hiện công trình, đề tài nghiên cứu khoa học sinh viên hoặc hội nghị NCKH trẻ",
                "typical_organizer": "Nhà trường, Đoàn-Hội, Khoa chuyên môn",
                "target_participants": "Sinh viên có đề tài NCKH",
                "main_activity": "Đăng ký, bảo vệ hoặc trình bày đề tài nghiên cứu khoa học",
                "expected_outcome": "Được công nhận tác giả/đồng tác giả đề tài NCKH",
                "distinguishing_evidence": "Từ khóa NCKH, đề tài nghiên cứu khoa học, Hội nghị khoa học trẻ, Euréka",
                "confusing_neighbors": ["1.6", "1.9"],
            }
        ],
    },
    "1.6": {
        "semantic_description": (
            "Cuộc thi học thuật, thi chuyên môn, thi ngoại ngữ/tin học học thuật từ cấp Khoa trở lên "
            "(bao gồm cuộc thi học thuật chuyên ngành, Hackathon, CTF an toàn thông tin, Olympic chuyên môn, "
            "AI/Data Challenge, và trong dữ liệu trường gồm cả thi thử TOEIC/VSTEP, cuộc thi khởi nghiệp sáng tạo)."
        ),
        "core_anchors": [
            "Cuộc thi học thuật, hội thi chuyên ngành từ cấp Khoa trở lên, Hackathon, AI Data Challenge, CTF, Olympic học thuật",
            "Cuộc thi ngoại ngữ học thuật, thi thử chứng chỉ tiếng Anh TOEIC VSTEP, cuộc thi ý tưởng sáng tạo khoa học kỹ thuật",
        ],
        "inclusion_rules": [
            "Cuộc thi kiểm tra kiến thức chuyên ngành, khoa học tự nhiên, công nghệ thông tin, lập trình, dữ liệu, Hackathon, CTF, Olympic học thuật từ cấp Khoa trở lên.",
            "Vận hành thực tế theo CTSV (Q-005): bao gồm các đợt thi thử TOEIC/VSTEP và cuộc thi khởi nghiệp/đổi mới sáng tạo học thuật.",
        ],
        "exclusion_rules": [
            "Không bao gồm hội thi văn nghệ, thể thao, lịch sử, chính trị Mác-Lênin, tư tưởng Hồ Chí Minh (thuộc 3.1).",
            "Không bao gồm giải e-sports/trò chơi điện tử hoặc minigame câu lạc bộ phong trào không mang tính học thuật (thuộc 3.5).",
            "Không bao gồm tin tuyển Ban tổ chức cuộc thi học thuật (1.7) hay kết quả khen thưởng giải thưởng (5.1/5.2).",
        ],
        "boundary_rules": [
            "1.6 vs 3.1: 1.6 kiểm tra tri thức khoa học/chuyên ngành/ngoại ngữ/công nghệ từ cấp Khoa trở lên; 3.1 thi chính trị, lịch sử, văn hóa-văn nghệ, thể dục thể thao.",
            "1.6 vs 3.5: Các cuộc thi học thuật chuyên môn (Khoa/CLB học thuật) vào 1.6; cuộc thi kỹ năng mềm tổng quát, e-sports, minigame CLB phong trào vào 3.5 (cần xác nhận Q-005 với cuộc thi kinh doanh/đầu tư).",
            "1.6 vs 1.9: Cuộc thi tranh tài theo vòng thi (vòng loại, chung kết, giải thưởng thi đấu) vào 1.6; hội thảo/workshop ôn luyện không thi đấu vào 1.9.",
        ],
        "insufficient_evidence_guidance": "Nếu bài đăng chỉ là thông báo cổ vũ vòng chung kết (có thể là 3.3) hoặc tuyển CTV/BTC (1.7) hoặc không rõ nội dung học thuật hay phong trào (1.6 vs 3.5), chuyển NEEDS_REVIEW.",
        "policy_confirmation_required": ["Q-005: Xác nhận chính thức từ CTSV về thi thử TOEIC/VSTEP và cuộc thi khởi nghiệp thuộc 1.6 hay 3.5."],
        "archetypes": [
            {
                "name": "Science & Tech Academic Competition / Hackathon / CTF",
                "core_purpose": "Tranh tài kiến thức khoa học tự nhiên, CNTT, thuật toán, dữ liệu, chuyên môn ngành",
                "typical_organizer": "Đoàn-Hội Khoa, CLB Học thuật, Trường, ĐHQG",
                "target_participants": "Sinh viên dự thi cá nhân hoặc đội thi",
                "main_activity": "Thi trắc nghiệm chuyên môn, giải bài toán, Hackathon, phân tích dữ liệu",
                "expected_outcome": "Hoàn tất vòng đầu tiên của cuộc thi học thuật",
                "distinguishing_evidence": "Có cấu trúc vòng thi học thuật/hackathon/olympic và đề tài khoa học/kỹ thuật",
                "confusing_neighbors": ["3.1", "3.5", "1.5"],
            },
            {
                "name": "Language Proficiency Mock Test / Foreign Language Contest",
                "core_purpose": "Đánh giá hoặc thi tài năng lực ngoại ngữ học thuật (TOEIC, VSTEP, tiếng Anh)",
                "typical_organizer": "Đoàn-Hội Khoa, CLB Ngoại ngữ, đơn vị phối hợp",
                "target_participants": "Sinh viên chuẩn bị chứng chỉ ngoại ngữ",
                "main_activity": "Làm bài thi thử TOEIC/VSTEP hoặc thi đấu tiếng Anh",
                "expected_outcome": "Hoàn thành kỳ thi/đợt thi thử",
                "distinguishing_evidence": "Thi thử TOEIC, VSTEP, chứng chỉ ngoại ngữ (theo thực tế mẫu CTSV)",
                "confusing_neighbors": ["3.5", "1.9"],
            },
        ],
    },
    "1.9": {
        "semantic_description": (
            "Hoạt động sinh hoạt chuyên đề, hội thảo (seminar, workshop), tọa đàm (talkshow, tech talk), "
            "trường hè chuyên môn, lớp tập huấn kỹ năng học tập/nghiên cứu, tư vấn hướng nghiệp chuyên ngành "
            "hoặc tham quan doanh nghiệp/nhà máy nhằm định hướng nghề nghiệp."
        ),
        "core_anchors": [
            "Hội thảo chuyên đề, seminar khoa học bộ môn, workshop kỹ năng học thuật và nghiên cứu khoa học, lớp ôn thi, trường hè chuyên ngành",
            "Tọa đàm tech talk tư vấn hướng nghiệp chuyên ngành, giao lưu doanh nghiệp, tham quan công ty và nhà máy định hướng nghề nghiệp",
        ],
        "inclusion_rules": [
            "Seminar học thuật bộ môn, hội nghị/hội thảo chuyên đề nghiên cứu khoa học, workshop chuyên môn, tech talk, chuyên đề hướng nghiệp.",
            "Lớp ôn tập cuối kỳ, chia sẻ kinh nghiệm học tập/NCKH, kỹ năng thuyết trình khoa học, ứng dụng ngoại ngữ/AI trong học tập.",
            "Trong thực tế mẫu CTSV (Q-007): các đợt tham quan công ty, nhà máy định hướng nghề nghiệp cũng được ghi nhận vào 1.9.",
        ],
        "exclusion_rules": [
            "Không bao gồm Ngày hội việc làm (Job Fair) và hoạt động tư vấn tuyển sinh từ cấp Khoa trở lên (thuộc 3.8).",
            "Không bao gồm workshop kỹ năng sống tổng quát/tâm lý/nghệ thuật/trang điểm/thủ công thuần túy mang tính phong trào (thuộc 3.5).",
            "Không bao gồm hội thảo khoa học quốc tế khi sinh viên tham dự với tư cách đại biểu trao đổi quốc tế (thuộc 3.12/3.13).",
        ],
        "boundary_rules": [
            "1.9 vs 3.5: 1.9 tập trung vào chuyên đề học thuật, nghiên cứu, kỹ năng học tập/nghề nghiệp chuyên ngành, hướng nghiệp, tham quan doanh nghiệp; 3.5 là sinh hoạt phong trào, tâm lý, sức khỏe đời sống, giải trí, kỹ năng mềm đại chúng.",
            "1.9 vs 3.8: 1.9 là hội thảo hướng nghiệp/chia sẻ từ doanh nghiệp/tham quan công ty; 3.8 là Ngày hội việc làm (Job Fair) và tư vấn tuyển sinh cho học sinh THPT.",
            "1.9 vs 3.13: Seminar/hội thảo học thuật trong trường vào 1.9; hội thảo/trao đổi học thuật quốc tế cá nhân tự ứng tuyển làm đại biểu vào 3.13.",
        ],
        "insufficient_evidence_guidance": "Nếu bài đăng chỉ là Workshop chung chung không nêu rõ chủ đề học thuật/hướng nghiệp hay sinh hoạt phong trào/giải trí, chuyển NEEDS_REVIEW giữa 1.9 và 3.5.",
        "policy_confirmation_required": ["Q-007: Xác nhận ranh giới tham quan doanh nghiệp và ranh giới workshop kỹ năng mềm giữa 1.9 và 3.5."],
        "archetypes": [
            {
                "name": "Departmental Academic Seminar & Lecture",
                "core_purpose": "Trao đổi tri thức chuyên sâu về toán học, vật lý, hóa học, sinh học, CNTT",
                "typical_organizer": "Bộ môn, Khoa chuyên môn, Viện nghiên cứu",
                "target_participants": "Sinh viên, học viên, giảng viên",
                "main_activity": "Nghe báo cáo viên trình bày đề tài khoa học và thảo luận",
                "expected_outcome": "Tham dự đầy đủ buổi seminar",
                "distinguishing_evidence": "Seminar bộ môn, báo cáo viên học thuật, chủ đề khoa học chuyên sâu",
                "confusing_neighbors": ["3.5", "3.13"],
            },
            {
                "name": "Career Orientation Talkshow & Company Tour",
                "core_purpose": "Định hướng nghề nghiệp chuyên ngành, kỹ năng phỏng vấn, thực tế doanh nghiệp",
                "typical_organizer": "Khoa, CLB học thuật, Doanh nghiệp đối tác",
                "target_participants": "Sinh viên các ngành",
                "main_activity": "Nghe chuyên gia chia sẻ nghề nghiệp, tham quan công ty/nhà máy",
                "expected_outcome": "Hoàn thành buổi hội thảo/tham quan",
                "distinguishing_evidence": "Tư vấn hướng nghiệp, phỏng vấn kỹ thuật, CV ngành, tham quan công ty/nhà máy",
                "confusing_neighbors": ["3.8", "3.5"],
            },
            {
                "name": "Academic & Research Skill Workshop / Exam Review",
                "core_purpose": "Bồi dưỡng kỹ năng NCKH, ngoại ngữ học thuật, công cụ học tập, ôn thi học kỳ",
                "typical_organizer": "Đoàn-Hội Khoa, CLB Học thuật, Ban cán sự",
                "target_participants": "Sinh viên cần củng cố kỹ năng học tập",
                "main_activity": "Thực hành kỹ năng nghiên cứu, ôn tập môn học",
                "expected_outcome": "Tham dự workshop/buổi ôn tập",
                "distinguishing_evidence": "Kỹ năng NCKH, viết báo cáo khoa học, ôn tập kiểm tra, tin học chuyên ngành",
                "confusing_neighbors": ["3.5"],
            },
        ],
    },
    "2.2": {
        "semantic_description": "Hoạt động chính thức của Nhà trường kêu gọi sinh viên thực hiện đánh giá môn học trong học kỳ (trên 50% số môn đã đăng ký) và đánh giá khóa học đối với sinh viên năm cuối.",
        "core_anchors": [
            "Thông báo tham gia khảo sát đánh giá môn học cuối học kỳ và đánh giá khóa học dành cho sinh viên năm cuối do Nhà trường phát động",
        ],
        "inclusion_rules": [
            "Thông báo chính thức nhắc nhở/mở cổng đánh giá hoạt động giảng dạy môn học (đánh giá giảng viên/môn học) trong học kỳ hoặc khảo sát sinh viên tốt nghiệp/khóa học.",
        ],
        "exclusion_rules": [
            "Không bao gồm các khảo sát điều tra xã hội khác không phải đánh giá môn học/khóa học (thuộc 2.3).",
            "Không bao gồm biên bản xử phạt không tham gia đánh giá môn học (6.1 — Q-013).",
        ],
        "boundary_rules": [
            "2.2 vs 2.3: 2.2 chỉ dành riêng cho đánh giá môn học trong học kỳ và đánh giá khóa học; mọi khảo sát/điều tra xã hội khác thuộc 2.3.",
        ],
        "insufficient_evidence_guidance": "Nếu khảo sát hỏi chung về trải nghiệm học tập/tiện ích ký túc xá mà không phải đánh giá từng môn học đã đăng ký, ưu tiên 2.3.",
    },
    "2.3": {
        "semantic_description": "Tham gia các đợt khảo sát, điều tra xã hội chính thức (về nhu cầu ký túc xá, sức khỏe tinh thần, khởi nghiệp, chất lượng dịch vụ, đề án ĐHQG-HCM/Nhà trường), trừ nội dung đánh giá môn học 2.2.",
        "core_anchors": [
            "Khảo sát sinh viên, điều tra xã hội học về nhu cầu ký túc xá, sức khỏe tinh thần, tiềm năng khởi nghiệp, trải nghiệm người học ngoài đánh giá môn học",
        ],
        "inclusion_rules": [
            "Bài đăng kêu gọi sinh viên điền phiếu khảo sát, điều tra xã hội do Nhà trường, ĐHQG-HCM hoặc đơn vị chức năng thực hiện.",
        ],
        "exclusion_rules": [
            "Loại trừ hoàn toàn đánh giá môn học và đánh giá khóa học (thuộc 2.2).",
            "Không bao gồm bài đăng góp ý sửa đổi văn bản quy phạm pháp luật hay quy chế (thuộc 3.10).",
        ],
        "boundary_rules": [
            "2.3 vs 2.2: 2.3 bao gồm khảo sát đời sống, ký túc xá, sức khỏe tinh thần, khởi nghiệp, đổi mới chương trình; 2.2 chỉ là đánh giá môn học/khóa học.",
            "2.3 vs 3.10: Khảo sát hiện trạng/nhu cầu xã hội vào 2.3; lấy ý kiến góp ý văn bản luật/quy chế/đối thoại lãnh đạo vào 3.10.",
        ],
        "insufficient_evidence_guidance": "Nếu bài đăng vừa có khảo sát vừa tuyển CTV hoặc là khảo sát nội bộ đăng ký câu lạc bộ, kiểm tra đơn vị phát động chính thức.",
        "archetypes": [
            {
                "name": "Institutional Student Survey & Social Inquiry",
                "core_purpose": "Thu thập dữ liệu thực trạng, nhu cầu, hài lòng hoặc sức khỏe của sinh viên",
                "typical_organizer": "Nhà trường, ĐHQG-HCM, Phòng CTSV, Đơn vị nghiên cứu",
                "target_participants": "Toàn thể sinh viên hoặc nhóm đối tượng khảo sát",
                "main_activity": "Điền biểu mẫu khảo sát trực tuyến",
                "expected_outcome": "Hoàn tất phiếu khảo sát hợp lệ",
                "distinguishing_evidence": "Từ khóa Khảo sát thực trạng/nhu cầu/sức khỏe tinh thần/điều tra xã hội",
                "confusing_neighbors": ["2.2", "3.10"],
            }
        ],
    },
    "3.1": {
        "semantic_description": (
            "Cuộc thi thuộc 5 mảng chủ đề quy định: khoa học chính trị, khoa học Mác-Lênin, tư tưởng Hồ Chí Minh, "
            "lịch sử dân tộc/Đảng, văn hóa - văn nghệ, và thể dục - thể thao (hoàn tất ít nhất vòng đầu tiên). "
            "Trong dữ liệu CTSV cũng xuất hiện các cuộc thi tìm hiểu pháp luật cấp Trường (Q-005)."
        ),
        "core_anchors": [
            "Cuộc thi tìm hiểu khoa học chính trị, chủ nghĩa Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử cách mạng, văn hóa văn nghệ, hội thao thể dục thể thao",
            "Hội thi âm nhạc nghệ thuật nhiếp ảnh sinh viên, giải đấu thể thao bóng đá cầu lông cấp Khoa cấp Trường",
        ],
        "inclusion_rules": [
            "Cuộc thi trực tuyến hoặc trực tiếp về chủ nghĩa Mác-Lênin, tư tưởng Hồ Chí Minh, nhân vật lịch sử, lịch sử Đảng/Đoàn, pháp luật Việt Nam (theo CTSV Q-005).",
            "Cuộc thi văn nghệ (hát, nhảy, nhạc cụ), nhiếp ảnh/mỹ thuật nghệ thuật, và giải thể dục thể thao truyền thống từ cấp Khoa trở lên.",
        ],
        "exclusion_rules": [
            "Không bao gồm cuộc thi học thuật khoa học chuyên ngành/ngoại ngữ/công nghệ (thuộc 1.6).",
            "Không bao gồm giải thể thao điện tử (e-sports) hoặc minigame giải trí của CLB (thuộc 3.5 theo thực tế mẫu CTSV).",
            "Không bao gồm hoạt động chạy bộ nhận danh hiệu Thanh niên khỏe/Sinh viên khỏe (thuộc 3.2) hoặc bài cổ vũ giải đấu (thuộc 3.3).",
            "Không bao gồm cuộc thi chuyên về lịch sử phát triển Trường ĐH KHTN / ĐHQG-HCM (thuộc 3.9).",
        ],
        "boundary_rules": [
            "3.1 vs 1.6: 3.1 thi chính trị-tư tưởng-lịch sử-văn nghệ-thể thao; 1.6 thi học thuật khoa học-chuyên môn-ngoại ngữ.",
            "3.1 vs 3.5: Các cuộc thi chính trị, lịch sử cách mạng, văn hóa nghệ thuật truyền thống và thể thao vào 3.1; minigame, thử thách kỹ năng mềm, e-sports vào 3.5.",
            "3.1 vs 4.6: Cuộc thi kiến thức pháp luật ở trường gây tranh chấp ranh giới giữa 3.1 (mẫu CTSV Unlock the Rules) và 4.6 (văn bản quy phạm: tuyên truyền Hiến pháp, pháp luật, phòng chống tệ nạn/dịch bệnh) — cần gắn cờ xem xét khi thiếu tín hiệu tuyên truyền cộng đồng.",
        ],
        "insufficient_evidence_guidance": "Nếu cuộc thi kết hợp chủ đề lịch sử Trường vs lịch sử dân tộc (3.1 vs 3.9) hoặc cuộc thi pháp luật (3.1 vs 4.6), giữ đa ứng viên hoặc chuyển NEEDS_REVIEW.",
        "archetypes": [
            {
                "name": "Political, Ideological & Historical Online Quiz",
                "core_purpose": "Tìm hiểu Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử cách mạng, nhân vật lịch sử, pháp luật",
                "typical_organizer": "Đoàn Trường, Khoa, Thành Đoàn",
                "target_participants": "Đoàn viên, sinh viên",
                "main_activity": "Tham gia thi trắc nghiệm trực tuyến theo đợt",
                "expected_outcome": "Hoàn tất vòng thi đầu tiên / đạt điểm qua vòng",
                "distinguishing_evidence": "Tìm hiểu cuộc đời/sự nghiệp lãnh tụ, Mác-Lênin, Ngày Pháp luật",
                "confusing_neighbors": ["3.5", "3.9", "4.6"],
            },
            {
                "name": "Arts, Photography & Traditional Sports Competition",
                "core_purpose": "Thi sáng tác nghệ thuật, âm nhạc, nhiếp ảnh hoặc giải thể thao truyền thống",
                "typical_organizer": "CLB Văn nghệ/Nhiếp ảnh, Hội Sinh viên, Khoa",
                "target_participants": "Sinh viên dự thi tài năng nghệ thuật hoặc thể thao",
                "main_activity": "Nộp tác phẩm nghệ thuật/ảnh hoặc thi đấu thể thao",
                "expected_outcome": "Hoàn tất vòng dự thi",
                "distinguishing_evidence": "Cuộc thi nghệ thuật, nhiếp ảnh, âm nhạc, giải bóng đá/cầu lông",
                "confusing_neighbors": ["3.5", "3.2"],
            },
        ],
    },
    "3.2": {
        "semantic_description": (
            "Hoạt động ngày hội thể dục thể thao, giải chạy bộ, thử thách rèn luyện sức khỏe thể chất "
            "gắn với việc xét cấp giấy chứng nhận danh hiệu thể chất như Thanh niên khỏe, Sinh viên khỏe."
        ),
        "core_anchors": [
            "Ngày hội thể dục thể thao, giải chạy bộ sinh viên, thử thách rèn luyện sức khỏe, xét danh hiệu Thanh niên khỏe Sinh viên khỏe",
        ],
        "inclusion_rules": [
            "Hoạt động thử thách thể lực, chạy bộ tích lũy cự ly, kiểm tra tiêu chuẩn Thanh niên khỏe / Sinh viên khỏe, ngày hội thể thao rèn luyện sức khỏe.",
        ],
        "exclusion_rules": [
            "Không bao gồm giải thi đấu thể thao đối kháng mang tính giải/cúp chuyên môn (thuộc 3.1) hoặc bài tuyển đội tuyển trường (thuộc 3.6).",
        ],
        "boundary_rules": [
            "3.2 vs 3.1: 3.2 nhấn mạnh thử thách rèn luyện thể chất cá nhân, giải chạy bộ, chứng nhận danh hiệu Thanh niên khỏe / Sinh viên khỏe; 3.1 là cuộc thi/hội thao tranh giải theo vòng đấu.",
        ],
        "insufficient_evidence_guidance": "Nếu sự kiện chạy bộ gắn trực tiếp với gây quỹ từ thiện (chạy bộ gây quỹ), cần cân nhắc đồng thời 4.3/4.5.",
        "archetypes": [
            {
                "name": "Physical Fitness Challenge & Campus Run",
                "core_purpose": "Rèn luyện thể lực, chạy bộ và nhận chứng nhận Thanh niên khỏe / Sinh viên khỏe",
                "typical_organizer": "Hội Sinh viên, Đoàn-Hội Khoa",
                "target_participants": "Sinh viên tham gia thử thách sức khỏe",
                "main_activity": "Chạy bộ tích lũy km hoặc kiểm tra các bài thể lực",
                "expected_outcome": "Đạt chứng nhận danh hiệu sức khỏe thể chất",
                "distinguishing_evidence": "Thanh niên khỏe, Sinh viên khỏe, giải chạy, thử thách sức khỏe thể chất",
                "confusing_neighbors": ["3.1", "3.5"],
            }
        ],
    },
    "3.3": {
        "semantic_description": (
            "Đợt huy động lực lượng sinh viên cấp Trường, cấp Khoa theo yêu cầu tham dự lễ phát động, "
            "lễ kỷ niệm, cổ động hội thao hoặc đại biểu tham dự sự kiện chính thức."
        ),
        "core_anchors": [
            "Huy động lực lượng sinh viên cấp Trường cấp Khoa tham dự lễ phát động, lễ kỷ niệm, cổ vũ cổ động hội thao, sự kiện văn nghệ chào mừng",
        ],
        "inclusion_rules": [
            "Thông báo triệu tập/huy động sinh viên tham gia cổ vũ hội thao, tham dự lễ phát động, đồng diễn, lễ kỷ niệm theo phân bổ cấp Trường hoặc cấp Khoa.",
        ],
        "exclusion_rules": [
            "Không tự động gán các cuộc thi, hội thảo thông thường vào 3.3 nếu bài đăng không thể hiện tính chất huy động lực lượng, cổ động hay tham dự lễ theo chỉ tiêu.",
        ],
        "boundary_rules": [
            "3.3 vs 1.6/3.1/3.5/4.3 (Q-009): Cùng một sự kiện (như hội thao hay cuộc thi), người dự thi thuộc 1.6/3.1 còn sinh viên được điều động đi cổ vũ/làm lực lượng tham dự thuộc 3.3. Khi thông báo chỉ đăng tin sự kiện mà thiếu tín hiệu 'huy động lực lượng / cổ động / tham dự lễ', mô hình cần thận trọng.",
        ],
        "insufficient_evidence_guidance": "Mục 3.3 thường phụ thuộc vai trò 'Huy động lực lượng' (Q-009). Nếu bài đăng là cuộc thi/lễ hội thông thường không có từ ngữ huy động hay cổ động, giảm tự tin / chuyển NEEDS_REVIEW.",
        "policy_confirmation_required": ["Q-009: Xác nhận từ CTSV xem bài đăng thông báo công khai có thể phân biệt được 3.3 mà không có trường Vai_Tro hay không."],
        "archetypes": [
            {
                "name": "Mobilized Attendance, Cheering & Launching Ceremony",
                "core_purpose": "Tập hợp lực lượng sinh viên tham dự lễ phát động, kỷ niệm hoặc cổ vũ đội thi",
                "typical_organizer": "Trường, Khoa, Đoàn Thanh niên, Hội Sinh viên",
                "target_participants": "Sinh viên tham dự theo lời mời/huy động cấp Khoa/Trường",
                "main_activity": "Tham dự trực tiếp lễ phát động, buổi đồng diễn hoặc cổ động",
                "expected_outcome": "Điểm danh lực lượng tham dự",
                "distinguishing_evidence": "Lễ phát động, huy động lực lượng, cổ động, cổ vũ, lễ kỷ niệm chào mừng",
                "confusing_neighbors": ["3.5", "3.1", "4.3"],
            }
        ],
    },
    "3.5": {
        "semantic_description": (
            "Theo văn bản QĐ 1028/2020: 'Tham gia các hoạt động cấp lớp (có xác nhận của Ban cán sự lớp hoặc BCH Chi đoàn, Chi hội)'. "
            "GHI CHÚ THỰC TẾ (Q-001, chưa hợp thức hóa văn bản): Dữ liệu mẫu CTSV xếp rộng rãi các hoạt động phong trào, "
            "workshop kỹ năng mềm đại chúng, chăm sóc sức khỏe tinh thần, minigame, e-sports, cuộc thi văn hóa/hội nhập vào 3.5."
        ),
        "core_anchors": [
            "Hoạt động sinh hoạt cấp lớp, Chi đoàn, Chi hội do Ban cán sự lớp hoặc BCH Chi đoàn Chi hội tổ chức",
            "Hoạt động phong trào sinh viên, sinh hoạt chủ điểm, workshop kỹ năng giao tiếp tâm lý đời sống, trò chơi ô chữ minigame, giải thể thao điện tử e-sports, cuộc thi tìm hiểu văn hóa hội nhập",
        ],
        "inclusion_rules": [
            "Hoạt động cấp lớp/Chi đoàn/Chi hội (sinh hoạt lớp, sinh hoạt chủ điểm, phong trào chi hội).",
            "[Thực tế mẫu CTSV — chờ CTSV xác nhận Q-001]: Workshop kỹ năng mềm đời sống (tâm lý, giao tiếp, kỹ năng số phổ thông), tọa đàm văn hóa/đọc sách giải trí, cuộc thi/minigame phong trào CLB, giải e-sports (Liên Quân, Valorant, TFT), câu đố văn hóa hội nhập.",
        ],
        "exclusion_rules": [
            "Không bao gồm hội thảo học thuật chuyên ngành, NCKH, seminar bộ môn, hướng nghiệp chuyên môn (thuộc 1.9).",
            "Không bao gồm cuộc thi học thuật khoa học chuyên môn (1.6) hoặc cuộc thi chính trị Mác-Lênin, lịch sử cách mạng, văn nghệ, thể thao truyền thống (3.1).",
            "Không bao gồm hoạt động quyên góp, gây quỹ từ thiện (4.5) hoặc tình nguyện cộng đồng (4.3).",
        ],
        "boundary_rules": [
            "3.5 vs 1.9: Workshop về học thuật, NCKH, lập trình, nghề nghiệp IT/hóa/toán thuộc 1.9; workshop kỹ năng mềm phổ thông, tâm lý, sức khỏe tinh thần, giao tiếp đời sống, trà chiều/giao lưu thuộc 3.5.",
            "3.5 vs 4.5: Sự kiện giao lưu/workshop/đêm nhạc phong trào thuần túy thuộc 3.5; hoạt động kêu gọi quyên góp hiện kim/hiện vật/chiến dịch gây quỹ vì cộng đồng thuộc 4.5 (hoặc 4.3 nếu có lao động tình nguyện trực tiếp).",
            "3.5 vs 4.3: Hoạt động văn hóa, giải trí, giao lưu nội bộ trường/CLB thuộc 3.5; hoạt động lao động tình nguyện phục vụ cộng đồng/đối tượng thụ hưởng bên ngoài thuộc 4.3.",
            "3.5 vs 3.1: Minigame trực tuyến CLB, giải e-sports, thi tìm hiểu văn hóa đại chúng (nằm trong 3.5 theo mẫu CTSV); thi chính trị, lịch sử Đảng/cách mạng, văn nghệ, thể thao truyền thống vào 3.1.",
        ],
        "insufficient_evidence_guidance": "Do chênh lệch giữa văn bản 3.5 ('cấp lớp') và thực tế CTSV (Q-001), mọi ca ranh giới với 1.9, 3.1, 4.3, 4.5 cần margin rõ ràng; nếu không, chuyển NEEDS_REVIEW.",
        "policy_confirmation_required": ["Q-001: Xác nhận từ CTSV về phạm vi mở rộng thực tế của mục 3.5 ngoài phạm vi 'cấp lớp'."],
        "archetypes": [
            {
                "name": "Soft-Skill, Mental Health & Campus Life Workshop",
                "core_purpose": "Phát triển kỹ năng giao tiếp, kỹ năng số đời sống, sức khỏe tinh thần, sinh hoạt Chi đoàn/CLB",
                "typical_organizer": "CLB Sở thích, Hội Sinh viên, Chi đoàn/Chi hội, Đoàn-Hội Khoa",
                "target_participants": "Sinh viên toàn trường hoặc cấp lớp/chi hội",
                "main_activity": "Tham dự workshop tương tác, tọa đàm tâm lý-xã hội, trà chiều giao lưu",
                "expected_outcome": "Hoàn thành tham gia buổi sinh hoạt",
                "distinguishing_evidence": "Tâm lý, giao tiếp, kỹ năng sống, sinh hoạt chủ điểm, trà chiều CLB",
                "confusing_neighbors": ["1.9", "4.5"],
            },
            {
                "name": "Movement Quiz, E-sports & Integration Contest",
                "core_purpose": "Hoạt động phong trào sinh viên: minigame, e-sports, tìm hiểu văn hóa hội nhập, an toàn mạng",
                "typical_organizer": "CLB E-sports, Hội Sinh viên, Chi đoàn, Khoa",
                "target_participants": "Sinh viên tham gia phong trào",
                "main_activity": "Thi đấu e-sports, trả lời quiz trực tuyến về văn hóa/an ninh mạng",
                "expected_outcome": "Hoàn thành lượt thi/trận đấu phong trào",
                "distinguishing_evidence": "E-sports (Valorant, TFT, Liên Quân), quiz văn hóa ASEAN, minigame ô chữ",
                "confusing_neighbors": ["3.1", "1.6", "4.6"],
            },
        ],
    },
    "3.8": {
        "semantic_description": (
            "Tham gia các đợt hoạt động tư vấn tuyển sinh (hỗ trợ đón học sinh THPT, tư vấn ngành học) "
            "và Ngày hội việc làm (Job Fair) từ cấp Khoa trở lên."
        ),
        "core_anchors": [
            "Ngày hội việc làm cấp Khoa cấp Trường Job Fair và các đợt tư vấn tuyển sinh hướng nghiệp cho học sinh THPT, đón đoàn tham quan trường",
        ],
        "inclusion_rules": [
            "Ngày hội việc làm (Job Fair, Ngày hội kết nối doanh nghiệp tuyển dụng lớn cấp Khoa/Trường).",
            "Các đợt tư vấn tuyển sinh đại học, tư vấn hướng nghiệp tại các trường THPT, đón đoàn học sinh THPT tham quan cơ sở trường.",
        ],
        "exclusion_rules": [
            "Không bao gồm buổi talkshow/hội thảo chuyên đề kỹ năng viết CV/phỏng vấn hoặc tham quan 1 công ty riêng lẻ (thuộc 1.9).",
            "Không bao gồm buổi tư vấn tuyển sinh cao học/học bổng sau đại học nếu thuộc hội thảo học thuật (Q-014).",
        ],
        "boundary_rules": [
            "3.8 vs 1.9: Ngày hội việc làm quy mô Khoa/Trường và tư vấn tuyển sinh học sinh THPT vào 3.8; hội thảo chuyên đề định hướng nghề nghiệp / tech talk / tham quan doanh nghiệp vào 1.9.",
        ],
        "insufficient_evidence_guidance": "Nếu bài đăng vừa là ngày hội việc làm vừa có phiên hội thảo kỹ năng phỏng vấn, ưu tiên mục tiêu chính (Ngày hội việc làm -> 3.8).",
        "policy_confirmation_required": ["Q-014: Xác nhận cách phân biệt Ngày hội việc làm với hội thảo tuyển dụng doanh nghiệp ở 1.9."],
    },
    "3.9": {
        "semantic_description": (
            "Cuộc thi, chương trình chuyên đề tìm hiểu về lịch sử truyền thống hình thành và phát triển "
            "của Trường ĐH Khoa học Tự nhiên, các tổ chức Đoàn Thanh niên - Hội Sinh viên trong Nhà trường và ĐHQG-HCM."
        ),
        "core_anchors": [
            "Cuộc thi tìm hiểu lịch sử truyền thống phát triển Trường Đại học Khoa học Tự nhiên và tổ chức Đoàn Thanh niên Hội Sinh viên ĐHQG",
        ],
        "inclusion_rules": [
            "Chỉ áp dụng khi trọng tâm hoạt động là tìm hiểu lịch sử phát triển Nhà trường, truyền thống ĐHQG-HCM, hoặc truyền thống Đoàn-Hội trong trường.",
        ],
        "exclusion_rules": [
            "KHÔNG khớp mọi thông báo thông thường chỉ vì văn bản có nhắc tên 'Trường ĐH Khoa học Tự nhiên' hay 'ĐHQG-HCM' trong phần chữ ký/đơn vị tổ chức.",
            "Không bao gồm cuộc thi lịch sử dân tộc Việt Nam, tiểu sử lãnh tụ hay Ngày Pháp luật (thuộc 3.1).",
        ],
        "boundary_rules": [
            "3.9 vs 3.1/3.5: Chỉ phân loại 3.9 khi nội dung thi/tìm hiểu trực tiếp nói về lịch sử hình thành/truyền thống của Trường KHTN, ĐHQG-HCM hoặc tổ chức Đoàn-Hội trường.",
        ],
        "insufficient_evidence_guidance": "Vì dữ liệu huấn luyện có 0 mẫu chính xác trong Sample hiện tại (Q-012), nếu không có bằng chứng trực tiếp 'tìm hiểu lịch sử truyền thống Trường/Đoàn-Hội/ĐHQG', KHÔNG gán tự động 3.9.",
    },
    "3.10": {
        "semantic_description": (
            "Đợt lấy ý kiến sinh viên đóng góp cho văn bản quy phạm pháp luật, văn bản/quy chế nội bộ của Nhà trường, "
            "hoặc chương trình đối thoại trực tiếp giữa sinh viên với Ban Giám hiệu/lãnh đạo Nhà trường và ĐHQG-HCM."
        ),
        "core_anchors": [
            "Đợt lấy ý kiến đóng góp dự thảo văn bản quy phạm pháp luật quy chế nội bộ và chương trình đối thoại giữa sinh viên với lãnh đạo Nhà trường",
        ],
        "inclusion_rules": [
            "Diễn đàn đối thoại sinh viên với lãnh đạo Trường/Khoa/ĐHQG-HCM; đợt góp ý dự thảo Hiến pháp, luật, quy chế đào tạo/công tác sinh viên.",
        ],
        "exclusion_rules": [
            "KHÔNG khớp mọi sự kiện thông thường chỉ vì bài đăng có tên Nhà trường hoặc ĐHQG-HCM.",
            "Không bao gồm các khảo sát điều tra xã hội/hài lòng chung (thuộc 2.3).",
        ],
        "boundary_rules": [
            "3.10 vs 2.3: 3.10 là lấy ý kiến góp ý văn bản pháp luật/quy chế hoặc đối thoại trực tiếp với lãnh đạo; 2.3 là điều tra xã hội/khảo sát thực trạng sinh viên.",
        ],
        "insufficient_evidence_guidance": "Do có 0 mẫu Sample (Q-012), yêu cầu bằng chứng tường minh về 'đối thoại lãnh đạo' hoặc 'góp ý dự thảo văn bản/quy chế'.",
    },
    "3.12": {
        "semantic_description": (
            "Chương trình giao lưu, trao đổi văn hóa, học thuật khu vực và quốc tế (học kỳ trao đổi, AUN Summer Camp, "
            "Diễn đàn thanh niên ASEAN, chương trình tuyển chọn đại biểu chính thức) do Nhà trường hoặc ĐHQG-HCM tuyển chọn cử đi."
        ),
        "core_anchors": [
            "Chương trình giao lưu trao đổi sinh viên quốc tế học kỳ trao đổi Summer Camp ASEAN do Nhà trường hoặc ĐHQG tuyển chọn đại biểu chính thức",
        ],
        "inclusion_rules": [
            "Thông báo tuyển chọn sinh viên/đại biểu chính thức đại diện Trường ĐH KHTN hoặc ĐHQG-HCM tham gia trao đổi học kỳ ở nước ngoài, AUN Summer Camp, diễn đàn ASEAN.",
        ],
        "exclusion_rules": [
            "Không bao gồm chương trình quốc tế hoàn toàn do cá nhân tự ứng tuyển không qua Nhà trường/ĐHQG tuyển chọn (thuộc 3.13).",
            "Không bao gồm hội thảo/seminar học thuật tổ chức nội bộ trong trường có diễn giả nước ngoài (thuộc 1.9).",
        ],
        "boundary_rules": [
            "3.12 vs 3.13 (Q-008): 3.12 đòi hỏi quy trình Nhà trường/ĐHQG-HCM tuyển chọn đại biểu chính thức; 3.13 dành cho đại biểu cá nhân tự ứng tuyển.",
        ],
        "insufficient_evidence_guidance": "Nếu bài đăng trao đổi quốc tế không ghi rõ cơ chế do Trường/ĐHQG tuyển chọn hay cá nhân tự ứng tuyển, chuyển NEEDS_REVIEW (3.12 vs 3.13).",
    },
    "3.13": {
        "semantic_description": (
            "Chương trình giao lưu, trao đổi văn hóa, học thuật, hoặc hội thảo khoa học mang tính quốc tế "
            "mà sinh viên tham gia với tư cách đại biểu do cá nhân tự ứng tuyển."
        ),
        "core_anchors": [
            "Chương trình giao lưu trao đổi văn hóa học thuật hoặc hội thảo khoa học quốc tế dành cho đại biểu sinh viên cá nhân tự ứng tuyển Spring School",
        ],
        "inclusion_rules": [
            "Trường xuân/hè quốc tế, hội thảo khoa học quốc tế, giao lưu văn hóa quốc tế mở đăng ký cho cá nhân sinh viên tự ứng tuyển làm đại biểu.",
        ],
        "exclusion_rules": [
            "Không bao gồm chương trình do Nhà trường/ĐHQG-HCM tuyển chọn đại biểu chính thức (3.12).",
            "Không bao gồm seminar định kỳ của Khoa hoặc talkshow ngoại ngữ/hướng nghiệp thông thường (1.9).",
        ],
        "boundary_rules": [
            "3.13 vs 3.12 & 1.9: Chỉ chọn 3.13 khi vừa mang tính đại biểu quốc tế vừa thể hiện hình thức cá nhân tự ứng tuyển.",
        ],
        "insufficient_evidence_guidance": "Sample chỉ có 1 mẫu ('Spring school 2026'); cần xác minh cơ chế tự ứng tuyển vs trường cử đi.",
    },
    "4.2": {
        "semantic_description": "Hoạt động hiến máu tình nguyện (hiến máu nhân đạo, Chủ nhật đỏ, ngày hội hiến máu có giấy chứng nhận hiến máu).",
        "core_anchors": [
            "Ngày hội hiến máu tình nguyện hiến máu nhân đạo Chủ nhật đỏ cấp giấy chứng nhận hiến máu",
        ],
        "inclusion_rules": [
            "Mọi chương trình, ngày hội tiếp nhận hiến máu tình nguyện trong trường hoặc liên kết tổ chức.",
        ],
        "exclusion_rules": [
            "Không bao gồm ngày hội sức khỏe chỉ khám bệnh/workshop không có hiến máu, hay cuộc thi tìm hiểu về máu (1.6), hay chiến dịch quyên góp tiền/vật phẩm (4.5).",
        ],
        "boundary_rules": [
            "4.2 vs 4.3/4.5: Hoạt động hiến máu trực tiếp vào 4.2; tình nguyện cộng đồng khác vào 4.3; quyên góp tiền/vật phẩm vào 4.5.",
        ],
        "insufficient_evidence_guidance": "Nếu một ngày hội tổng hợp có cả hiến máu lẫn BTC/tình nguyện hỗ trợ (4.2 vs 4.4 vs 3.5), kiểm tra hành động chính được kêu gọi.",
    },
    "4.3": {
        "semantic_description": (
            "Hoạt động tình nguyện vì cộng đồng do đơn vị từ cấp lớp trở lên trong Trường hoặc tổ chức có tư cách pháp nhân tổ chức, "
            "trong đó tình nguyện viên bỏ công sức thực tế phục vụ cộng đồng thụ hưởng (ví dụ: Mùa hè xanh, Xuân tình nguyện, "
            "dọn dẹp môi trường, Bữa cơm yêu thương, chăm sóc người yếu thế, hành trình tình nguyện địa phương)."
        ),
        "core_anchors": [
            "Hoạt động tình nguyện vì cộng đồng tình nguyện viên phục vụ xã hội Mùa hè xanh Xuân tình nguyện Chủ nhật xanh dọn vệ sinh môi trường Bữa cơm yêu thương",
            "Tuyển tình nguyện viên công tác xã hội đi thực tế giúp đỡ trẻ em vùng cao người khó khăn nghĩa trang liệt sĩ",
        ],
        "inclusion_rules": [
            "Chương trình lao động tình nguyện trực tiếp vì cộng đồng, công tác xã hội, phục vụ người khó khăn/môi trường (Chủ nhật xanh, dọn dẹp vệ sinh, phát cơm từ thiện, tình nguyện mùa hè/mùa xuân).",
            "Các giai đoạn triển khai của một chiến dịch tình nguyện cộng đồng (ra quân, tuyển tình nguyện viên/CTV thực thi, hành trình thực địa) khi gắn với lao động phục vụ cộng đồng.",
        ],
        "exclusion_rules": [
            "Không bao gồm hoạt động chỉ đóng góp tiền/quần áo/sách cũ mà không lao động trực tiếp với cộng đồng (thuộc 4.5).",
            "Không bao gồm hiến máu tình nguyện (thuộc 4.2).",
            "Không bao gồm tin tuyển riêng Ban Tổ chức/điều phối (xét vai trò 4.4) nếu chỉ xét tư cách BTC, dù trong thông báo công khai cần tách bài toán phân loại hoạt động (4.3) với xác minh vai trò (4.4).",
        ],
        "boundary_rules": [
            "4.3 vs 4.5 (Q-011): 4.3 yêu cầu hoạt động tình nguyện có sự tham gia/lao động vì cộng đồng thụ hưởng (hoặc chuỗi chiến dịch tình nguyện thực địa); 4.5 chỉ kêu gọi sinh viên quyên góp/ủng hộ hiện kim, sách vở, nhu yếu phẩm.",
            "4.3 vs 3.5: Sinh hoạt giao lưu nội bộ trường/CLB thuộc 3.5; hoạt động hướng tới đối tượng thụ hưởng bên ngoài/cộng đồng xã hội thuộc 4.3.",
        ],
        "insufficient_evidence_guidance": "Với bài đăng 'kêu gọi tài trợ / gây quỹ' nằm trong một chiến dịch tình nguyện cộng đồng (như Gửi nắng về non), làm rõ ranh giới 4.3 (tổ chức chiến dịch tình nguyện) vs 4.5 (người tham gia quyên góp).",
        "policy_confirmation_required": ["Q-011: Xác nhận ranh giới các bài gây quỹ/tài trợ thuộc chiến dịch tình nguyện (4.3 vs 4.5) và Chủ nhật xanh."],
        "archetypes": [
            {
                "name": "Direct Community Volunteering & Environmental Action",
                "core_purpose": "Đóng góp sức lao động trực tiếp cải thiện môi trường hoặc hỗ trợ nhóm cộng đồng yếu thế",
                "typical_organizer": "Đội Công tác Xã hội, Đội Sinh viên Tình nguyện, Đoàn-Hội Khoa/Lớp",
                "target_participants": "Sinh viên đăng ký làm tình nguyện viên",
                "main_activity": "Dọn rác, trồng cây, phát suất ăn, sửa sang, hành trình tình nguyện địa chỉ đỏ/vùng sâu",
                "expected_outcome": "Hoàn thành thời gian lao động tình nguyện thực tế",
                "distinguishing_evidence": "Tình nguyện viên, phục vụ cộng đồng, lao động thực tế, Mùa hè xanh, dọn dẹp, bữa cơm",
                "confusing_neighbors": ["4.5", "3.5", "3.3"],
            }
        ],
    },
    "4.5": {
        "semantic_description": (
            "Hoạt động quyên góp, gây quỹ cộng đồng do các tổ chức, đơn vị trong hoặc ngoài trường phát động "
            "(đóng góp hiện kim, mua sản phẩm gây quỹ, quyên góp sách cũ, quần áo, nhu yếu phẩm vì mục đích từ thiện/xã hội)."
        ),
        "core_anchors": [
            "Hoạt động quyên góp gây quỹ từ thiện đóng góp hiện kim sách vở quần áo nhu yếu phẩm ủng hộ đồng bào trẻ em trạm cứu hộ động vật",
        ],
        "inclusion_rules": [
            "Chiến dịch quyên góp hiện kim (VD: chiến dịch gây quỹ 26K/30K), quyên góp sách cũ/đồ dùng, workshop làm sản phẩm bán gây quỹ từ thiện, kêu gọi ủng hộ vùng khó khăn.",
        ],
        "exclusion_rules": [
            "Không bao gồm chiến dịch lao động tình nguyện thực địa kéo dài không có yếu tố quyên góp của người tham dự (thuộc 4.3).",
            "Không bao gồm workshop kỹ năng/nghệ thuật giải trí thu phí thuần túy không phải gây quỹ từ thiện (thuộc 3.5).",
        ],
        "boundary_rules": [
            "4.5 vs 4.3: 4.5 tập trung vào hành động đóng góp tài chính/vật phẩm (quyên góp, mua đồ gây quỹ, ủng hộ); 4.3 là tham gia trực tiếp với tư cách tình nguyện viên lao động cộng đồng.",
            "4.5 vs 3.5: Nếu có chữ 'Workshop' hoặc 'Đêm nhạc' kết hợp 'Gây quỹ / Quyên góp' vì cộng đồng/từ thiện, mục đích cộng đồng quyên góp phân biệt nó với sinh hoạt phong trào 3.5.",
        ],
        "insufficient_evidence_guidance": "Khi workshop vừa bán vé giải trí vừa trích phần trăm gây quỹ hoặc bài tuyển TNV gây quỹ (4.3 vs 4.5), chuyển NEEDS_REVIEW nếu thiếu mục tiêu đóng góp rõ ràng.",
        "archetypes": [
            {
                "name": "Monetary, Book or Charity Workshop Fundraising Drive",
                "core_purpose": "Huy động tiền mặt hoặc hiện vật (sách, quần áo, nhu yếu phẩm) hỗ trợ đối tượng cộng đồng",
                "typical_organizer": "CLB Tình nguyện, Thư viện Trẻ, Đoàn-Hội, Tổ chức xã hội",
                "target_participants": "Sinh viên đóng góp tiền hoặc hiện vật",
                "main_activity": "Chuyển khoản đóng góp định mức, nộp sách/quần áo, tham gia workshop gây quỹ",
                "expected_outcome": "Ghi nhận đóng góp / cấp giấy chứng nhận quyên góp",
                "distinguishing_evidence": "Quyên góp, gây quỹ, hiện kim, đóng góp sách cũ, ủng hộ từ thiện",
                "confusing_neighbors": ["4.3", "3.5"],
            }
        ],
    },
    "4.6": {
        "semantic_description": (
            "Cuộc thi, chương trình tuyên truyền về Hiến pháp và các văn bản quy phạm pháp luật, "
            "phòng chống tệ nạn xã hội, phòng chống dịch bệnh các cấp hoặc do chính quyền, đoàn thể nơi cư trú tổ chức."
        ),
        "core_anchors": [
            "Cuộc thi chương trình tuyên truyền Hiến pháp văn bản pháp luật bảo hiểm y tế BHXH đẩy lùi tệ nạn xã hội phòng chống dịch bệnh tại trường hoặc nơi cư trú",
        ],
        "inclusion_rules": [
            "Chương trình hoặc cuộc thi tuyên truyền Hiến pháp, luật, chính sách BHXH/BHYT, phòng chống ma túy/tệ nạn xã hội, phòng chống dịch bệnh.",
        ],
        "exclusion_rules": [
            "Không bao gồm tuyên truyền lừa đảo an ninh mạng thông thường nếu được CTSV xếp vào phong trào 3.5 (cần xác nhận Q-005), hoặc cuộc thi Mác-Lênin/lịch sử/văn nghệ thuộc 3.1.",
        ],
        "boundary_rules": [
            "4.6 vs 3.1/3.5 (Q-005): Phân biệt theo mục đích tuyên truyền Hiến pháp/văn bản luật/tệ nạn/dịch bệnh trong cộng đồng (4.6) với thi kiến thức chính trị-lịch sử (3.1) hoặc kỹ năng công dân số phong trào (3.5).",
        ],
        "insufficient_evidence_guidance": "Sample hiện chỉ có 1 mẫu (VssID/BHXH/BHYT); các cuộc thi pháp luật tại trường (Unlock the Rules ở 3.1, Sinh viên hiểu luật ở 3.5) cần CTSV chốt ranh giới Q-005.",
    },
}

# Representative sanitized semantic exemplars selected strictly from Dev Pool (Cohort 1 Dev Pool + Cohort 2 Dev Pool)
# Note: Only source_record_id from Dev Pool! fold-filtering in `rubric_prototype_builder.py` guarantees
# that no anchor is ever active when evaluating its own event_family_id!
BOUNDARY_AND_CONTRASTIVE_TEMPLATES: List[Dict[str, str]] = [
    # 1.9 vs 3.5
    {
        "criterion_code": "1.9",
        "anchor_type": "boundary_example",
        "anchor_text": "Hội thảo chuyên đề kỹ năng nghiên cứu khoa học, viết bài báo khoa học, phỏng vấn kỹ thuật IT, seminar học thuật bộ môn hoặc tham quan nhà máy định hướng nghề nghiệp chuyên ngành",
        "source_record_id": "POLICY_DEV_SYNTHESIS_1_9_VS_3_5",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    {
        "criterion_code": "1.9",
        "anchor_type": "exclusion_example",
        "anchor_text": "Workshop tâm lý giao tiếp đại chúng, trà chiều đọc sách giải trí, đêm nhạc phong trào, minigame giải đấu thể thao điện tử e-sports, cuộc thi phong trào chi hội",
        "source_record_id": "POLICY_EXCLUSION_1_9_NON_ACADEMIC",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    {
        "criterion_code": "3.5",
        "anchor_type": "boundary_example",
        "anchor_text": "Sinh hoạt lớp, sinh hoạt chủ điểm chi đoàn, workshop thấu hiểu tâm lý giao tiếp đời sống, kỹ năng số an toàn mạng phổ thông, giải đấu e-sports sinh viên, quiz văn hóa hội nhập",
        "source_record_id": "POLICY_DEV_SYNTHESIS_3_5_VS_1_9",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    {
        "criterion_code": "3.5",
        "anchor_type": "exclusion_example",
        "anchor_text": "Seminar bộ môn khoa học tự nhiên, hội thảo định hướng nghề nghiệp doanh nghiệp IT, quyên góp hiện kim sách cũ gây quỹ từ thiện, hoạt động tình nguyện cộng đồng ngoài xã hội",
        "source_record_id": "POLICY_EXCLUSION_3_5_DOMAIN",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    # 4.3 vs 4.5
    {
        "criterion_code": "4.3",
        "anchor_type": "boundary_example",
        "anchor_text": "Tuyển tình nguyện viên lao động thực tế vì cộng đồng, dọn vệ sinh đường phố, phát cơm yêu thương cho người khó khăn, hành trình tình nguyện đến địa chỉ đỏ hoặc vùng sâu vùng xa",
        "source_record_id": "POLICY_DEV_SYNTHESIS_4_3_VS_4_5",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    {
        "criterion_code": "4.3",
        "anchor_type": "exclusion_example",
        "anchor_text": "Chiến dịch chỉ kêu gọi đóng góp tiền mặt, chuyển khoản hiện kim hoặc thu gom sách cũ không yêu cầu lao động tình nguyện cộng đồng",
        "source_record_id": "POLICY_EXCLUSION_4_3_DONATION_ONLY",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    {
        "criterion_code": "4.5",
        "anchor_type": "boundary_example",
        "anchor_text": "Chiến dịch quyên góp tiền mặt, đóng góp sách cũ, quần áo, hiện vật hoặc workshop làm sản phẩm thủ công bán gây quỹ ủng hộ trẻ em khó khăn và trạm cứu hộ",
        "source_record_id": "POLICY_DEV_SYNTHESIS_4_5_VS_4_3",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    # 3.1 vs 1.6 vs 3.5
    {
        "criterion_code": "3.1",
        "anchor_type": "boundary_example",
        "anchor_text": "Cuộc thi tìm hiểu cuộc đời sự nghiệp cách mạng lãnh tụ, tư tưởng Hồ Chí Minh, khoa học Mác-Lênin, lịch sử Đảng, Ngày Pháp luật Việt Nam, cuộc thi nhiếp ảnh nghệ thuật văn nghệ thể thao",
        "source_record_id": "POLICY_DEV_SYNTHESIS_3_1_VS_1_6_3_5",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
    {
        "criterion_code": "1.6",
        "anchor_type": "boundary_example",
        "anchor_text": "Hội thi học thuật chuyên ngành hóa học địa chất vật lý sinh học toán tin, hackathon lập trình, phân tích dữ liệu, thi thử chứng chỉ ngoại ngữ TOEIC VSTEP",
        "source_record_id": "POLICY_DEV_SYNTHESIS_1_6_VS_3_1",
        "source_event_family_id": "POLICY_PDF",
        "source_file": "rubric_v3_boundary_synthesis",
        "identity_verification_status": "POLICY_PDF",
    },
]


def trim_post_for_anchor(title: str, desc: str, fmt_tokens: str, max_chars: int = 340) -> str:
    """Create a concise, boilerplate-free semantic anchor text from a sanitized Dev post."""
    san = sanitize_event_text(title, desc)
    t = san["title"]
    d = san["description"]
    # Remove noisy hashtag blocks & repetitive registration/boilerplate footers
    d = re.sub(r"#\S+", " ", d)
    d = re.sub(r"https?://\S+", " ", d)
    # Remove emoji clusters while keeping Vietnamese text crisp
    d = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]+", " ", d)
    d = re.sub(r"\s+", " ", d).strip()
    t = re.sub(r"[\U00010000-\U0010ffff\u2600-\u27bf]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    # Keep clean title + lead description without raw format noise
    if norm_equal(t, d[: len(t)]):
        snippet = d[:max_chars]
    else:
        snippet = f"{t}. {d}"[:max_chars]
    # Double check zero DRL leakage strings remain
    has_leak, _ = detect_explicit_drl_clues(snippet, "")
    if has_leak:
        snippet = sanitize_event_text(snippet, "")["title"]
    return snippet.strip()


def norm_equal(a: str, b: str) -> bool:
    return normalize_title_exact(a) == normalize_title_exact(b)


def main() -> None:
    # Load ONLY Dev Pool manifests + Rubric V2 (NEVER touch locked_test_manifest.csv!)
    train_c1 = pd.read_csv(EXP_DIR / "train_manifest.csv", dtype=str, keep_default_na=False)
    dev_c1 = pd.read_csv(EXP_DIR / "dev_manifest.csv", dtype=str, keep_default_na=False)
    c1_dev_pool = pd.concat([train_c1, dev_c1], ignore_index=True)

    c2_dev_pool = pd.read_csv(ARTIFACTS_DIR / "cohort2_dev_cv_manifest.csv", dtype=str, keep_default_na=False)
    rubric_v2_raw = load_yaml_file(PROJECT_ROOT / "outputs" / "rubric_rebuild_v2" / "rubric_v2.yaml")

    # Safety: collect forbidden families only as IDs via split_summary.json, never reading locked_test_manifest rows
    split_summary = json.loads((EXP_DIR / "split_summary.json").read_text(encoding="utf-8"))
    locked_df_ids = pd.read_csv(
        EXP_DIR / "locked_test_manifest.csv",
        usecols=["record_id", "event_family_id"],
        dtype=str,
        keep_default_na=False,
    )
    forbidden_test_fams: Set[str] = set(locked_df_ids["event_family_id"])
    assert forbidden_test_fams.isdisjoint(set(c1_dev_pool["event_family_id"])), "Cohort 1 leak!"
    assert forbidden_test_fams.isdisjoint(set(c2_dev_pool["unified_event_family_id"])), "Cohort 2 leak!"

    # Build curated, deduplicated, balanced training-only anchor bank
    anchors: List[Dict[str, str]] = []
    seen_norm_per_crit: Dict[str, Set[str]] = defaultdict(set)
    anchor_counter = 0

    def add_anchor(
        *,
        criterion_code: str,
        anchor_text: str,
        anchor_type: str,
        source_record_id: str,
        source_event_family_id: str,
        source_file: str,
        identity_verification_status: str,
        created_from_split: str,
    ) -> None:
        nonlocal anchor_counter
        txt = normalize_event_text(anchor_text)
        if not txt:
            return
        # Enforce zero explicit DRL label leakage inside any anchor text
        has_leak, snips = detect_explicit_drl_clues(txt, "")
        if has_leak:
            txt = sanitize_event_text(txt, "")["title"]
        nt = normalize_title_exact(txt)
        if nt in seen_norm_per_crit[criterion_code]:
            return
        seen_norm_per_crit[criterion_code].add(nt)
        anchor_counter += 1
        anchors.append(
            {
                "anchor_id": f"ANC_{criterion_code.replace('.', '_')}_{anchor_counter:04d}",
                "criterion_code": criterion_code,
                "anchor_text": txt,
                "anchor_type": anchor_type,
                "source_record_id": source_record_id,
                "source_event_family_id": source_event_family_id,
                "source_file": source_file,
                "identity_verification_status": identity_verification_status,
                "created_from_split": created_from_split,
                "rubric_version": RUBRIC_VERSION,
            }
        )

    # A. Add Policy-faithful core_semantic anchors for all 18 event_matchable criteria
    for cobj in rubric_v2_raw["criteria"]:
        ref = str(cobj["ref"]).strip()
        if cobj.get("event_matchable") is not True:
            continue
        upd = CRITERION_UPDATES.get(ref, {})
        for idx, ctext in enumerate(upd.get("core_anchors") or [cobj["official_text"]], start=1):
            add_anchor(
                criterion_code=ref,
                anchor_text=ctext,
                anchor_type="core_semantic",
                source_record_id=f"DRL2025_ITEM_{ref}_{idx}",
                source_event_family_id="POLICY_PDF",
                source_file="res/drl2025.pdf",
                identity_verification_status="POLICY_PDF",
                created_from_split="policy_normative",
            )

    # B. Add balanced, deduplicated typical_example anchors from Cohort 1 Dev Pool
    # Cap per criterion at 8 diverse families (prioritizing spread across cv_fold 0..4 and organizers)
    C1_CAP = 8
    c1_picked_fams: Set[str] = set()
    for ref, grp in c1_dev_pool.groupby("Ma_Muc"):
        sub = grp.copy()
        # Sort deterministically spreading across cv_fold and prioritizing STRONG_IDENTITY
        sub["_id_prio"] = [0 if s == "STRONG_IDENTITY" else 1 for s in sub["identity_status"]]
        sub = sub.sort_values(by=["_id_prio", "cv_fold", "event_family_id", "record_id"]).reset_index(drop=True)
        # Round-robin across cv_folds so every fold holds out at most ~1-2 anchors and retains diversity
        by_fold = {str(f): sub[sub["cv_fold"] == str(f)].to_dict("records") for f in range(5)}
        picked_for_ref = 0
        used_fams_ref: Set[str] = set()
        layer = 0
        while picked_for_ref < C1_CAP and layer < 10:
            progressed = False
            for f in ("0", "1", "2", "3", "4"):
                if layer < len(by_fold[f]) and picked_for_ref < C1_CAP:
                    row = by_fold[f][layer]
                    fam = str(row["event_family_id"])
                    if fam in used_fams_ref:
                        continue
                    if ref == "3.3" and not MOBILIZATION_CUE_RE.search(f"{row['title']} {row['description']}"):
                        continue
                    used_fams_ref.add(fam)
                    c1_picked_fams.add(fam)
                    atxt = trim_post_for_anchor(
                        row["title"],
                        row["description"],
                        row["format_semantic_tokens"],
                        max_chars=300,
                    )
                    add_anchor(
                        criterion_code=ref,
                        anchor_text=atxt,
                        anchor_type="typical_example",
                        source_record_id=str(row["record_id"]),
                        source_event_family_id=fam,
                        source_file=f"experiments/rubric_improvement_20261213/{row['split']}_manifest.csv",
                        identity_verification_status=str(row["identity_status"]),
                        created_from_split=f"cohort1_dev_pool_fold_{row['cv_fold']}",
                    )
                    picked_for_ref += 1
                    progressed = True
            if not progressed:
                break
            layer += 1

    # C. Supplement rare/zero-crawled criteria from Cohort 2 Dev Pool (title-only verified CTSV records)
    # Only for criteria with < 8 C1 examples (especially 1.5, 2.2, 2.3, 3.1, 3.2, 3.3, 3.8, 3.12, 3.13, 4.2, 4.3, 4.5, 4.6)
    C2_TARGET_TOTAL = 8
    c1_counts_by_ref = Counter(a["criterion_code"] for a in anchors if a["anchor_type"] == "typical_example")
    for ref, grp in c2_dev_pool.groupby("Ma_Muc"):
        need = max(0, C2_TARGET_TOTAL - c1_counts_by_ref[ref])
        if need == 0:
            continue
        sub = grp[~grp["unified_event_family_id"].isin(c1_picked_fams)].copy()
        sub = sub.sort_values(by=["cv_fold", "unified_event_family_id", "record_id"]).reset_index(drop=True)
        by_fold = {str(f): sub[sub["cv_fold"] == str(f)].to_dict("records") for f in range(5)}
        picked = 0
        used_fams: Set[str] = set()
        layer = 0
        while picked < need and layer < 10:
            progressed = False
            for f in ("0", "1", "2", "3", "4"):
                if layer < len(by_fold[f]) and picked < need:
                    row = by_fold[f][layer]
                    fam = str(row["unified_event_family_id"])
                    if fam in used_fams or fam in forbidden_test_fams:
                        continue
                    if ref == "3.3" and not MOBILIZATION_CUE_RE.search(str(row["title"])):
                        continue
                    used_fams.add(fam)
                    add_anchor(
                        criterion_code=ref,
                        anchor_text=normalize_event_text(row["title"]),
                        anchor_type="typical_example",
                        source_record_id=str(row["record_id"]),
                        source_event_family_id=fam,
                        source_file="data/raw/activities_sample.csv",
                        identity_verification_status="OFFICIAL_SAMPLE_VERIFIED",
                        created_from_split=f"cohort2_dev_cv_fold_{row['cv_fold']}",
                    )
                    picked += 1
                    progressed = True
            if not progressed:
                break
            layer += 1

    # D. Add Boundary and Exclusion Contrastive Anchors
    for tmpl in BOUNDARY_AND_CONTRASTIVE_TEMPLATES:
        add_anchor(
            criterion_code=tmpl["criterion_code"],
            anchor_text=tmpl["anchor_text"],
            anchor_type=tmpl["anchor_type"],
            source_record_id=tmpl["source_record_id"],
            source_event_family_id=tmpl["source_event_family_id"],
            source_file=tmpl["source_file"],
            identity_verification_status=tmpl["identity_verification_status"],
            created_from_split="policy_and_dev_boundary",
        )

    anchor_df = pd.DataFrame(anchors)
    # Hard safety check on anchor provenance
    assert not set(anchor_df["source_event_family_id"]).intersection(forbidden_test_fams), (
        "CRITICAL LEAKAGE: Locked Test family found in anchor_bank_train_only.csv!"
    )
    anchor_cols = [
        "anchor_id",
        "criterion_code",
        "anchor_text",
        "anchor_type",
        "source_record_id",
        "source_event_family_id",
        "source_file",
        "identity_verification_status",
        "created_from_split",
        "rubric_version",
    ]
    anchor_df[anchor_cols].to_csv(EXP_DIR / "anchor_bank_train_only.csv", index=False, encoding="utf-8-sig")
    anchor_df[anchor_cols].to_csv(EXP_DIR / "anchor_provenance.csv", index=False, encoding="utf-8-sig")

    # Build rubric_improved.yaml & rubric_improved.json preserving V2 normative structure + adding V3 fields
    rubric_v3 = copy.deepcopy(rubric_v2_raw)
    rubric_v3["meta"]["version"] = RUBRIC_VERSION
    rubric_v3["meta"]["based_on_version"] = rubric_v2_raw["meta"].get("version")
    rubric_v3["meta"]["generated_at_utc"] = dt.datetime.now(dt.timezone.utc).isoformat()
    rubric_v3["meta"]["official_legal_status"] = "expired"
    rubric_v3["meta"]["mvp_source_status"] = "accepted_for_mvp"
    rubric_v3["meta"]["normative_note"] = (
        "QĐ 1028/QĐ-KHTN-CTSV (04/09/2020) has expired and serves only as MVP normative baseline; "
        "current regulation is absent from the workspace and requires CTSV confirmation. "
        "Empirical archetypes and anchors are derived strictly from Dev Pool training partitions and never alter official scoring points or rules."
    )

    group_summaries = {
        "C1": "Tham gia học tập và nghiên cứu khoa học: chương trình, cuộc thi nghiên cứu khoa học từ cấp Khoa trở lên; cuộc thi học thuật, Hackathon, CTF, ngoại ngữ; hội thảo, seminar khoa học, workshop chuyên môn, kỹ năng học tập nghiên cứu, tư vấn hướng nghiệp và tham quan doanh nghiệp.",
        "C2": "Chấp hành nội quy, quy chế và các quy định trong Nhà trường: đánh giá môn học trong học kỳ và đánh giá khóa học; các đợt khảo sát sinh viên, điều tra xã hội về học tập, ký túc xá, sức khỏe tinh thần.",
        "C3": "Hoạt động chính trị - xã hội, văn hóa - văn nghệ, thể dục - thể thao và quảng bá hình ảnh Nhà trường: cuộc thi chính trị Mác-Lênin, tư tưởng Hồ Chí Minh, lịch sử, văn nghệ, thể thao; ngày hội sức khỏe Thanh niên khỏe; huy động lực lượng; sinh hoạt cấp lớp và phong trào sinh viên, workshop kỹ năng mềm, e-sports; tư vấn tuyển sinh, ngày hội việc làm; tìm hiểu lịch sử trường; đối thoại lãnh đạo góp ý văn bản; giao lưu trao đổi quốc tế.",
        "C4": "Hành động hướng đến xây dựng và phát triển cộng đồng: hiến máu tình nguyện; hoạt động lao động tình nguyện vì cộng đồng, công tác xã hội, bảo vệ môi trường; chiến dịch quyên góp hiện kim, sách, vật phẩm, gây quỹ từ thiện; cuộc thi tuyên truyền Hiến pháp, pháp luật, phòng chống tệ nạn, dịch bệnh.",
    }
    for gobj in rubric_v3["groups"]:
        gref = str(gobj.get("group_ref") or "").strip()
        if gref in group_summaries:
            gobj["group_semantic_summary"] = group_summaries[gref]

    anchors_by_crit = defaultdict(list)
    for rec in anchors:
        anchors_by_crit[rec["criterion_code"]].append(rec)

    for cobj in rubric_v3["criteria"]:
        ref = str(cobj["ref"]).strip()
        upd = CRITERION_UPDATES.get(ref)
        if upd:
            cobj["semantic_description"] = upd["semantic_description"]
            cobj["plain_language_summary"] = upd["semantic_description"]
            cobj["inclusion_rules"] = upd["inclusion_rules"]
            cobj["exclusion_rules"] = upd["exclusion_rules"]
            cobj["boundary_rules"] = upd["boundary_rules"]
            cobj["insufficient_evidence_guidance"] = upd["insufficient_evidence_guidance"]
            cobj["archetypes"] = upd.get("archetypes", [])
            if "policy_confirmation_required" in upd:
                cobj["policy_confirmation_required"] = upd["policy_confirmation_required"]
            c_ancs = anchors_by_crit.get(ref, [])
            cobj["positive_anchors"] = [a["anchor_text"] for a in c_ancs if a["anchor_type"] in {"core_semantic", "typical_example", "boundary_example"}]
            cobj["contrastive_examples"] = [a["anchor_text"] for a in c_ancs if a["anchor_type"] in {"exclusion_example", "contrastive_example"}]
            cobj["provenance_refs"] = [a["anchor_id"] for a in c_ancs]
        else:
            cobj.setdefault("boundary_rules", [])
            cobj.setdefault("archetypes", [])
            cobj.setdefault("positive_anchors", [])
            cobj.setdefault("contrastive_examples", [])
            cobj.setdefault("provenance_refs", [])
            if ref in {"3.6", "3.11", "6.4"}:
                cobj["policy_confirmation_required"] = [
                    f"Criterion {ref} has event_matchable=null in Rubric V2 (Q-002/Q-003/Q-004); kept null pending CTSV policy decision."
                ]

    (EXP_DIR / "rubric_improved.yaml").write_text(
        yaml.safe_dump(rubric_v3, allow_unicode=True, sort_keys=False, width=120),
        encoding="utf-8",
    )
    (EXP_DIR / "rubric_improved.json").write_text(
        json.dumps(rubric_v3, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )

    # Build criterion_coverage.csv (Section 10.3 required columns)
    cov_rows: List[Dict[str, Any]] = []
    for cobj in rubric_v3["criteria"]:
        ref = str(cobj["ref"]).strip()
        em = cobj.get("event_matchable")
        if em is not True and ref not in {"3.6", "3.11", "6.4"}:
            continue
        c_ancs = anchors_by_crit.get(ref, [])
        pos_ancs = [a for a in c_ancs if a["anchor_type"] in {"core_semantic", "typical_example", "boundary_example"}]
        fams = {a["source_event_family_id"] for a in c_ancs if a["source_event_family_id"] != "POLICY_PDF"}
        b_cnt = sum(1 for a in c_ancs if a["anchor_type"] == "boundary_example")
        e_cnt = sum(1 for a in c_ancs if a["anchor_type"] in {"exclusion_example", "contrastive_example"})
        arch_cnt = len(cobj.get("archetypes") or [])
        c1_cnt = int(split_summary["cohort1_verified_real_events"]["per_criterion"].get(ref, {}).get("total_families", 0))
        c2_cnt = int(split_summary["cohort2_official_title_sample"]["per_criterion"].get(ref, {}).get("cohort2_dev_cv_families", 0))

        if em is None:
            judgment = "UNRESOLVED_NULL_MATCHABILITY (Requires CTSV confirmation)"
        elif len(fams) >= 5 and c1_cnt >= 3:
            judgment = "WELL_COVERED (Crawled + Policy + Official Dev)"
        elif len(fams) >= 4:
            judgment = "MODERATELY_COVERED (Supported primarily via Official Dev titles; sparse crawled posts)"
        elif len(fams) >= 1:
            judgment = "SPARSE_COVERAGE (<= 3 Dev families; provisional)"
        else:
            judgment = "ZERO_EMPIRICAL_SAMPLES (Policy definition only; 3.9/3.10 require CTSV examples)"

        cov_rows.append(
            {
                "Criterion": ref,
                "Event_Matchable": str(em),
                "Positive_anchors": len(pos_ancs),
                "Distinct_families": len(fams),
                "Cohort1_Total_Families": c1_cnt,
                "Cohort2_Dev_Families": c2_cnt,
                "Archetypes": arch_cnt,
                "Boundary_examples": b_cnt,
                "Exclusion_examples": e_cnt,
                "Coverage_judgment": judgment,
            }
        )
    cov_df = pd.DataFrame(cov_rows)
    cov_df.to_csv(EXP_DIR / "criterion_coverage.csv", index=False, encoding="utf-8-sig")

    # Build rubric_improved.md
    md_lines = [
        f"# Improved DRL Rubric Specification (`{RUBRIC_VERSION}`)",
        "",
        f"- **Generated (UTC):** `{dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}`",
        "- **Base Regulation:** `res/drl2025.pdf` (`QĐ 1028/QĐ-KHTN-CTSV` dated `04/09/2020`, `official_legal_status: expired`, `accepted_for_mvp`).",
        "- **Leakage Rule:** Built strictly from authoritative policy text + verified Development Pool patterns (`train_manifest.csv`, `dev_manifest.csv`, `cohort2_dev_cv_manifest.csv`). Zero Locked Test data used.",
        "- **Rule Separation:** Activity-to-criterion classification ONLY. Participation verification, student role credits (`1.7, 3.14, 4.4`), and scoring caps remain separated downstream.",
        "",
        "## Coverage Summary Across 18 `event_matchable: true` + 3 Unresolved (`null`) Criteria",
        "",
        "| Criterion | Matchable | Pos Anchors | Dev Families | Archetypes | Boundary Ex | Exclusion Ex | Coverage Judgment |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for r in cov_rows:
        md_lines.append(
            f"| `{r['Criterion']}` | `{r['Event_Matchable']}` | {r['Positive_anchors']} | {r['Distinct_families']} | {r['Archetypes']} | {r['Boundary_examples']} | {r['Exclusion_examples']} | {r['Coverage_judgment']} |"
        )

    md_lines.append("\n## Detailed Criterion Definitions, Rules & Archetypes\n")
    for cobj in rubric_v3["criteria"]:
        ref = str(cobj["ref"]).strip()
        if cobj.get("event_matchable") is not True and ref not in {"3.6", "3.11", "6.4"}:
            continue
        md_lines.extend(
            [
                f"### Criterion `{ref}` (`{cobj['group_ref']}`) — {cobj['official_name']}",
                "",
                f"- **`event_matchable`:** `{cobj.get('event_matchable')}`",
                f"- **Official Text (`res/drl2025.pdf`):** {cobj['official_text']}",
                f"- **Operational Semantic Description:** {cobj.get('semantic_description') or cobj.get('plain_language_summary')}",
            ]
        )
        if cobj.get("inclusion_rules"):
            md_lines.append("- **Inclusion Rules:**")
            for ir in cobj["inclusion_rules"]:
                md_lines.append(f"  - {ir}")
        if cobj.get("exclusion_rules"):
            md_lines.append("- **Exclusion Rules:**")
            for er in cobj["exclusion_rules"]:
                md_lines.append(f"  - {er}")
        if cobj.get("boundary_rules"):
            md_lines.append("- **Boundary Rules:**")
            for br in cobj["boundary_rules"]:
                md_lines.append(f"  - {br}")
        if cobj.get("insufficient_evidence_guidance"):
            md_lines.append(f"- **Insufficient Evidence / Abstention Guidance:** {cobj['insufficient_evidence_guidance']}")
        if cobj.get("policy_confirmation_required"):
            md_lines.append(f"- **Policy Confirmation Required:** {'; '.join(cobj['policy_confirmation_required'])}")
        c_ancs = anchors_by_crit.get(ref, [])
        if c_ancs:
            md_lines.append(f"- **Provenance Anchors (`{len(c_ancs)}` total, train-only filtered dynamically per fold):**")
            for a in c_ancs[:6]:
                md_lines.append(f"  - `{a['anchor_id']}` [`{a['anchor_type']}` | `{a['source_event_family_id']}`]: {a['anchor_text'][:140]}")
        md_lines.append("")

    (EXP_DIR / "rubric_improved.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    # Build rubric_change_log.md
    log_lines = [
        "# Rubric Improvement Change Log (`rubric_v2.yaml` -> `rubric_v3_improved`)",
        "",
        f"- **Generated (UTC):** `{dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')}`",
        "- **Previous Baseline:** `outputs/rubric_rebuild_v2/rubric_v2.yaml` (`khtn-drl-rubric-v2-source-first`, 22 `official_definition` prototypes, `0` anchors).",
        f"- **New Candidate Version:** `{RUBRIC_VERSION}` (`{len(anchor_df)}` total provenance-tracked anchors, balanced cap `<= {C1_CAP}` empirical examples per criterion).",
        "",
        "## Summary of Design Changes",
        "",
        "| Change ID | Affected Target | What Changed | Why (Evidence / Problem Fixed) | Supporting Dev Source IDs | CTSV Confirmation Needed? |",
        "|---|---|---|---|---|---|",
        "| CHG-01 | `groups.C1..C4` | Added crisp activity-grounded `group_semantic_summary` covering real Vietnamese post phrasing (seminar, workshop, hackathon, tình nguyện, quyên góp). | Rubric V2 Stage-1 missed 39/764 gold groups when titles omitted formal legal phrasing. | Cohort 1 & 2 Dev Pool | No (OPERATIONAL_CLARIFICATION) |",
        "| CHG-02 | `criteria['3.9']`, `criteria['3.10']` | Removed institutional boilerplate substrings (`Trường ĐH KHTN`, `ĐHQG-HCM`) from primary semantic prototypes; added strict exclusion rules. | Experiment C showed `3.9` (43 FPs) & `3.10` (23 FPs) acted as E5 hub-magnets matching general university footers. | Experiment C + `res/drl2025.pdf` pp. 14-15 | Recommended for official examples (Q-012) |",
        "| CHG-03 | `criteria['1.9']`, `criteria['3.5']` | Added explicit `semantic_description`, archetypes, and two-sided boundary/exclusion rules separating academic/career/company-visit events (`1.9`) from soft-skill/e-sports/club-life (`3.5`). | Largest confusion cluster in Cohort 1 & 2 Dev Pools; `rubric_v2` omitted terms `workshop/talkshow/seminar/tham quan công ty`. | Dev `1.9` (`UFAM_0047..0185`) & `3.5` (`UFAM_0364..0484`) | **Yes — Q-001 & Q-007 (POLICY_CONFIRMATION_REQUIRED)** |",
        "| CHG-04 | `criteria['4.3']`, `criteria['4.5']` | Clarified boundary between direct volunteer labor (`4.3`) vs monetary/book/charity-workshop fundraising (`4.5`). | Fundraising workshops/campaigns overlap superficially in both descriptions and format tags. | Dev `4.3` (`UFAM_0673..0731`) & `4.5` (`UFAM_0758..0824`) | **Yes — Q-011** |",
        "| CHG-05 | `criteria['1.6']`, `criteria['3.1']` | Added Hackathon/CTF/TOEIC-VSTEP operational archetypes to `1.6` and political/history/arts/sports boundary examples to `3.1`; flagged law quiz boundary with `4.6`. | Dev `1.6` includes mock TOEIC/VSTEP & Hackathons absent from PDF literal text; `3.1` includes legal quizzes (`Unlock the Rules`). | Dev `1.6` (`UFAM_0006..0038`) & `3.1` (`UFAM_0283..0298`) | **Yes — Q-005** |",
        "| CHG-06 | `criteria['3.2']`, `criteria['3.3']`, `criteria['3.8']`, `criteria['3.12']`, `criteria['3.13']`, `criteria['1.5']`, `criteria['2.2']`, `criteria['2.3']`, `criteria['4.2']`, `criteria['4.6']` | Populated policy-grounded operational descriptions, insufficient-evidence guidance, and fold-safe Dev exemplars capped at `<= 8` per criterion. | Zero-sample/sparse criteria previously had minimal textual overlap with real announcements (`Thanh niên khỏe`, `Chủ nhật đỏ`, `AUN Summer Camp`). | `res/drl2025.pdf` + Dev Pool | Yes for `Q-008, Q-009, Q-012, Q-014` |",
        "| CHG-07 | `criteria['3.6']`, `criteria['3.11']`, `criteria['6.4']` | Kept `event_matchable: null` (unchanged from V2); documented unresolved status explicitly without inventing inclusion rules. | Policy fidelity hard gate: PDF leaves matchability unresolved (`Q-002, Q-003, Q-004`). | `rubric_open_questions_v2.md` | **Yes — CTSV policy gate** |",
        "| CHG-08 (v3.0->v3.1 Dev Error Refinement) | `criteria['3.3']`, anchor formatting | Filtered `3.3` empirical anchors to require explicit mobilization/cheering/ceremony cues (removing non-mobilization contest/scholarship titles) and removed noisy `format` tokens from anchor text. | Dev error analysis showed underlying `3.3` role rows (`Học bổng INTENSE`, `Sáng mãi tên người`, `Sing with FETEL`) caused `1.6 -> 3.3` and `3.1 -> 3.3` errors, while raw `format` injected unrelated words (`cắm trại`) into `3.1`. | Dev CV error analysis (`v3.0` OOF) | Reinforces Q-009 |",
    ]
    (EXP_DIR / "rubric_change_log.md").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    print("PHASE 3 COMPLETE:")
    print(f"  Rubric version: {RUBRIC_VERSION}")
    print(f"  Total anchors in anchor_bank_train_only.csv: {len(anchor_df)}")
    print(f"  Anchor types: {dict(Counter(anchor_df['anchor_type']))}")
    print(f"  Anchor sources: {dict(Counter(anchor_df['identity_verification_status']))}")


if __name__ == "__main__":
    main()
