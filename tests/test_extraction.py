"""Unit and SQLite integration tests for `[EXT]` (`src/extraction`)."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
import shutil
import tempfile
from typing import Any, Dict, List, Tuple
import unittest

from database import DRLDatabaseManager
from src.credit_calculation.credit_calculator import update_missing_min_credits
from src.extraction import (
    DESCRIPTION_SUMMARIZATION_GUIDELINES,
    SYSTEM_INSTRUCTION,
    DirectLLMExtractor,
    EventGeocoder,
    ExtractionPipeline,
    GeminiKeyPool,
    RawIngestionItem,
    build_fallback_description,
    clean_registration_url,
    clean_summary_description,
    reason_about_post,
    resolve_registration_url_from_posters,
)
from src.extraction.contracts import UTC7


class TestPreFilter(unittest.TestCase):
    """Verify Stage-1 deterministic noise rejection and lifecycle pass-through."""

    def test_rejects_recaps_admin_scholarships_and_jobs(self) -> None:
        recap = "[RECAP] HÀNH TRÌNH KHÉP LẠI – Cảm ơn sự góp mặt của hơn 300 bạn sinh viên!"
        self.assertFalse(reason_about_post(recap).is_candidate)

        admin = "Thông báo lịch thi chi tiết cuối kỳ HK1 năm học 2026-2027 dành cho sinh viên đại học."
        self.assertFalse(reason_about_post(admin).is_candidate)

        scholarship = "THÔNG BÁO HỌC BỔNG VALLET 2026: Sinh viên nộp hồ sơ học bổng trước ngày 20/10."
        self.assertFalse(reason_about_post(scholarship).is_candidate)

        job = "BẠN ĐÃ SẴN SÀNG CHO ENGINEERING DEVELOPMENT PROGRAM 2026? Làm việc toàn thời gian cho sinh viên mới tốt nghiệp."
        self.assertFalse(reason_about_post(job).is_candidate)

    def test_rejects_behind_the_scenes_summaries_and_copy_pasted_footers(self) -> None:
        bts_with_footer = (
            "❄️ LET IT SHINE 2026 ❄️ - BEHIND THE FINAL STAGE\n"
            "Phía sau những màn trình diễn được mong chờ là những giờ luyện tập miệt mài trong phòng tập.\n"
            "_____________________________\n"
            "⭐️ THÔNG TIN CUỘC THI LET IT SHINE 2026 ⭐️\n"
            "Thời gian: 16h00 - 20h00 22/11/2026\n"
            "Địa điểm: Giảng đường 1, cơ sở phường Chợ Quán."
        )
        self.assertFalse(reason_about_post(bts_with_footer).is_candidate)

        judge_intro_footer = (
            "❄️ LET IT SHINE 2026 ❄️ - GIỚI THIỆU BAN GIÁM KHẢO\n"
            "Let IT Shine 2026 vinh dự chào đón sự đồng hành của Hội đồng Ban Giám khảo.\n"
            "_____________________________\n"
            "⭐️ THÔNG TIN VÒNG CHUNG KẾT LET IT SHINE 2026 ⭐️\n"
            "👥 Mở đơn đăng ký cho tất cả sinh viên đang theo học tại Trường Đại học Khoa học tự nhiên.\n"
            "Thời gian: 16h00 - 20h00 22/11/2026"
        )
        self.assertFalse(reason_about_post(judge_intro_footer).is_candidate)

        judge_thanks = "❄️ LET IT SHINE 2026 ❄️ - CẢM ƠN BAN GIÁM KHẢO\nVậy là sân khấu Winter Aria đã chứng kiến những bản hòa ca cuối cùng!"
        self.assertFalse(reason_about_post(judge_thanks).is_candidate)

        round_summary = (
            "MYOR 2026 | SÔI NỔI VÒNG BÁN KẾT 2 TẠI TRƯỜNG ĐẠI HỌC KHOA HỌC TỰ NHIÊN\n"
            "Ngày 21/11/2026, Vòng Bán kết 2 Cuộc thi Lắp ráp và Lập trình Robot – MYOR 2026 đã diễn ra tại Trường Đại học Khoa học tự nhiên."
        )
        self.assertFalse(reason_about_post(round_summary).is_candidate)

        event_summary = (
            "TUỔI TRẺ VẬT LÝ GÓP SỨC TẠI NGÀY HỘI TRI ÂN & KẾT NỐI 2026\n"
            "Ngày 14/11/2026 vừa qua, đông đảo đoàn viên đã tích cực tham gia hỗ trợ. Ngày hội khép lại nhưng nụ cười sẽ còn đọng mãi."
        )
        self.assertFalse(reason_about_post(event_summary).is_candidate)

        attendance_check = (
            "[THÔNG BÁO] KIỂM TRA THÔNG TIN THAM GIA CHUỖI HOẠT ĐỘNG TRỰC TUYẾN 2026\n"
            "Link đăng ký xác minh bổ sung: https://forms.gle/bgnzjYK4hwNKNVLWA"
        )
        self.assertFalse(reason_about_post(attendance_check).is_candidate)

        pipe_recap = (
            "CHEM-SPORT 2026 | RECAP LỄ KHAI MẠC HỘI THAO KHOA HÓA HỌC NĂM 2026 🎉\n"
            "Sau bao ngày chờ đợi, Lễ khai mạc Hội thao Chem-sport 2026 đã cũng đã chính thức diễn ra vào sáng ngày 28/11."
        )
        self.assertFalse(reason_about_post(pipe_recap).is_candidate)

        matchday_summary = (
            "[CHEM - SPORT 2026] - TỔNG KẾT NGÀY THI ĐẤU VÒNG BẢNG 28/11 - GIẢI BÓNG ĐÁ THUỘC KHUÔN KHỔ HỘI THAO CHEM-SPORT 2026\n"
            "Tiếp nối sức nóng từ ngày mở màn, ngày thi đấu vòng bảng của giải bóng đá đã diễn ra kịch tính."
        )
        self.assertFalse(reason_about_post(matchday_summary).is_candidate)

        after_final_note = (
            "LET IT SHINE 2026 ❄️ - AFTER THE FINAL NOTE\n"
            "Winter Aria đã khép lại thành công tốt đẹp, đánh dấu cột mốc 10 năm đáng tự hào của Let IT Shine."
        )
        self.assertFalse(reason_about_post(after_final_note).is_candidate)

        # Genuine registration for a closing & awards ceremony (active CTA + registration form) MUST still qualify
        closing_ceremony_invite = (
            "[MỞ ĐƠN ĐĂNG KÝ THAM DỰ LỄ TỔNG KẾT CHIẾN DỊCH XUÂN TÌNH NGUYỆN 2026]\n"
            "Thời gian: 18h00 ngày 15/12/2026 tại Hội trường I.\n"
            "Link đăng ký: https://forms.gle/closingCeremony2026"
        )
        self.assertTrue(reason_about_post(closing_ceremony_invite).is_candidate)

    def test_qualifies_events_scholarship_seminars_and_lifecycle_notices(self) -> None:
        workshop = "🔥 [WORKSHOP: VIẾT VÀ CHẤM ĐIỂM CV] Thời gian: 14h00 ngày 22/11/2026. Link đăng ký: https://forms.gle/abc"
        self.assertTrue(reason_about_post(workshop).is_candidate)

        sch_seminar = "THÔNG BÁO HỌC BỔNG CHÍNH PHỦ NHẬT BẢN & BUỔI HỘI THẢO GIỚI THIỆU trực tiếp tại Hội trường I."
        self.assertTrue(reason_about_post(sch_seminar).is_candidate)

        cancel_notice = "[THÔNG BÁO TẠM HOÃN] BTC xin thông báo tạm hoãn chương trình Ngày hội AI vì lý do thời tiết."
        decision = reason_about_post(cancel_notice)
        self.assertTrue(decision.is_candidate)
        self.assertTrue(decision.is_lifecycle_signal)

    def test_qualifies_mandatory_drl_and_respects_negations(self) -> None:
        shcd = (
            "THÔNG BÁO TUẦN SINH HOẠT CÔNG DÂN SINH VIÊN ĐẦU KHÓA 2026\n"
            "Thời gian: 08h00 ngày 20/09/2026 tại Giảng đường 1."
        )
        d_shcd = reason_about_post(shcd)
        self.assertTrue(d_shcd.is_candidate)
        self.assertIn("mandatory_drl_signal", d_shcd.reason)

        course_eval = (
            "THÔNG BÁO KHẢO SÁT ĐÁNH GIÁ MÔN HỌC HỌC KỲ 1\n"
            "Sinh viên vui lòng hoàn thành đánh giá hoạt động giảng dạy trước ngày 25/12/2026."
        )
        d_eval = reason_about_post(course_eval)
        self.assertTrue(d_eval.is_candidate)
        self.assertIn("mandatory_drl_signal", d_eval.reason)

        negated = "Chia sẻ tài liệu ôn tập cuối kỳ, không bắt buộc và không trừ điểm sinh viên."
        self.assertFalse(reason_about_post(negated).is_candidate)


class TestDirectLLMAndHeuristics(unittest.TestCase):
    """Verify Option B Direct REST client, key rotation, Groq failover, and URL/date sanitizers."""

    def test_clean_registration_url_unwraps_fb_redirect_and_rejects_placeholders(self) -> None:
        self.assertIsNone(clean_registration_url("free"))
        self.assertIsNone(clean_registration_url("null"))
        self.assertIsNone(clean_registration_url("Quét mã QR"))

        fb_wrapped = (
            "https://l.facebook.com/l.php?u=https%3A%2F%2Fforms.gle%2FtestForm99%3Fusp%3Dsend_form"
            "&h=AT123&fbclid=IwAR999"
        )
        self.assertEqual(
            clean_registration_url(fb_wrapped),
            "https://forms.gle/testForm99?usp=send_form",
        )

    def test_summarization_guidelines_and_description_sanitizers(self) -> None:
        # Ensure CLF-aligned summarization rules are embedded in SYSTEM_INSTRUCTION
        self.assertIn(DESCRIPTION_SUMMARIZATION_GUIDELINES, SYSTEM_INSTRUCTION)
        self.assertIn("fundraising workshop is not necessarily the same as directly performing charitable work", SYSTEM_INSTRUCTION)
        self.assertIn("guaranteed Điểm rèn luyện points unless the post explicitly states that", SYSTEM_INSTRUCTION)
        self.assertIn("2–3 concise sentences", SYSTEM_INSTRUCTION)

        # Strip accidental bullets/headings from LLM output into plain prose
        messy_llm_desc = "Summary: - Workshop hướng dẫn làm gốm gây quỹ.\n- Người tham gia được nhận sản phẩm mang về."
        self.assertEqual(
            clean_summary_description(messy_llm_desc),
            "Workshop hướng dẫn làm gốm gây quỹ. Người tham gia được nhận sản phẩm mang về.",
        )

        # Offline fallback skips greetings, duplicate title, URLs, and raw logistics lines
        raw_post = (
            "Thân chào các bạn sinh viên,\n"
            "🔥 WORKSHOP LÀM NẾN THƠM GÂY QUỸ XUÂN TÌNH NGUYỆN\n"
            "Chương trình hướng dẫn sinh viên tự tay pha chế mùi hương và đổ khuôn nến thơm thủ công.\n"
            "Toàn bộ lợi nhuận bán vé được đóng góp vào quỹ quà Tết cho trẻ em vùng cao.\n"
            "Thời gian: 14h00 ngày 10/12/2026\n"
            "Địa điểm: Sảnh I, Cơ sở 1\n"
            "Link đăng ký: https://forms.gle/candle2026"
        )
        fb_desc = build_fallback_description(raw_post, title="WORKSHOP LÀM NẾN THƠM GÂY QUỸ XUÂN TÌNH NGUYỆN")
        self.assertNotIn("Thân chào", fb_desc)
        self.assertNotIn("forms.gle", fb_desc)
        self.assertNotIn("Thời gian:", fb_desc)
        self.assertIn("nến thơm thủ công", fb_desc)

        from src.extraction.heuristics import clean_title

        self.assertEqual(
            clean_title("🔥 [XTN 2027] ĐỘI HÌNH CLB SINH VIÊN 5 TỐT", ""),
            "[XTN 2027] ĐỘI HÌNH CLB SINH VIÊN 5 TỐT",
        )
        self.assertEqual(
            clean_title("📢 [THÔNG BÁO] HỘI THẢO AI 2026", ""),
            "HỘI THẢO AI 2026",
        )
        # Missing/greeting title falls back to "<Organizer> - <Event type/activity>"
        self.assertEqual(
            clean_title(
                "Các bạn sinh viên ơi!",
                "Các bạn sinh viên ơi!\nNhanh tay đăng ký tham gia cùng tụi mình nhé.",
                organizer="CLB ITUS",
                event_type_hint="Workshop",
            ),
            "CLB ITUS - Workshop",
        )

        # Verify Gemini thought parts do not break JSON extraction
        thought_envelope = {
            "candidates": [
                {
                    "content": {
                        "parts": [
                            {"thought": True, "text": "Analyzing whether this is a recap..."},
                            {"text": json.dumps([{"source_id": "s1", "classification": "not_event"}])},
                        ]
                    }
                }
            ]
        }
        parsed_rows = DirectLLMExtractor._parse_gemini_response(json.dumps(thought_envelope))
        self.assertIsNotNone(parsed_rows)
        self.assertEqual(parsed_rows[0]["classification"], "not_event")

    def test_gemini_key_rotation_429_failover_and_schema_payload(self) -> None:
        calls: List[Tuple[str, str, Dict[str, Any]]] = []

        def fake_http_post(
            url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
        ) -> Tuple[int, Dict[str, str], str]:
            key = headers.get("x-goog-api-key", "")
            calls.append((url, key, payload))
            if key == "key_1":
                return 429, {"retry-after": "120"}, '{"error": "quota exceeded"}'
            gemini_items = [
                {
                    "source_id": "post_01",
                    "classification": "new_or_active_event",
                    "reason": "Workshop học thuật cho sinh viên",
                    "title": "Workshop Thực Chiến AI Agent 2026",
                    "description": "Buổi workshop hướng dẫn xây dựng AI Agent và cấp giấy chứng nhận tham dự.",
                    "keywords": ["workshop", "AI Agent", "sinh viên"],
                    "is_online": False,
                    "reg_start_datetime": None,
                    "reg_end_datetime": "2026-11-29T23:59:00+07:00",
                    "event_start_datetime": "2026-11-30T14:00:00+07:00",
                    # Intentionally inverted end time to verify chronological sanitizer clears it
                    "event_end_datetime": "2026-11-30T09:00:00+07:00",
                    "location": "Hội trường I, Cơ sở 1 Trường ĐH Khoa học Tự nhiên",
                    "fee": "Miễn phí",
                    "target_audience": ["sinh viên KHTN"],
                    "topic": ["AI", "học thuật"],
                    "format": ["workshop", "offline"],
                    "award": "Điểm rèn luyện, Giấy chứng nhận",
                    "organizer": "Đoàn Khoa CNTT",
                    "registration_url": "free",
                }
            ]
            envelope = {
                "candidates": [{"content": {"parts": [{"text": json.dumps(gemini_items, ensure_ascii=False)}]}}]
            }
            return 200, {}, json.dumps(envelope, ensure_ascii=False)

        pool = GeminiKeyPool(keys=["key_1", "key_2"])
        extractor = DirectLLMExtractor(
            key_pool=pool,
            gemini_model="gemini-2.5-flash-lite",
            vertex_tuned_endpoint="",
            http_post=fake_http_post,
        )
        item = RawIngestionItem(
            source_type="facebook",
            source_id="post_01",
            source_name="Đoàn Khoa CNTT - HCMUS",
            content=(
                "🔥 WORKSHOP THỰC CHIẾN AI AGENT 2026 dành cho sinh viên! "
                "Đăng ký ngay tại https://l.facebook.com/l.php?u=https%3A%2F%2Fforms.gle%2FaiAgent2026&fbclid=abc"
            ),
            published_at=datetime(2026, 11, 25, 10, 0, tzinfo=UTC7),
        )

        drafts = extractor.extract_batch([item])
        self.assertEqual(len(drafts), 1)
        draft = drafts[0]

        # Key 1 hit 429 -> rotated automatically to Key 2
        self.assertEqual([c[1] for c in calls], ["key_1", "key_2"])
        # Verified server-side structured output config was sent
        gen_cfg = calls[0][2]["generationConfig"]
        self.assertEqual(gen_cfg["responseMimeType"], "application/json")
        self.assertIn("responseSchema", gen_cfg)

        self.assertEqual(draft.extraction_method, "gemini")
        self.assertEqual(draft.title, "Workshop Thực Chiến AI Agent 2026")
        # "free" placeholder cleared and replaced by unwrapped URL from raw post text!
        self.assertEqual(draft.registration_url, "https://forms.gle/aiAgent2026")
        # Inverted end time cleared and defaulted to end of event_start day (23:59)
        self.assertEqual(draft.event_end_datetime, "2026-11-30T23:59:00+07:00")

    def test_four_datetime_fallback_rules(self) -> None:
        from src.extraction.heuristics import sanitize_and_enrich_draft

        base_item = RawIngestionItem(
            source_id="dt_rule_1",
            source_type="facebook",
            source_name="CLB CNTT",
            content="Mời các bạn tham gia Workshop Python cơ bản tại Hội trường I, đăng ký ngay!",
            published_at=datetime(2026, 11, 10, 9, 30, 0, tzinfo=UTC7),
        )
        # 1. All 4 stated -> keep all 4
        d_all = sanitize_and_enrich_draft(
            {
                "classification": "new_or_active_event",
                "title": "Workshop Python",
                "reg_start_datetime": "2026-11-11T08:00:00+07:00",
                "reg_end_datetime": "2026-11-18T23:59:00+07:00",
                "event_start_datetime": "2026-11-20T14:00:00+07:00",
                "event_end_datetime": "2026-11-20T17:00:00+07:00",
            },
            base_item,
            "gemini",
        )
        self.assertEqual(d_all.reg_start_datetime, "2026-11-11T08:00:00+07:00")
        self.assertEqual(d_all.reg_end_datetime, "2026-11-18T23:59:00+07:00")
        self.assertEqual(d_all.event_start_datetime, "2026-11-20T14:00:00+07:00")
        self.assertEqual(d_all.event_end_datetime, "2026-11-20T17:00:00+07:00")

        # 2. Only event_start stated -> reg_start=published_at, reg_end=event_start, event_end=end of event_start day
        d_fallback = sanitize_and_enrich_draft(
            {
                "classification": "new_or_active_event",
                "title": "Workshop Python",
                "event_start_datetime": "2026-11-20T14:00:00+07:00",
            },
            base_item,
            "gemini",
        )
        self.assertEqual(d_fallback.reg_start_datetime, "2026-11-10T09:30:00+07:00")
        self.assertEqual(d_fallback.reg_end_datetime, "2026-11-20T14:00:00+07:00")
        self.assertEqual(d_fallback.event_end_datetime, "2026-11-20T23:59:00+07:00")

        # 3. Missing event_end but post mentions multi-day duration ('3 ngày') -> start + 2 days at 23:59
        multi_day_item = RawIngestionItem(
            source_id="dt_rule_2",
            source_type="facebook",
            source_name="Đoàn Hội",
            content="Hội trại truyền thống diễn ra trong 3 ngày 2 đêm tại cơ sở Linh Trung, đăng ký ngay!",
            published_at=datetime(2026, 11, 10, 9, 30, 0, tzinfo=UTC7),
        )
        d_multi = sanitize_and_enrich_draft(
            {
                "classification": "new_or_active_event",
                "title": "Hội trại truyền thống",
                "event_start_datetime": "2026-11-20T07:00:00+07:00",
            },
            multi_day_item,
            "gemini",
        )
        self.assertEqual(d_multi.event_end_datetime, "2026-11-22T23:59:00+07:00")

    def test_groq_failover_and_offline_heuristic_fallback(self) -> None:
        def fake_groq_only_http(
            url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
        ) -> Tuple[int, Dict[str, str], str]:
            if "generativelanguage.googleapis.com" in url:
                return 503, {}, "unavailable"
            groq_body = {
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "items": [
                                        {
                                            "source_id": "post_groq",
                                            "classification": "new_or_active_event",
                                            "reason": "Cuộc thi học thuật",
                                            "title": "Cuộc thi Lập trình ICPC HCMUS",
                                            "description": "Sân chơi thuật toán cho sinh viên.",
                                            "keywords": ["cuộc thi", "lập trình"],
                                            "is_online": False,
                                            "location": "Cơ sở 2 ĐH Khoa học Tự nhiên",
                                            "fee": "",
                                            "target_audience": ["sinh viên"],
                                            "topic": ["lập trình"],
                                            "format": ["cuộc thi"],
                                            "award": "Giải thưởng",
                                            "organizer": "Khoa CNTT",
                                            "registration_url": "https://forms.gle/icpc2026",
                                        }
                                    ]
                                }
                            )
                        }
                    }
                ]
            }
            return 200, {}, json.dumps(groq_body)

        item = RawIngestionItem(
            source_type="facebook",
            source_id="post_groq",
            source_name="Khoa CNTT",
            content="Cuộc thi Lập trình ICPC HCMUS ngày 12/12/2026 tại Cơ sở 2. Đăng ký: https://forms.gle/icpc2026",
            published_at=datetime(2026, 11, 28, 8, 0, tzinfo=UTC7),
        )

        # 1. Gemini 503 -> fails over to Groq
        groq_extractor = DirectLLMExtractor(
            key_pool=GeminiKeyPool(keys=["bad_key"]),
            gemini_model="gemini-2.5-flash-lite",
            groq_api_key="gsk_test",
            vertex_tuned_endpoint="",
            http_post=fake_groq_only_http,
        )
        with self.assertLogs("src.extraction.llm_client", level="WARNING"):
            d_groq = groq_extractor.extract_batch([item])[0]
        self.assertEqual(d_groq.extraction_method, "groq")
        self.assertEqual(d_groq.event_start_datetime, "2026-12-12T08:00:00+07:00")

        # 2. Zero cloud keys -> falls back to deterministic offline heuristic
        offline_extractor = DirectLLMExtractor(
            key_pool=GeminiKeyPool(keys=[]), groq_api_key="", vertex_tuned_endpoint=""
        )
        d_heur = offline_extractor.extract_batch([item])[0]
        self.assertEqual(d_heur.extraction_method, "heuristic")
        self.assertEqual(d_heur.classification, "new_or_active_event")
        self.assertEqual(d_heur.registration_url, "https://forms.gle/icpc2026")

    def test_extracts_mandatory_penalty_metadata(self) -> None:
        from src.extraction.heuristics import (
            extract_mandatory_penalty_signal,
            heuristic_extract_item,
            sanitize_and_enrich_draft,
        )

        # SHCD -> mandatory -20
        self.assertEqual(
            extract_mandatory_penalty_signal("Thông báo tham gia Tuần Sinh hoạt Công dân 2026."),
            (True, -20),
        )
        # Course evaluation -> mandatory -5
        self.assertEqual(
            extract_mandatory_penalty_signal("Nhắc nhở thực hiện đánh giá môn học HK1 đúng hạn."),
            (True, -5),
        )
        # Explicit penalty -> -10
        self.assertEqual(
            extract_mandatory_penalty_signal("Sinh viên không điền form sẽ bị trừ 10 điểm rèn luyện."),
            (True, -10),
        )
        # Generic mandatory without explicit points -> (True, None)
        self.assertEqual(
            extract_mandatory_penalty_signal("Sinh viên K25 bắt buộc điền form khảo sát nhu cầu học tập."),
            (True, None),
        )
        # Negations -> (False, None)
        self.assertEqual(
            extract_mandatory_penalty_signal("Hoạt động tự nguyện, không bắt buộc và không bị trừ 5 điểm."),
            (False, None),
        )
        # Elective SHCD specialty credit ("chuyên đề B, đợt SHCD") -> NOT mandatory
        self.assertEqual(
            extract_mandatory_penalty_signal(
                "Workshop Đủ nắng hoa sẽ nở: Sinh viên khoá 2024, 2025 tham gia được tính "
                "tích luỹ hoạt động chuyên đề B, đợt sinh hoạt công dân – sinh viên đầu năm học 2026-2027."
            ),
            (False, None),
        )
        self.assertEqual(
            extract_mandatory_penalty_signal("Xác nhận hoàn thành chuyên đề Sinh hoạt công dân"),
            (False, None),
        )

        # Heuristic end-to-end populates draft.is_mandatory & draft.penalty_credit
        shcd_item = RawIngestionItem(
            source_type="email",
            source_id="shcd_1",
            source_name="Phòng CTSV",
            subject="Thông báo Tuần Sinh hoạt Công dân 2026",
            content="Sinh viên K25 bắt buộc tham gia SHCD lúc 08h00 ngày 10/10/2026 tại Hội trường I.",
            published_at=datetime(2026, 9, 25, 8, 0, tzinfo=UTC7),
        )
        d_shcd = heuristic_extract_item(shcd_item)
        self.assertEqual(d_shcd.classification, "new_or_active_event")
        self.assertTrue(d_shcd.is_mandatory)
        self.assertEqual(d_shcd.penalty_credit, -20)
        self.assertIn("20", d_shcd.award)

        # Explicitly mocked LLM negative penalty overrides heuristic default
        d_custom = sanitize_and_enrich_draft(
            {
                "classification": "new_or_active_event",
                "title": "Khảo sát bắt buộc Khoa CNTT",
                "description": "Khảo sát bắt buộc dành cho sinh viên.",
                "is_mandatory": True,
                "penalty_credit": 10,  # should normalize to -10
            },
            item=RawIngestionItem(
                source_type="email",
                source_id="mand_llm_1",
                source_name="Khoa CNTT",
                content="Sinh viên bắt buộc hoàn thành biểu mẫu khảo sát trước ngày 20/12/2026.",
                published_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC7),
            ),
            method="gemini",
        )
        self.assertTrue(d_custom.is_mandatory)
        self.assertEqual(d_custom.penalty_credit, -10)

    def test_vertex_tuned_endpoint_routing_and_fallback(self) -> None:
        from src.extraction.llm_client import build_vertex_endpoint_url

        self.assertEqual(
            build_vertex_endpoint_url("projects/632079045289/locations/us/endpoints/31982594228748288"),
            (
                "https://aiplatform.us.rep.googleapis.com/v1/projects/632079045289/locations/us/endpoints/31982594228748288:generateContent",
                "632079045289",
            ),
        )
        self.assertEqual(
            build_vertex_endpoint_url("projects/my-proj/locations/us-central1/endpoints/999"),
            (
                "https://us-central1-aiplatform.googleapis.com/v1/projects/my-proj/locations/us-central1/endpoints/999:generateContent",
                "my-proj",
            ),
        )

        seen_calls: List[Tuple[str, Dict[str, str], Dict[str, Any]]] = []

        def fake_vertex_http(
            url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
        ) -> Tuple[int, Dict[str, str], str]:
            seen_calls.append((url, dict(headers), payload))
            rows = [
                {
                    "source_id": "v_post_1",
                    "classification": "new_or_active_event",
                    "reason": "Workshop học thuật",
                    "title": "Workshop Vertex AI",
                    "description": "Hội thảo thực hành Vertex AI cho sinh viên.",
                    "keywords": ["Vertex AI", "workshop"],
                    "is_online": False,
                    "event_start_datetime": "2026-12-20T09:00:00+07:00",
                    "location": "Hội trường I",
                    "fee": "Miễn phí",
                    "target_audience": ["Sinh viên HCMUS"],
                    "topic": ["AI"],
                    "format": ["workshop"],
                    "award": "",
                    "organizer": "Khoa CNTT",
                    "registration_url": "https://forms.gle/vertex2026",
                }
            ]
            return 200, {}, json.dumps(
                {"candidates": [{"content": {"parts": [{"text": json.dumps(rows, ensure_ascii=False)}]}}]},
                ensure_ascii=False,
            )

        extractor = DirectLLMExtractor(
            key_pool=GeminiKeyPool(keys=[]),
            groq_api_key="",
            vertex_tuned_endpoint="projects/632079045289/locations/us/endpoints/31982594228748288",
            vertex_token_provider=lambda: "ya29.fake-token",
            http_post=fake_vertex_http,
        )
        item = RawIngestionItem(
            source_type="facebook",
            source_id="v_post_1",
            source_name="fit.hcmus",
            content="Workshop Vertex AI lúc 09:00 ngày 20/12/2026 tại Hội trường I. Đăng ký: https://forms.gle/vertex2026",
            published_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC7),
        )
        draft = extractor.extract_batch([item])[0]
        self.assertEqual(len(seen_calls), 1)
        self.assertIn("aiplatform.us.rep.googleapis.com", seen_calls[0][0])
        self.assertEqual(seen_calls[0][1]["Authorization"], "Bearer ya29.fake-token")
        self.assertEqual(seen_calls[0][1]["x-goog-user-project"], "632079045289")
        self.assertEqual(seen_calls[0][2]["generationConfig"]["responseMimeType"], "application/json")
        self.assertIn("responseSchema", seen_calls[0][2]["generationConfig"])
        self.assertEqual(draft.extraction_method, "gemini")
        self.assertEqual(draft.title, "Workshop Vertex AI")


class TestQrAndGeocoder(unittest.TestCase):
    """Verify local-only QR decoding and campus/venue coordinate resolution."""

    def test_qr_decoder_filters_self_fb_and_returns_form_url(self) -> None:
        url = resolve_registration_url_from_posters(
            images_url=["https://cdn.example.com/poster1.jpg"],
            image_fetcher=lambda u, t: b"fake_image_bytes",
            qr_decoder=lambda b: [
                "https://www.facebook.com/doankhoacntt",
                "https://l.facebook.com/l.php?u=https%3A%2F%2Fforms.gle%2FqrDecoded77",
            ],
        )
        self.assertEqual(url, "https://forms.gle/qrDecoded77")

    def test_geocoder_campus_rules_shorthand_and_online_skip(self) -> None:
        geo = EventGeocoder(cache_path=None, enable_network_geocoding=False)

        c1, _ = geo.resolve("Hội trường I", sources="facebook (Đoàn Khoa CNTT - HCMUS)", is_online=False)
        self.assertEqual(c1, "10.762622,106.682172")

        c2, _ = geo.resolve("Nhà điều hành Cơ sở Linh Trung, ĐH Khoa học Tự nhiên", is_online=False)
        self.assertEqual(c2, "10.875809,106.799178")

        c_nv, _ = geo.resolve("Nhà Văn hóa Sinh viên TP.HCM tại Khu đô thị ĐHQG-HCM", is_online=False)
        self.assertEqual(c_nv, "10.875120,106.800720")

        c_online, _ = geo.resolve("Google Meet", is_online=True)
        self.assertIsNone(c_online)


class TestEndToEndDatabaseLifecycle(unittest.TestCase):
    """Verify full `EXT -> drl_database.db` flow: create, QR backfill, dedupe, update, soft-cancel, and CRD handoff."""

    def setUp(self) -> None:
        DRLDatabaseManager.reset_instance()
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="drl_ext_test_"))
        self.db_path = self.tmp_dir / "test_drl.db"
        self.db = DRLDatabaseManager(db_path=self.db_path)

        # Seed a tracked fanpage and a student user
        self.fanpage_id = int(
            self.db.insert_record(
                "fanpages",
                {
                    "fanpage_name": "Đoàn Khoa CNTT - HCMUS",
                    "facebook_url": "https://www.facebook.com/doankhoacntt.hcmus",
                    "number_of_events": 0,
                },
            )
        )
        self.user_id = "stu_001"
        self.db.insert_record(
            "users",
            {
                "user_id": self.user_id,
                "username": "student1",
                "password": "hashed_password",
                "email": "student1@student.hcmus.edu.vn",
                "start_year": 2025,
            },
        )

    def tearDown(self) -> None:
        if hasattr(self.db, "close"):
            self.db.close()
        DRLDatabaseManager.reset_instance()
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_full_lifecycle_create_duplicate_update_cancel_and_crd_integration(self) -> None:
        pipeline = ExtractionPipeline(
            db=self.db,
            llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key="", vertex_tuned_endpoint=""),
            geocoder=EventGeocoder(cache_path=None, enable_network_geocoding=False),
            qr_resolver=lambda urls: "https://forms.gle/fromPosterQR" if urls else None,
            seen_hashes_path=self.tmp_dir / "seen_hashes.json",
        )

        # 1. Ingest a scraped fanpage batch (1 recap noise + 1 valid event with QR-only poster)
        scraped_posts = [
            {
                "post_id": "p_recap",
                "post_url": "https://www.facebook.com/doankhoacntt.hcmus/posts/100",
                "content": "[RECAP] Nhìn lại những khoảnh khắc tuyệt vời của đêm nhạc vừa qua!",
                "media_urls": [],
                "published_at": "2026-11-20T18:00:00+07:00",
            },
            {
                "post_id": "p_event_1",
                "post_url": "https://www.facebook.com/doankhoacntt.hcmus/posts/101",
                "content": (
                    "📢 WORKSHOP KỸ NĂNG NGHIÊN CỨU KHOA HỌC TRONG KỶ NGUYÊN AI\n"
                    "Thời gian tổ chức: 08h30 - 11h30 ngày 05/12/2026\n"
                    "Hạn đăng ký: 23h59 ngày 03/12/2026\n"
                    "Địa điểm: Hội trường I, 227 Nguyễn Văn Cừ\n"
                    "Đối tượng tham gia: Sinh viên toàn trường\n"
                    "Quyền lợi: Cộng điểm rèn luyện và Giấy chứng nhận.\n"
                    "Quét mã QR trên poster để đăng ký tham gia!"
                ),
                "media_urls": ["https://cdn.example.com/poster_nckh.png"],
                "published_at": "2026-11-25T09:00:00+07:00",
            },
        ]

        summary1 = pipeline.extract_scraped_posts(
            scraped_posts,
            fanpage_name="Đoàn Khoa CNTT - HCMUS",
            fanpage_id=self.fanpage_id,
        )
        self.assertEqual(summary1.prefilter_rejected, 1)
        self.assertEqual(summary1.created, 1)

        ev_id = summary1.results[1].event_id
        self.assertIsNotNone(ev_id)
        assert ev_id is not None

        ev_row = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (ev_id,), table="events")
        assert ev_row is not None
        self.assertIsNone(ev_row["category"])
        self.assertIsNone(ev_row["min_credit"])
        self.assertFalse(ev_row["is_cancelled"])
        self.assertEqual(ev_row["registration_url"], "https://forms.gle/fromPosterQR")
        self.assertEqual(ev_row["coordinate"], "10.762622,106.682172")
        self.assertEqual(ev_row["event_start_datetime"], "2026-12-05T08:30:00+07:00")
        self.assertEqual(ev_row["event_end_datetime"], "2026-12-05T11:30:00+07:00")

        fp_row = self.db.fetch_one("SELECT * FROM fanpages WHERE fanpage_id = ?;", (self.fanpage_id,), table="fanpages")
        assert fp_row is not None
        self.assertEqual(fp_row["number_of_events"], 1)

        # 2. Re-running exact same batch skips via content hash
        summary_repeat = pipeline.extract_scraped_posts(
            scraped_posts,
            fanpage_name="Đoàn Khoa CNTT - HCMUS",
            fanpage_id=self.fanpage_id,
        )
        self.assertEqual(summary_repeat.skipped_seen, 2)
        self.assertEqual(summary_repeat.created, 0)

        # 3. Cross-channel email announcing the exact same event -> deduplicated + sources merged
        dup_email_res = pipeline.extract_email(
            subject="Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI",
            sender="ctsv@hcmus.edu.vn",
            content=(
                "Thân mời sinh viên tham gia Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI.\n"
                "Thời gian: 08h30 - 11h30 ngày 05/12/2026 tại Hội trường I, 227 Nguyễn Văn Cừ.\n"
                "Link đăng ký: https://forms.gle/fromPosterQR"
            ),
            received_at="2026-11-26T10:00:00+07:00",
        )
        self.assertEqual(dup_email_res.action, "duplicate")
        self.assertEqual(dup_email_res.event_id, ev_id)
        ev_after_dup = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (ev_id,), table="events")
        assert ev_after_dup is not None
        self.assertIn("email (ctsv@hcmus.edu.vn)", ev_after_dup["sources"])

        # 4. Simulate downstream CLF (`category = 1`) + CRD (`update_missing_min_credits`) + Student Subscription
        self.db.update_records("events", {"category": 1}, {"event_id": ev_id})
        crd_updated = update_missing_min_credits(db=self.db)
        self.assertEqual(crd_updated, 1)
        ev_credited = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (ev_id,), table="events")
        assert ev_credited is not None
        self.assertGreater(ev_credited["min_credit"], 0)

        self.db.insert_record(
            "event_subscription",
            {
                "user_id": self.user_id,
                "event_id": ev_id,
                "role": "participant",
                "status": "registered",
            },
        )

        # 5. Ingest an explicit schedule/venue UPDATE -> updates event without clobbering registration_url & notifies subscriber
        upd_res = pipeline.extract_email(
            subject="[THÔNG BÁO GIA HẠN ĐĂNG KÝ & THAY ĐỔI ĐỊA ĐIỂM] Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI",
            sender="doankhoacntt@hcmus.edu.vn",
            content=(
                "BTC thông báo gia hạn đăng ký và thay đổi địa điểm tổ chức Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI:\n"
                "Hạn đăng ký: 23h59 ngày 04/12/2026\n"
                "Địa điểm: Nhà điều hành Cơ sở 2 ĐH Khoa học Tự nhiên (Linh Trung)"
            ),
            received_at="2026-12-01T12:00:00+07:00",
        )
        self.assertEqual(upd_res.action, "updated")
        self.assertEqual(upd_res.event_id, ev_id)
        self.assertEqual(upd_res.notifications_created, 1)

        ev_updated = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (ev_id,), table="events")
        assert ev_updated is not None
        self.assertEqual(ev_updated["coordinate"], "10.875809,106.799178")
        # Registration URL and category preserved!
        self.assertEqual(ev_updated["registration_url"], "https://forms.gle/fromPosterQR")
        self.assertEqual(str(ev_updated["category"]), "1")

        # 6. Ingest a CANCELLATION post -> soft-cancels (`is_cancelled = 1`), keeps FK valid, notifies subscriber
        cancel_summary = pipeline.extract_scraped_posts(
            [
                {
                    "post_id": "p_cancel_1",
                    "post_url": "https://www.facebook.com/doankhoacntt.hcmus/posts/105",
                    "content": (
                        "[THÔNG BÁO HỦY TỔ CHỨC] BTC xin cáo lỗi và thông báo hủy sự kiện "
                        "Workshop Kỹ năng Nghiên cứu Khoa học trong Kỷ nguyên AI vì lý do khách quan."
                    ),
                    "media_urls": [],
                    "published_at": "2026-12-03T08:00:00+07:00",
                }
            ],
            fanpage_name="Đoàn Khoa CNTT - HCMUS",
            fanpage_id=self.fanpage_id,
        )
        self.assertEqual(cancel_summary.cancelled, 1)
        ev_cancelled = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (ev_id,), table="events")
        assert ev_cancelled is not None
        self.assertTrue(ev_cancelled["is_cancelled"])

        notifs = self.db.fetch_all(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY notification_id ASC;",
            (self.user_id,),
            table="notifications",
        )
        self.assertEqual([n["type"] for n in notifs], ["update", "cancellation"])

    def test_extractor_signals_classifier_to_query_db_on_completion(self) -> None:
        from src.classification.pipeline import connect_extractor_to_classifier
        from src.embedder import BaseEmbedder
        from src.signals import SIGNAL_CLASSIFICATION_COMPLETED, SIGNAL_EXTRACTION_COMPLETED, SignalBus
        from src.vector_ops import l2_normalize
        import numpy as np

        # Use a known PREDICTED query vector from precomputed multivector embeddings
        npz_path = Path(__file__).resolve().parent.parent / "data" / "generated" / "events_cls_multivector_embeddings.npz"
        with np.load(npz_path) as npz:
            anchor_vec = l2_normalize(npz["title_description"][0].tolist())

        class _SignalTestEmbedder(BaseEmbedder):
            def encode_queries(self, texts):
                return [list(anchor_vec) for _ in texts]

            def encode_passages(self, texts):
                return [list(anchor_vec) for _ in texts]

        bus = SignalBus()
        ext_signals = []
        cls_signals = []
        bus.subscribe(SIGNAL_EXTRACTION_COMPLETED, lambda s: ext_signals.append(s))

        # Subscribe Classifier to the signal bus (it will query self.db by itself when signaled)
        unsub_cls = connect_extractor_to_classifier(
            db=self.db,
            only_unclassified=True,
            embedder=_SignalTestEmbedder(),
            bus=bus,
        )
        from src.signals import signal_bus as global_bus

        unsub_cls_done = global_bus.subscribe(SIGNAL_CLASSIFICATION_COMPLETED, lambda s: cls_signals.append(s))
        try:
            llm = DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key="", vertex_tuned_endpoint="")
            geocoder = EventGeocoder(cache_path=None, enable_network_geocoding=False)
            pipeline = ExtractionPipeline(
                db=self.db,
                llm_extractor=llm,
                geocoder=geocoder,
                enable_qr_scan=False,
                signal_bus=bus,
            )

            res = pipeline.extract_email(
                subject="Cuộc thi Học thuật An toàn Thông tin HCMUS CTF 2026",
                sender="cntt@hcmus.edu.vn",
                content=(
                    "Khoa Công nghệ Thông tin tổ chức Cuộc thi Học thuật An toàn Thông tin HCMUS CTF 2026.\n"
                    "Thời gian: 08h00 - 16h00 ngày 12/12/2026 tại Hội trường I, 227 Nguyễn Văn Cừ.\n"
                    "Link đăng ký: https://forms.gle/ctf2026"
                ),
                received_at="2026-11-28T10:00:00+07:00",
            )
            self.assertEqual(res.action, "created")
            self.assertIsNotNone(res.event_id)

            # 1. Extractor emitted exactly 1 signal with the created event_id (and 0 JSON event bodies)
            self.assertEqual(len(ext_signals), 1)
            self.assertEqual(ext_signals[0].created_event_ids, (res.event_id,))

            # 2. Classifier received the signal, queried `self.db` itself, and populated `events.category`
            from database.drl_db_manager import parse_event_category

            self.assertEqual(len(cls_signals), 1)
            self.assertEqual(cls_signals[0].total_queried_events, 1)
            row = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (res.event_id,), table="events")
            assert row is not None
            maj_cat, _ = parse_event_category(row["category"])
            self.assertIn(maj_cat, (1, 2, 3, 4, 5))

            # 3. Duplicate email causes 0 DB mutations -> no redundant signal emitted
            dup = pipeline.extract_email(
                subject="Cuộc thi Học thuật An toàn Thông tin HCMUS CTF 2026",
                sender="cntt@hcmus.edu.vn",
                content=(
                    "Khoa Công nghệ Thông tin tổ chức Cuộc thi Học thuật An toàn Thông tin HCMUS CTF 2026.\n"
                    "Thời gian: 08h00 - 16h00 ngày 12/12/2026 tại Hội trường I, 227 Nguyễn Văn Cừ.\n"
                    "Link đăng ký: https://forms.gle/ctf2026"
                ),
                received_at="2026-11-28T10:00:00+07:00",
            )
            self.assertEqual(dup.action, "skipped_seen")
            self.assertEqual(len(ext_signals), 1)
        finally:
            unsub_cls()
            unsub_cls_done()

    def test_parent_and_subevents_not_deduped_and_credits_capped_once(self) -> None:
        from src.credit_calculation import CreditCalculator, update_missing_min_credits

        llm = DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key="", vertex_tuned_endpoint="")
        geocoder = EventGeocoder(cache_path=None, enable_network_geocoding=False)
        pipeline = ExtractionPipeline(
            db=self.db,
            llm_extractor=llm,
            geocoder=geocoder,
            enable_qr_scan=False,
        )

        # 1. Ingest a month-long parent game contest
        parent_res = pipeline.extract_email(
            subject="Cuộc thi Làm Game US-GameJam 2026",
            sender="doankhoacntt@hcmus.edu.vn",
            content=(
                "Đoàn Khoa CNTT phát động Cuộc thi Làm Game US-GameJam 2026 kéo dài suốt tháng 11.\n"
                "Thời gian: từ ngày 01/11/2026 đến ngày 30/11/2026 tại Cơ sở 1, 227 Nguyễn Văn Cừ.\n"
                "Link đăng ký: https://forms.gle/usgamejam2026"
            ),
            received_at="2026-10-25T09:00:00+07:00",
        )
        self.assertEqual(parent_res.action, "created")
        parent_id = parent_res.event_id
        assert parent_id is not None

        # 2. Ingest Round 1 (even sharing the same registration_url) -> created separately + linked to parent_id
        sub1_res = pipeline.extract_email(
            subject="Cuộc thi Làm Game US-GameJam 2026 - Vòng 1: Ý tưởng",
            sender="doankhoacntt@hcmus.edu.vn",
            content=(
                "Mở cổng nộp bài Cuộc thi Làm Game US-GameJam 2026 - Vòng 1: Ý tưởng.\n"
                "Thời gian: 08h00 - 17h00 ngày 05/11/2026 tại Hội trường I, 227 Nguyễn Văn Cừ.\n"
                "Link đăng ký: https://forms.gle/usgamejam2026"
            ),
            received_at="2026-11-01T09:00:00+07:00",
        )
        self.assertEqual(sub1_res.action, "created")
        sub1_id = sub1_res.event_id
        assert sub1_id is not None and sub1_id != parent_id

        # 3. Ingest Minigame Tuần 2 and companion Workshop -> created separately + linked to parent_id
        sub2_res = pipeline.extract_email(
            subject="Cuộc thi Làm Game US-GameJam 2026 - Minigame Tuần 2",
            sender="doankhoacntt@hcmus.edu.vn",
            content=(
                "Tham gia Minigame Tuần 2 thuộc khuôn khổ Cuộc thi Làm Game US-GameJam 2026.\n"
                "Thời gian: 19h00 ngày 12/11/2026 trên Fanpage.\n"
                "Link đăng ký: https://forms.gle/usgamejam_mini2"
            ),
            received_at="2026-11-10T09:00:00+07:00",
        )
        self.assertEqual(sub2_res.action, "created")
        sub2_id = sub2_res.event_id
        assert sub2_id is not None and sub2_id not in (parent_id, sub1_id)

        sub3_res = pipeline.extract_email(
            subject="Cuộc thi Làm Game US-GameJam 2026 - Workshop Thiết kế Level",
            sender="doankhoacntt@hcmus.edu.vn",
            content=(
                "Thân mời sinh viên tham dự Workshop Thiết kế Level nằm trong khuôn khổ Cuộc thi Làm Game US-GameJam 2026.\n"
                "Thời gian: 08h30 - 11h30 ngày 18/11/2026 tại Phòng F201, 227 Nguyễn Văn Cừ.\n"
                "Link đăng ký: https://forms.gle/usgamejam_ws"
            ),
            received_at="2026-11-14T09:00:00+07:00",
        )
        self.assertEqual(sub3_res.action, "created")
        sub3_id = sub3_res.event_id
        assert sub3_id is not None

        for sid in (sub1_id, sub2_id, sub3_id):
            s_row = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (sid,), table="events")
            assert s_row is not None
            self.assertEqual(s_row["parent_event_id"], parent_id)

        # 4. Updating Round 1 updates ONLY Round 1 (not Parent) and notifies Round 1 subscribers
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": self.user_id,
                "event_id": sub1_id,
                "role": "participant",
                "status": "registered",
            },
        )
        upd_sub1 = pipeline.extract_email(
            subject="[THÔNG BÁO ĐỔI ĐỊA ĐIỂM] Cuộc thi Làm Game US-GameJam 2026 - Vòng 1: Ý tưởng",
            sender="doankhoacntt@hcmus.edu.vn",
            content=(
                "BTC thông báo thay đổi địa điểm tổ chức Cuộc thi Làm Game US-GameJam 2026 - Vòng 1: Ý tưởng:\n"
                "Địa điểm: Nhà điều hành Cơ sở 2 ĐH Khoa học Tự nhiên (Linh Trung)"
            ),
            received_at="2026-11-03T10:00:00+07:00",
        )
        self.assertEqual(upd_sub1.action, "updated")
        self.assertEqual(upd_sub1.event_id, sub1_id)
        self.assertEqual(upd_sub1.notifications_created, 1)

        # 5. Classify & populate min_credit, then verify CRD caps credit to 1 event across the whole family
        for eid in (parent_id, sub1_id, sub2_id, sub3_id):
            self.db.update_records("events", {"category": "1.6"}, {"event_id": eid})
        update_missing_min_credits(db=self.db)

        calc = CreditCalculator(db=self.db)
        c1 = calc.complete_and_score_subscription(self.user_id, sub1_id, role="participant")
        first_pts = int(c1["credit"])
        self.assertGreater(first_pts, 0)
        self.assertEqual(c1["delta_applied"], first_pts)

        # Attending Minigame Tuần 2 and Parent as participant adds 0 duplicate points
        c2 = calc.complete_and_score_subscription(self.user_id, sub2_id, role="participant")
        self.assertEqual(c2["credit"], 0)
        self.assertEqual(c2["delta_applied"], 0)

        c_parent = calc.complete_and_score_subscription(self.user_id, parent_id, role="participant")
        self.assertEqual(c_parent["credit"], 0)
        self.assertEqual(c_parent["delta_applied"], 0)

        # Recommendation gain for uncompleted Workshop sub-event is now 0.0 (already credited in family)
        gain_sub3, details_sub3 = calc.gain_calc_with_details(sub3_id, self.user_id, role="participant")
        self.assertEqual(gain_sub3, 0.0)
        self.assertEqual(details_sub3.get("reason"), "already_credited_in_parent_event_group")

        # Also test batch `finalize_completed_subscriptions` on sub3_id -> awards 0 duplicate credit
        self.db.insert_record(
            "event_subscription",
            {
                "user_id": self.user_id,
                "event_id": sub3_id,
                "role": "participant",
                "status": "done",
                "credit": None,
            },
        )
        fin = calc.finalize_completed_subscriptions(user_id=self.user_id)
        self.assertEqual(len(fin), 1)
        self.assertEqual(fin[0]["credit"], 0)

        u_row = self.db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (self.user_id,), table="users")
        assert u_row is not None
        self.assertEqual(u_row["credits"][0], first_pts)

    def test_semester_boundaries_reschedule_update_and_orphan_subevents(self) -> None:
        from database.drl_db_manager import infer_semester_label
        from src.extraction.heuristics import extract_verbatim_keywords

        # 1. Exact HCMUS semester boundaries:
        # HK1: Sep 16 - Dec 31 | HK2: Jan 1 - May 15 | HK3: May 16 - Sep 15
        self.assertEqual(infer_semester_label("2026-09-15T10:00:00+07:00"), "HK3, 25-26")
        self.assertEqual(infer_semester_label("2026-09-16T08:00:00+07:00"), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2026-12-31T23:59:00+07:00"), "HK1, 26-27")
        self.assertEqual(infer_semester_label("2026-01-01T08:00:00+07:00"), "HK2, 25-26")
        self.assertEqual(infer_semester_label("2026-05-15T17:00:00+07:00"), "HK2, 25-26")
        self.assertEqual(infer_semester_label("2026-05-16T08:00:00+07:00"), "HK3, 25-26")
        self.assertEqual(infer_semester_label("2026-08-20T08:00:00+07:00"), "HK3, 25-26")

        # 2. Verbatim keywords: line-wrap resilience, stopword/URL rejection, and domain backfill
        sample_txt = (
            "Kỷ niệm 26/03/1931 - 26/03/2026: Hội thảo Trí tuệ\nnhân tạo và Khởi nghiệp dành cho sinh viên 5 tốt, "
            "cộng điểm rèn luyện. Đăng ký ngay: https://forms.gle/xyz"
        )
        kws = extract_verbatim_keywords(
            sample_txt,
            existing=["Trí tuệ nhân tạo", "thông báo", "https://forms.gle/xyz", "26/03/2026"],
        )
        self.assertIn("Trí tuệ nhân tạo", kws)
        self.assertIn("điểm rèn luyện", [k.lower() for k in kws])
        self.assertNotIn("thông báo", [k.lower() for k in kws])

        # 3. Per-(key, model) 429 rotation: single key hitting 429 on primary model still succeeds on fallback model!
        model_calls: List[str] = []

        def fake_per_model_http(
            url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: float
        ) -> Tuple[int, Dict[str, str], str]:
            model_calls.append(url)
            if "gemini-bad-model" in url:
                return 404, {}, '{"error": "not found"}'
            if "gemini-2.5-flash-lite" in url:
                return 429, {"retry-after": "120"}, '{"error": "model quota"}'
            rows = [
                {
                    "source_id": "s_rot",
                    "classification": "new_or_active_event",
                    "reason": "ok",
                    "title": "Hội thảo Khởi nghiệp 2026",
                    "description": "Buổi hội thảo chia sẻ khởi nghiệp cho sinh viên.",
                    "keywords": ["hội thảo", "khởi nghiệp"],
                    "is_online": False,
                    "event_start_datetime": "2026-05-10T08:00:00+07:00",
                    "event_end_datetime": "2026-05-10T11:30:00+07:00",
                    "location": "Hội trường I",
                    "fee": "Miễn phí",
                    "target_audience": ["sinh viên"],
                    "topic": ["khởi nghiệp"],
                    "format": ["seminar", "offline"],
                    "award": "Điểm rèn luyện",
                    "organizer": "Đoàn Trường",
                    "registration_url": "https://forms.gle/startup26",
                }
            ]
            return 200, {}, json.dumps(
                {"candidates": [{"content": {"parts": [{"text": json.dumps(rows, ensure_ascii=False)}]}}]},
                ensure_ascii=False,
            )

        single_key_ext = DirectLLMExtractor(
            key_pool=GeminiKeyPool(keys=["only_key_1"]),
            gemini_model="gemini-bad-model",
            groq_api_key="",
            vertex_tuned_endpoint="",
            http_post=fake_per_model_http,
        )
        draft_rot = single_key_ext.extract_batch(
            [
                RawIngestionItem(
                    source_type="facebook",
                    source_id="s_rot",
                    source_name="Đoàn Trường",
                    content="Hội thảo khởi nghiệp ngày 10/05/2026 tại Hội trường I. Link: https://forms.gle/startup26",
                    published_at=datetime(2026, 5, 1, 9, 0, tzinfo=UTC7),
                )
            ]
        )[0]
        self.assertEqual(draft_rot.extraction_method, "gemini")
        self.assertEqual(len(model_calls), 3)  # 404 bad-model -> 429 flash-lite -> 200 flash!

        # 4. End-to-end reschedule across semester boundary (May 10 HK2 -> May 20 HK3) + orphan sub-event relink
        pipeline = ExtractionPipeline(
            db=self.db,
            llm_extractor=DirectLLMExtractor(key_pool=GeminiKeyPool(keys=[]), groq_api_key="", vertex_tuned_endpoint=""),
            geocoder=EventGeocoder(cache_path=None, enable_network_geocoding=False),
            enable_qr_scan=False,
        )
        # Sub-event arrives BEFORE overarching parent contest (Roman numeral Vòng I + historical trivia date ignored)
        orphan_sub = pipeline.extract_email(
            subject="Cuộc thi Học thuật Hóa học Xanh 2026 - Vòng I: Sơ khảo",
            sender="hoahoc@hcmus.edu.vn",
            content=(
                "Chào mừng kỷ niệm 26/03/1931, phát động Cuộc thi Học thuật Hóa học Xanh 2026 - Vòng I: Sơ khảo.\n"
                "Thời gian: 08h00 - 11h00 ngày 10/05/2026 tại Hội trường I.\n"
                "Link đăng ký: https://forms.gle/greenchem_r1"
            ),
            received_at="2026-05-01T09:00:00+07:00",
        )
        self.assertEqual(orphan_sub.action, "created")
        sub_id = orphan_sub.event_id
        assert sub_id is not None
        sub_row = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (sub_id,), table="events")
        assert sub_row is not None
        self.assertNotIn("semester", sub_row)
        self.assertEqual(sub_row["event_start_datetime"], "2026-05-10T08:00:00+07:00")
        from database.drl_db_manager import infer_event_semester
        self.assertEqual(infer_event_semester(sub_row, program="de_an"), "HK2, 25-26")

        # Subscribe a de_an user so we verify reschedule also updates event_subscription.semester
        self.db.insert_record(
            "users",
            {"user_id": "u_resched", "username": "u_resched", "program": "de_an"},
            or_replace=True,
            raise_on_error=True,
        )
        self.db.insert_record(
            "event_subscription",
            {"user_id": "u_resched", "event_id": int(sub_id), "role": "participant", "status": "registered"},
            or_replace=True,
            raise_on_error=True,
        )
        sub_before = self.db.fetch_one(
            "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u_resched", int(sub_id)),
        )
        assert sub_before is not None
        self.assertEqual(sub_before["semester"], "HK2, 25-26")

        # Parent contest arrives AFTER Vòng I -> automatically relinks Vòng I's parent_event_id!
        parent_ev = pipeline.extract_email(
            subject="Cuộc thi Học thuật Hóa học Xanh 2026",
            sender="hoahoc@hcmus.edu.vn",
            content=(
                "Khoa Hóa học tổ chức Cuộc thi Học thuật Hóa học Xanh 2026.\n"
                "Thời gian: từ ngày 05/05/2026 đến ngày 30/05/2026 tại Cơ sở 1.\n"
                "Link đăng ký: https://forms.gle/greenchem_main"
            ),
            received_at="2026-05-02T09:00:00+07:00",
        )
        self.assertEqual(parent_ev.action, "created")
        sub_after_parent = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (sub_id,), table="events")
        assert sub_after_parent is not None
        self.assertEqual(sub_after_parent["parent_event_id"], parent_ev.event_id)

        # Reschedule Vòng I from 10/05/2026 (HK2) to 14h00 ngày 20/05/2026 (HK3) without end time -> clears stale end time & updates subscription semester!
        resched = pipeline.extract_email(
            subject="[CẬP NHẬT THỜI GIAN] Cuộc thi Học thuật Hóa học Xanh 2026 - Vòng I: Sơ khảo",
            sender="hoahoc@hcmus.edu.vn",
            content=(
                "BTC thông báo đổi ngày và giờ tổ chức Cuộc thi Học thuật Hóa học Xanh 2026 - Vòng I: Sơ khảo:\n"
                "Thời gian mới: 14h00 ngày 20/05/2026 tại Hội trường I."
            ),
            received_at="2026-05-08T10:00:00+07:00",
        )
        self.assertEqual(resched.action, "updated")
        self.assertEqual(resched.event_id, sub_id)
        sub_resched = self.db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (sub_id,), table="events")
        assert sub_resched is not None
        self.assertEqual(sub_resched["event_start_datetime"], "2026-05-20T14:00:00+07:00")
        self.assertIsNone(sub_resched["event_end_datetime"])
        self.assertEqual(infer_event_semester(sub_resched, program="de_an"), "HK3, 25-26")
        sub_after = self.db.fetch_one(
            "SELECT semester FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            ("u_resched", int(sub_id)),
        )
        assert sub_after is not None
        self.assertEqual(sub_after["semester"], "HK3, 25-26")


class TestScraperUrlAndRelayHelpers(unittest.TestCase):
    """Verify `[ING]` URL classification, `/posts/` preference, and Photo/Reel Relay extraction."""

    def test_reels_and_photos_recognition_and_relay_extraction(self) -> None:
        from scraper.fb_scraper import (
            _extract_media_or_reel_nodes,
            _extract_post_id_from_url,
            _find_parent_or_shared_urls,
            _find_post_permalink,
            is_facebook_post_url,
        )

        self.assertTrue(is_facebook_post_url("https://www.facebook.com/reel/1132983336019217"))
        self.assertTrue(is_facebook_post_url("https://www.facebook.com/reels/1132983336019217"))
        self.assertEqual(_extract_post_id_from_url("https://www.facebook.com/reels/1132983336019217"), "1132983336019217")

        # Prefer canonical /posts/ URL over /photos/ URL inside Story metadata
        nested_meta = {
            "attachment": {"url": "https://www.facebook.com/clb/photos/999999"},
            "timestamp": {"url": "https://www.facebook.com/clb/posts/pfbid02SC2BzZceiZ5AQFKk3bg7DpyREiTd"},
        }
        self.assertEqual(
            _find_post_permalink(nested_meta),
            "https://www.facebook.com/clb/posts/pfbid02SC2BzZceiZ5AQFKk3bg7DpyREiTd",
        )

        # Extract full caption from Reel Relay JSON while ignoring adjacent lasso_blue_feed reels
        reel_payload = {
            "data": {
                "video": {
                    "id": "1132983336019217",
                    "creation_story": {
                        "post_id": "1159403673259717",
                        "creation_time": 1764500000,
                        "message": {"text": "FULL REEL CAPTION " * 20},
                        "short_form_video_context": {
                            "video": {"owner": {"id": "100075702867446", "name": "CLB Tình Nguyện"}}
                        },
                    },
                },
                "lasso_blue_feed": {
                    "edges": [{"node": {"message": {"text": "UNRELATED RECOMMENDED REEL"}}}]
                },
            }
        }
        collected: Dict[str, Dict[str, Any]] = {}
        _extract_media_or_reel_nodes(
            reel_payload,
            "https://www.facebook.com/reels/1132983336019217",
            {"1132983336019217"},
            collected,
        )
        self.assertIn("1132983336019217", collected)
        self.assertIn("FULL REEL CAPTION", collected["1132983336019217"]["content"])
        self.assertNotIn("UNRELATED", collected["1132983336019217"]["content"])

        # Filter out adjacent album photo parent_post_urls when expected_ids is specified
        album_gql = [
            {
                "__typename": "Photo",
                "id": "111",
                "container_story": {"url": "https://www.facebook.com/clb/posts/pfbid0TargetPostUrl123456"},
            },
            {
                "__typename": "Photo",
                "id": "222",
                "container_story": {"url": "https://www.facebook.com/clb/posts/pfbid0AdjacentWrongPost9999"},
            },
        ]
        parents: List[str] = []
        shares: List[str] = []
        _find_parent_or_shared_urls(album_gql, parents, shares, expected_ids={"111"})
        self.assertEqual(parents, ["https://www.facebook.com/clb/posts/pfbid0TargetPostUrl123456"])


if __name__ == "__main__":
    unittest.main()
