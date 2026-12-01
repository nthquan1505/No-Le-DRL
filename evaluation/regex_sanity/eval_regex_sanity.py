"""
Zero-cost deterministic sanity evaluation for `src/utility/extraction/`
(`prefilter`, `geocoder`, `heuristics`, `deduplicator`) plus a read-only
audit of `drl_database.db`.

Usage:
  python3 evaluation/regex_sanity/eval_regex_sanity.py
  python3 evaluation/regex_sanity/eval_regex_sanity.py --no-db
  python3 evaluation/regex_sanity/eval_regex_sanity.py --report-only --json-out /tmp/sanity.json
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.extraction.contracts import ALLOWED_FORMATS, ALLOWED_TOPICS, RawIngestionItem  # noqa: E402
from src.extraction.deduplicator import compute_title_similarity  # noqa: E402
from src.extraction.geocoder import EventGeocoder, clean_address_candidates  # noqa: E402
from src.extraction.heuristics import (  # noqa: E402
    extract_verbatim_keywords,
    infer_topics_and_formats,
    sanitize_and_enrich_draft,
)
from src.extraction.prefilter import reason_about_post  # noqa: E402

DEFAULT_DB_PATH = PROJECT_ROOT / "drl_database.db"


@dataclass
class CheckCaseResult:
    suite: str
    name: str
    passed: bool
    expected: str
    actual: str
    detail: str = ""


def run_prefilter_suite() -> List[CheckCaseResult]:
    """Suite 1: Deterministic pre-filter adversarial traps."""
    cases: List[Tuple[str, str, str, bool]] = [
        (
            "active_vi_workshop_with_form",
            "Workshop Kỹ năng phỏng vấn IT 2026",
            "Khoa CNTT thông báo mở đơn đăng ký Workshop Kỹ năng phỏng vấn. "
            "Thời gian: 14:00 ngày 20/11/2026 tại Hội trường I, 227 Nguyễn Văn Cừ. "
            "Link đăng ký: https://forms.gle/abc12345",
            True,
        ),
        (
            "active_en_seminar",
            "Seminar on Agentic AI",
            "FIT HCMUS invites students to attend an academic seminar on Agentic AI and Multiagent Systems. "
            "Venue: Room I.23, 227 Nguyen Van Cu. Register at https://forms.gle/en999.",
            True,
        ),
        (
            "active_volunteering_campaign",
            "Chiến dịch Hiến máu nhân đạo 2026",
            "Đoàn Trường phát động ngày hội hiến máu tình nguyện dành cho sinh viên HCMUS. "
            "Thời gian: 07:30 ngày 05/12/2026 tại Sảnh A, Cơ sở 2 Linh Trung. Đăng ký tham gia ngay!",
            True,
        ),
        (
            "priority0_lifecycle_cancellation",
            "",
            "Thông báo tạm hoãn chương trình Giao lưu Doanh nghiệp ngày 22/11/2026 do thời tiết xấu.",
            True,
        ),
        (
            "priority0_lifecycle_extension",
            "",
            "Gia hạn đăng ký tham gia cuộc thi Học thuật AI Challenge đến hết ngày 30/11/2026.",
            True,
        ),
        (
            "trap_recap_with_venue_words",
            "[RECAP] Ngày hội Việc làm 2026",
            "[RECAP] Tổng kết Ngày hội Việc làm 2026 đã diễn ra thành công rực rỡ tại 227 Nguyễn Văn Cừ "
            "với sự tham gia của hơn 1000 sinh viên. Cùng nhìn lại những khoảnh khắc ấn tượng vừa qua!",
            False,
        ),
        (
            "trap_congrats_honor_roll",
            "Xin chúc mừng Đội tuyển Olympic Tin học HCMUS",
            "Xin chúc mừng các bạn sinh viên xuất sắc đạt giải Nhất cuộc thi Olympic Tin học toàn quốc 2026. "
            "Cảm ơn các giảng viên đã đồng hành cùng đội tuyển!",
            False,
        ),
        (
            "trap_behind_scenes_with_copy_pasted_footer",
            "BEHIND THE FINAL STAGE",
            "Hậu trường những giờ luyện tập miệt mài của các thí sinh trước đêm chung kết.\n"
            "_______________________\n"
            "THÔNG TIN CUỘC THI:\n"
            "Thời gian: 18:00 ngày 28/11/2026\n"
            "Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ\n"
            "Đăng ký cổ vũ tại: https://forms.gle/footeronly",
            False,
        ),
        (
            "trap_routine_admin_exam_schedule",
            "Thông báo lịch thi cuối kỳ HK1",
            "Phòng Đào tạo thông báo lịch thi kết thúc học phần và danh sách phòng thi tại cơ sở 227 Nguyễn Văn Cừ. "
            "Sinh viên xem kỹ thời gian và địa điểm dự thi trên portal.",
            False,
        ),
        (
            "trap_pure_scholarship_dossier",
            "Thông báo học bổng Tiếp sức đến trường 2026",
            "Phòng CTSV thông báo xét cấp học bổng năm học 2026-2027. Sinh viên nộp hồ sơ xét học bổng "
            "trực tiếp tại văn phòng trước ngày 15/12/2026.",
            False,
        ),
        (
            "edge_scholarship_with_live_webinar",
            "Hội thảo giới thiệu Học bổng Vingroup 2026",
            "Mời sinh viên tham gia Talkshow & Info Session chia sẻ kinh nghiệm săn học bổng trực tuyến qua Zoom. "
            "Thời gian: 19:00 ngày 10/12/2026. Đăng ký giữ chỗ tại https://forms.gle/schol99.",
            True,
        ),
        (
            "trap_corporate_job_posting",
            "Tuyển dụng Fresher Backend Engineer",
            "Công ty ABC tuyển dụng vị trí Junior Software Engineer làm việc full-time tại Quận 1. "
            "Ứng viên gửi CV ứng tuyển qua email tuyển dụng trước ngày 30/11/2026.",
            False,
        ),
        (
            "trap_post_event_attendance_verification",
            "Kiểm tra minh chứng tham gia Workshop tháng 10",
            "Ban tổ chức thông báo sinh viên kiểm tra thông tin tham gia và điểm danh bổ sung cho Workshop đã diễn ra.",
            False,
        ),
        (
            "edge_exclusive_training_with_management_trainee",
            "SEE THE BIGGER PICTURE – EXCLUSIVE TRAINING",
            "MT Mentoring 2026 mang đến buổi training đặc biệt dành cho Management Trainee tại Phòng I.71, 227 Nguyễn Văn Cừ. "
            "Link đăng ký: https://global.cake.me/mtm26-training",
            True,
        ),
        (
            "edge_mock_toeic_with_scholarship_prize",
            "[THI THỬ TOEIC] THI THỬ, TRẢI NGHIỆM THẬT",
            "Chương trình Thi thử TOEIC tại Hội trường I mang lại bảng điểm chi tiết và cơ hội nhận học bổng tiếng Anh. "
            "Đăng ký tại https://tinyurl.com/TOEICT6",
            True,
        ),
        (
            "trap_institutional_feedback_survey",
            "ĐÓNG GÓP Ý KIẾN - HIẾN KẾ XÂY DỰNG NHÀ TRƯỜNG NĂM HỌC 2026 - 2027",
            "Đợt khảo sát, góp ý và hiến kế từ người học qua hệ thống hienkegopy.hcmus.edu.vn từ ngày 09/11 đến 30/11/2026.",
            False,
        ),
        (
            "trap_fundraising_snack_booth",
            "GIAN HÀNG GÂY QUỸ CHO HOẠT ĐỘNG TÌNH NGUYỆN",
            "Ghé gian hàng gây quỹ thưởng thức soda 15k, trà tắc 20k tại sân trường để ủng hộ hoạt động thiện nguyện.",
            False,
        ),
    ]

    results: List[CheckCaseResult] = []
    for name, subj, body, exp in cases:
        dec = reason_about_post(body, subject=subj)
        results.append(
            CheckCaseResult(
                suite="1_prefilter",
                name=name,
                passed=(dec.is_candidate == exp),
                expected=f"is_candidate={exp}",
                actual=f"is_candidate={dec.is_candidate}",
                detail=dec.reason,
            )
        )
    return results


def run_geocoder_suite() -> List[CheckCaseResult]:
    """Suite 2: Campus regexes, CS1/CS2 prefix trap, online skip, and province suffix check."""
    geo = EventGeocoder(cache_path=None, enable_network_geocoding=False)
    results: List[CheckCaseResult] = []

    CS1_COORD = "10.762622,106.682172"
    CS2_COORD = "10.875809,106.799178"
    UIT_COORD = "10.870009,106.803054"
    NVHSV_DHQG_COORD = "10.875120,106.800720"

    coord_cases: List[Tuple[str, str, str, bool, Optional[str]]] = [
        ("cs1_prefix_trap_227", "Cơ sở 227 Nguyễn Văn Cừ, Quận 5", "facebook (FIT HCMUS)", False, CS1_COORD),
        ("cs1_hall_i_227", "Hội trường I, Cơ sở 227 Nguyễn Văn Cừ, TP.HCM", "facebook (HCMUS)", False, CS1_COORD),
        ("cs1_explicit_cs1", "Trường ĐH Khoa học Tự nhiên - Cơ sở 1 (227 Nguyễn Văn Cừ)", "facebook (HCMUS)", False, CS1_COORD),
        ("cs2_linh_trung", "Cơ sở 2, Linh Trung, Thủ Đức", "facebook (HCMUS)", False, CS2_COORD),
        ("cs2_zero_padded", "Cơ sở 02, Trường ĐH Khoa học Tự nhiên ĐHQG-HCM", "facebook (HCMUS)", False, CS2_COORD),
        ("uit_campus", "Hội trường E, Trường ĐH Công nghệ Thông tin (UIT)", "facebook (UIT)", False, UIT_COORD),
        ("landmark_nvhsv_dhqg", "Nhà Văn hóa Sinh viên TP.HCM tại Khu đô thị ĐHQG-HCM", "facebook", False, NVHSV_DHQG_COORD),
        ("online_zoom", "Online qua Zoom", "facebook", True, None),
        ("online_fanpage_prefix", "Fanpage Nhà Văn hóa Sinh viên TP. Hồ Chí Minh", "facebook", True, None),
        ("online_truc_tuyen_fanpage", "Trực tuyến trên Fanpage Khoa CNTT - HCMUS", "facebook", True, None),
    ]

    for name, loc, src, is_on, exp in coord_cases:
        actual, diag = geo.resolve(loc, sources=src, is_online=is_on)
        results.append(
            CheckCaseResult(
                suite="2_geocoder",
                name=name,
                passed=(actual == exp),
                expected=repr(exp),
                actual=repr(actual),
                detail=f"{diag} | loc={loc!r}",
            )
        )

    out_of_province_cases = [
        ("suffix_guard_vinh_long", "Trường THCS Phú Khánh, huyện Thạnh Phú, tỉnh Vĩnh Long"),
        ("suffix_guard_vung_tau", "Biển Hồ Cốc, Xã Xuyên Mộc, Bà Rịa - Vũng Tàu"),
    ]
    for name, loc in out_of_province_cases:
        cands = clean_address_candidates(loc)
        has_hcmc = any("thành phố hồ chí minh" in c.lower() for c in cands)
        results.append(
            CheckCaseResult(
                suite="2_geocoder",
                name=name,
                passed=(not has_hcmc),
                expected="no forced ', Thành phố Hồ Chí Minh' suffix",
                actual=f"candidates={cands}",
            )
        )
    return results


def run_heuristics_suite() -> List[CheckCaseResult]:
    """Suite 3: Topic false positives, vocab bounds, URL grounding, keyword hygiene, dates."""
    results: List[CheckCaseResult] = []

    # 3.1 Pronoun "ai" false positive
    topics_pronoun, _ = infer_topics_and_formats(
        "Mọi người ai cũng có thể tham gia hoạt động tình nguyện cuối tuần này.", [], []
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="pronoun_ai_no_false_topic",
            passed=("AI" not in topics_pronoun),
            expected="'AI' not in topics",
            actual=f"topics={topics_pronoun}",
        )
    )

    # 3.2 Real AI event still detected
    topics_real_ai, _ = infer_topics_and_formats(
        "Workshop về AI và Machine Learning cho sinh viên năm 3.", [], []
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="real_AI_event_detected",
            passed=("AI" in topics_real_ai),
            expected="'AI' in topics",
            actual=f"topics={topics_real_ai}",
        )
    )

    # 3.3 School name should not inject "khoa học" or "cộng đồng" blindly
    topics_school, _ = infer_topics_and_formats(
        "Đêm hội Văn nghệ chào tân sinh viên Trường ĐH Khoa học Tự nhiên.", [], []
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="school_name_no_khoa_hoc_pollution",
            passed=("khoa học" not in topics_school),
            expected="'khoa học' not injected solely from university name",
            actual=f"topics={topics_school}",
        )
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="sinh_vien_no_cong_dong_inflation",
            passed=("cộng đồng" not in topics_school),
            expected="'cộng đồng' not injected solely from 'sinh viên'",
            actual=f"topics={topics_school}",
        )
    )

    # 3.4 Controlled vocab enforcement in sanitize_and_enrich_draft
    item_vocab = RawIngestionItem(
        source_type="facebook",
        source_id="eval_vocab",
        source_name="fit.hcmus",
        published_at="2026-11-01T10:00:00+07:00",
        content=(
            "Workshop Lập trình Web 2026 dành cho sinh viên. "
            "Thời gian: 08:00 ngày 15/11/2026 tại 227 Nguyễn Văn Cừ. "
            "Đăng ký tại https://forms.gle/web2026"
        ),
    )
    draft_vocab = sanitize_and_enrich_draft(
        {
            "classification": "new_or_active_event",
            "title": "Workshop Lập trình Web 2026",
            "description": "Chương trình giúp sinh viên thực hành xây dựng ứng dụng web.",
            "topic": ["văn hóa", "lập trình"],
            "format": ["ngoại khóa", "workshop"],
            "registration_url": "https://forms.gle/web2026",
        },
        item_vocab,
        method="gemini",
    )
    bad_t = [t for t in draft_vocab.topic if t not in ALLOWED_TOPICS]
    bad_f = [f for f in draft_vocab.format if f not in ALLOWED_FORMATS]
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="controlled_vocab_enforced",
            passed=(not bad_t and not bad_f),
            expected="all topics in ALLOWED_TOPICS and formats in ALLOWED_FORMATS",
            actual=f"invalid_topics={bad_t}, invalid_formats={bad_f}",
        )
    )

    # 3.5 Raw URLs excluded from keywords
    kws = extract_verbatim_keywords(
        "Mời tham gia workshop kỹ năng tại https://forms.gle/abc123 nhé",
        existing=["workshop", "https://forms.gle/abc123", "kỹ năng"],
    )
    has_url_kw = any("http://" in k.lower() or "https://" in k.lower() for k in kws)
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="keywords_exclude_raw_urls",
            passed=(not has_url_kw),
            expected="no URL strings in keywords",
            actual=f"keywords={kws}",
        )
    )

    # 3.6 Cross-item registration_url grounding check
    item_ground = RawIngestionItem(
        source_type="facebook",
        source_id="eval_ground",
        source_name="fit.hcmus",
        published_at="2026-11-01T10:00:00+07:00",
        content=(
            "Mời tham gia cuộc thi Thi thử TOEIC 2026 tại 227 Nguyễn Văn Cừ lúc 08:00 ngày 20/11/2026. "
            "Đăng ký tại: https://forms.gle/REAL_FORM_1"
        ),
    )
    draft_ground = sanitize_and_enrich_draft(
        {
            "classification": "new_or_active_event",
            "title": "Thi thử TOEIC 2026",
            "description": "Cuộc thi kiểm tra năng lực tiếng Anh theo chuẩn TOEIC cho sinh viên.",
            "registration_url": "https://forms.gle/LEAKED_FROM_ITEM_2",
        },
        item_ground,
        method="gemini",
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="registration_url_grounded_in_post_text",
            passed=(draft_ground.registration_url == "https://forms.gle/REAL_FORM_1"),
            expected="'https://forms.gle/REAL_FORM_1'",
            actual=repr(draft_ground.registration_url),
        )
    )

    # 3.7 Inverted reg_end > event_start sanity check
    draft_inv = sanitize_and_enrich_draft(
        {
            "classification": "new_or_active_event",
            "title": "Workshop Thực hành",
            "description": "Workshop thực hành ngắn hạn cho sinh viên.",
            "reg_start_datetime": "2026-10-10T08:00:00+07:00",
            "reg_end_datetime": "2026-11-17T23:59:00+07:00",
            "event_start_datetime": "2026-10-19T08:00:00+07:00",
            "event_end_datetime": None,
        },
        item_vocab,
        method="gemini",
    )
    inv_ok = (draft_inv.reg_end_datetime is None) or (
        draft_inv.event_start_datetime is not None
        and draft_inv.reg_end_datetime <= draft_inv.event_start_datetime
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="inverted_reg_end_after_event_start_handled",
            passed=inv_ok,
            expected="reg_end_datetime cleared or <= event_start_datetime",
            actual=f"reg_end={draft_inv.reg_end_datetime}, event_start={draft_inv.event_start_datetime}",
        )
    )

    # 3.8 Missing reg_start / reg_end defaults (Tan's Point 4)
    draft_fb = sanitize_and_enrich_draft(
        {
            "classification": "new_or_active_event",
            "title": "Workshop Python",
            "description": "Workshop hướng dẫn lập trình Python cho sinh viên năm nhất.",
            "reg_start_datetime": None,
            "reg_end_datetime": None,
            "event_start_datetime": "2026-11-20T14:00:00+07:00",
        },
        item_vocab,
        method="gemini",
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="fallback_reg_start_from_published_at",
            passed=(draft_fb.reg_start_datetime == "2026-11-01T10:00:00+07:00"),
            expected="'2026-11-01T10:00:00+07:00'",
            actual=repr(draft_fb.reg_start_datetime),
        )
    )
    results.append(
        CheckCaseResult(
            suite="3_heuristics",
            name="fallback_reg_end_from_event_start",
            passed=(draft_fb.reg_end_datetime == "2026-11-20T14:00:00+07:00"),
            expected="'2026-11-20T14:00:00+07:00'",
            actual=repr(draft_fb.reg_end_datetime),
        )
    )

    return results


def run_dedup_suite() -> List[CheckCaseResult]:
    """Suite 4: Title normalization vs series episode non-collision."""
    results: List[CheckCaseResult] = []

    sim_single = compute_title_similarity("[THÔNG BÁO] Workshop AI 2026", "Workshop AI 2026")
    results.append(
        CheckCaseResult(
            suite="4_deduplicator",
            name="single_bracket_prefix_matches",
            passed=(sim_single >= 0.85),
            expected=">= 0.85",
            actual=f"{sim_single:.3f}",
        )
    )

    sim_multi = compute_title_similarity("[HCMUS][NHẮC LỊCH] Workshop AI 2026", "Workshop AI 2026")
    results.append(
        CheckCaseResult(
            suite="4_deduplicator",
            name="multi_bracket_prefix_matches",
            passed=(sim_multi >= 0.85),
            expected=">= 0.85",
            actual=f"{sim_multi:.3f}",
        )
    )

    sim_series = compute_title_similarity(
        'SERIES "BẢN ĐỒ VĂN HÓA" - SỐ [10]: QUẢNG NINH',
        'SERIES "BẢN ĐỒ VĂN HÓA" - SỐ [12]: CÀ MAU',
    )
    results.append(
        CheckCaseResult(
            suite="4_deduplicator",
            name="series_different_episodes_below_merge_threshold",
            passed=(sim_series < 0.78),
            expected="< 0.78",
            actual=f"{sim_series:.3f}",
        )
    )

    return results


def run_db_audit_suite(db_path: Path) -> Tuple[List[CheckCaseResult], Dict[str, Any]]:
    """Suite 5: Read-only sanity audit against existing `drl_database.db`."""
    uri = f"file:{db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    results: List[CheckCaseResult] = []
    summary: Dict[str, Any] = {}

    try:
        rows = conn.execute("SELECT * FROM events").fetchall()
        total = len(rows)
        summary["total_events"] = total

        cs1_as_cs2: List[int] = []
        online_with_coord: List[int] = []
        false_ai: List[int] = []
        url_in_kw: List[int] = []
        invalid_vocab: List[int] = []
        reg_end_gt_ev_start: List[int] = []

        ai_real_re = re.compile(
            r"\bAI\b|(?i:\b(?:artificial intelligence|trí tuệ nhân tạo|machine learning|deep learning|llm|genai)\b)"
        )

        for r in rows:
            eid = int(r["event_id"])
            title = str(r["title"] or "")
            desc = str(r["description"] or "")
            loc = str(r["location"] or "")
            coord = r["coordinate"]
            is_online = bool(r["is_online"])
            reg_end = r["reg_end_datetime"]
            ev_start = r["event_start_datetime"]

            topics = json.loads(r["topic"] or "[]") if r["topic"] else []
            formats = json.loads(r["format"] or "[]") if r["format"] else []
            kws = json.loads(r["keywords"] or "[]") if r["keywords"] else []

            low_loc = loc.lower()
            has_explicit_cs2 = any(
                tok in low_loc for tok in ("linh trung", "đông hòa", "đông hoà", "cơ sở 2", "cơ sở 02")
            )
            if "227 nguyễn văn cừ" in low_loc and not has_explicit_cs2 and coord == "10.875809,106.799178":
                cs1_as_cs2.append(eid)
            is_hybrid = is_online and ("offline" in [str(f).lower() for f in formats])
            if is_online and not is_hybrid and coord is not None and str(coord).strip():
                online_with_coord.append(eid)
            if "AI" in topics and not ai_real_re.search(f"{title} {desc}"):
                false_ai.append(eid)
            if any("http://" in str(k).lower() or "https://" in str(k).lower() for k in kws):
                url_in_kw.append(eid)
            if any(t not in ALLOWED_TOPICS for t in topics) or any(f not in ALLOWED_FORMATS for f in formats):
                invalid_vocab.append(eid)
            if reg_end and ev_start and str(reg_end) > str(ev_start):
                reg_end_gt_ev_start.append(eid)

        bad_rubric: List[int] = []
        for rr in conn.execute("SELECT school_id, max_credit FROM rubric").fetchall():
            try:
                parsed = json.loads(rr["max_credit"])
                if not isinstance(parsed, list):
                    bad_rubric.append(int(rr["school_id"]))
            except Exception:
                bad_rubric.append(int(rr["school_id"]))

        checks = [
            ("db_cs1_227_misgeocoded_to_cs2", cs1_as_cs2),
            ("db_online_events_with_coordinate", online_with_coord),
            ("db_false_AI_topic_without_ai_mention", false_ai),
            ("db_raw_urls_in_keywords", url_in_kw),
            ("db_out_of_vocab_topic_or_format", invalid_vocab),
            ("db_reg_end_after_event_start", reg_end_gt_ev_start),
            ("db_invalid_rubric_max_credit_json", bad_rubric),
        ]
        summary["anomalies"] = {k: {"count": len(v), "event_ids": v[:15]} for k, v in checks}

        for name, bad_ids in checks:
            results.append(
                CheckCaseResult(
                    suite="5_db_audit",
                    name=name,
                    passed=(len(bad_ids) == 0),
                    expected="0 rows",
                    actual=f"{len(bad_ids)}/{total} rows",
                    detail=f"sample_ids={bad_ids[:10]}" if bad_ids else "",
                )
            )
    finally:
        conn.close()

    return results, summary


def _render_markdown_report(
    by_suite: Dict[str, List[CheckCaseResult]],
    total_pass: int,
    total_fail: int,
    elapsed_ms: float,
    db_summary: Dict[str, Any],
) -> str:
    now_str = datetime.now(timezone(timedelta(hours=7))).isoformat(timespec="seconds")
    lines: List[str] = [
        "# Regex, Grounding & DB Sanity Evaluation Report",
        "",
        f"- **Generated at:** `{now_str}`",
        f"- **Runtime:** `{elapsed_ms:.1f} ms` (0 LLM / network calls)",
        f"- **Score:** **{total_pass} PASS / {total_fail} FAIL** ({total_pass + total_fail} checks)",
        "",
        "## Summary by Suite",
        "",
        "| Suite | Passed | Failed | Total |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for suite, items in by_suite.items():
        p = sum(1 for i in items if i.passed)
        f = len(items) - p
        lines.append(f"| `{suite}` | {p} | {f} | {len(items)} |")

    failures = [item for items in by_suite.values() for item in items if not item.passed]
    lines.extend(["", "## Failed Checks to Fix", ""])
    if not failures:
        lines.append("All sanity checks passed.")
    else:
        lines.extend([
            "| Suite | Check | Expected | Actual | Detail |",
            "| :--- | :--- | :--- | :--- | :--- |",
        ])
        for item in failures:
            det = (item.detail or "").replace("|", "\\|")
            exp = item.expected.replace("|", "\\|")
            act = item.actual.replace("|", "\\|")
            lines.append(f"| `{item.suite}` | `{item.name}` | `{exp}` | `{act}` | {det} |")

    if db_summary:
        lines.extend([
            "",
            f"## Read-Only `drl_database.db` Audit ({db_summary.get('total_events', 0)} events)",
            "",
            "| Anomaly | Count | Sample Event IDs |",
            "| :--- | ---: | :--- |",
        ])
        for k, info in (db_summary.get("anomalies") or {}).items():
            lines.append(f"| `{k}` | {info.get('count', 0)} | `{info.get('event_ids', [])}` |")

    lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Zero-cost regex, grounding, and DB sanity evaluation.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB_PATH, help="Path to drl_database.db")
    parser.add_argument("--no-db", action="store_true", help="Skip read-only drl_database.db audit")
    parser.add_argument("--report-only", action="store_true", help="Exit 0 even if sanity checks fail")
    parser.add_argument("--json-out", type=Path, default=None, help="Optional JSON report output path")
    parser.add_argument(
        "--md-out",
        type=Path,
        default=Path(__file__).resolve().parent / "REPORT.md",
        help="Markdown report output path (default: evaluation/regex_sanity/REPORT.md)",
    )
    parser.add_argument("--no-md", action="store_true", help="Skip writing Markdown REPORT.md")
    args = parser.parse_args()

    t0 = time.monotonic()
    all_results: List[CheckCaseResult] = []
    all_results.extend(run_prefilter_suite())
    all_results.extend(run_geocoder_suite())
    all_results.extend(run_heuristics_suite())
    all_results.extend(run_dedup_suite())

    db_summary: Dict[str, Any] = {}
    if not args.no_db and args.db.is_file():
        db_res, db_summary = run_db_audit_suite(args.db)
        all_results.extend(db_res)

    elapsed_ms = (time.monotonic() - t0) * 1000.0

    by_suite: Dict[str, List[CheckCaseResult]] = {}
    for r in all_results:
        by_suite.setdefault(r.suite, []).append(r)

    print(f"=== Extraction Sanity Evaluation ({elapsed_ms:.1f} ms) ===")
    total_pass = 0
    total_fail = 0
    for suite, items in by_suite.items():
        p = sum(1 for i in items if i.passed)
        f = len(items) - p
        total_pass += p
        total_fail += f
        print(f"\n[{suite}] {p}/{len(items)} passed ({f} failed)")
        for item in items:
            tag = "PASS" if item.passed else "FAIL"
            line = f"  [{tag}] {item.name}: expected={item.expected} | actual={item.actual}"
            if item.detail and not item.passed:
                line += f" ({item.detail})"
            print(line)

    print(f"\n=== Summary: {total_pass} PASS, {total_fail} FAIL ===")

    if not args.no_md and args.md_out:
        args.md_out.parent.mkdir(parents=True, exist_ok=True)
        args.md_out.write_text(
            _render_markdown_report(by_suite, total_pass, total_fail, elapsed_ms, db_summary),
            encoding="utf-8",
        )
        print(f"Saved Markdown report to {args.md_out}")

    if args.json_out:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "elapsed_ms": round(elapsed_ms, 2),
            "passed": total_pass,
            "failed": total_fail,
            "db_summary": db_summary,
            "results": [asdict(r) for r in all_results],
        }
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Saved JSON report to {args.json_out}")

    if args.report_only:
        return 0
    return 0 if total_fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
