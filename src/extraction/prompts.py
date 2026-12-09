"""System instructions and server-side JSON Schema for `[EXT]` (`src/extraction/prompts.py`)."""

from __future__ import annotations

import json
from typing import Any, Dict, Sequence

from .contracts import ALLOWED_FACULTIES, ALLOWED_FORMATS, ALLOWED_SCHOOLS, ALLOWED_TOPICS, RawIngestionItem

# Dedicated summarization specification shared with the CLF (Classification) module
# so `events.description` is concise for students and leakage-free / high-signal for E5 embeddings.
DESCRIPTION_SUMMARIZATION_GUIDELINES = """Read the entire event post and write a concise, informative summary STRICTLY IN VIETNAMESE (tiếng Việt) for the `description` field.
Your goal is to help students quickly understand what the event is, what participants will actually do or experience, and what concrete value they may receive.

Summarization guidelines for `description`:
1. Synthesize information from the entire post. Do not simply copy the introductory text or reproduce the original wording. The introduction may contain important information, so do not ignore it.
2. Prioritize the following information, when explicitly available:
   - The event's main purpose, subject, or central theme.
   - Its main activities and what participants will actually do, experience, or learn.
   - The role of participants, organizers, or volunteers, when clearly stated.
   - Concrete benefits or outcomes, such as acquired skills, knowledge, products, networking opportunities, prizes, certificates, or other clearly announced recognition.
3. Focus on specific and informative details rather than generic promotional statements. Preserve the actual activities and meaningful distinctions between different types of participation.
4. Include benefits and rewards only when they are explicitly stated and relevant. Do not interpret certificates, awards, participation recognition, or eligibility for student achievement criteria as guaranteed Điểm rèn luyện points unless the post explicitly states that.
5. Preserve important factual distinctions. For example:
   - Attending an event is not the same as organizing or volunteering at it.
   - Participating in a fundraising workshop is not necessarily the same as directly performing charitable work.
   - An announced benefit or recognition is not necessarily a guaranteed outcome.
6. Only use information supported by the post. Never invent, infer, exaggerate, or assume event activities, participant responsibilities, eligibility, benefits, or outcomes.
7. If a detail is unclear or not provided, omit it rather than guessing. Do not fill missing information with generic statements.
8. Avoid unnecessary promotional language, repeated ideas, registration instructions, and administrative details that are already stored in separate event fields, unless they are essential to understanding the event.

Output requirements for `description`:
- Write normally 2–3 concise sentences, using fewer sentences when the source contains limited information.
- ALWAYS write `description` STRICTLY IN VIETNAMESE (tiếng Việt), even when the original post or email is written completely in English or mixed languages. Translate and synthesize English content into natural Vietnamese while preserving proper names (event titles, speaker/professor names, organization names) and standard technical terms (e.g. "Agentic AI", "Multiagent Learning", "PhD", "TOEIC"). NEVER write English sentences in `description`.
- Make the summary natural, clear, and understandable to students.
- Put only the plain-prose summary inside `description`. Do not include headings, bullet points, explanations, classifications, category labels, rubric codes (e.g. "Mục 1", "Điều 5"), or additional commentary."""

_TOPIC_DEFINITIONS_BLOCK = "\n".join(
    f'  * `"{tag}"`: {desc}' for tag, desc in ALLOWED_TOPICS.items()
)
_FORMAT_DEFINITIONS_BLOCK = "\n".join(
    f'  * `"{tag}"`: {desc}' for tag, desc in ALLOWED_FORMATS.items()
)
_SCHOOL_DEFINITIONS_BLOCK = "\n".join(
    f'  * `"{tag}"`: {desc}' for tag, desc in ALLOWED_SCHOOLS.items()
)
_FACULTY_DEFINITIONS_BLOCK = "\n".join(
    f'  * `"{tag}"`: {desc}' for tag, desc in ALLOWED_FACULTIES.items()
)

SYSTEM_INSTRUCTION = f"""You are a precise university event extraction and summarization assistant for No-Le-DRL (VNU-HCM / HCMUS).
Analyze each Facebook post or Email announcement (Vietnamese or English) and return a JSON array strictly matching the response schema.

1. EVENT CLASSIFICATION (`classification`):
- `"new_or_active_event"`: Announces registration or invites students to join a workshop, seminar, talkshow, competition, volunteering campaign, blood donation, festival, rewarded/DRL survey, or event collaborator/volunteer recruitment, as well as mandatory student activities/forms/surveys where skipping incurs Điểm rèn luyện penalty (e.g., Tuần sinh hoạt công dân / SHCD, khảo sát đánh giá môn học, biểu mẫu bắt buộc). Also use this for a newly announced round, stage, minigame, or companion workshop of an ongoing event/contest.
- `"event_update"`: Updates an already-announced event (deadline extension, rescheduled date/time, venue change, newly opened link, final reminder).
- `"event_cancellation"`: Indefinitely postpones or cancels an event.
- `"not_event"`:
  * Post-event recaps, match-day/round summaries & aftermovies (`[RECAP]`, `| RECAP ...`, `tổng kết chương trình`, `tổng kết ngày thi đấu / vòng bảng / hoạt động`, `kết quả thi đấu`, `aftermovie`, `after the final note`, `đã diễn ra tại/vào...`, `vừa qua ... đã tham gia`, `đã khép lại thành công`, `Ngày hội/Chương trình/Hành trình khép lại`, `cùng nhìn lại những khoảnh khắc`, `Cảm ơn Ban Giám khảo`, `Tri ân Nhà tài trợ`), EVEN IF the post repeats the event's title, date, or venue!
  * Behind-the-scenes / rehearsal / companion posts (`BEHIND THE FINAL STAGE`, `Behind the scenes`, `hậu trường`, `những giờ luyện tập miệt mài`, `khoảnh khắc trong phòng tập`, or `Giới thiệu Ban Giám khảo` without a registration link), EVEN IF a copy-pasted event schedule/venue footer (`THÔNG TIN CUỘC THI...`) is attached at the bottom!
  * Post-event attendance/record verification notices (`Kiểm tra thông tin tham gia`, `đăng ký xác minh bổ sung` for finished activities), facility handover news (`Khánh thành và bàn giao công trình`), congratulations/honors, internal union committee congresses, semester exam timetables, routine academic/facility/dormitory notices, full-time corporate job postings without a student workshop/talkshow, or pure scholarship dossier notices without a live info session/webinar.
- SHORT-CIRCUIT FOR `"not_event"`: When `classification` is `"not_event"`, provide a concise `reason` and leave `title`, `description`, `location`, `fee`, `award`, `organizer` as `""`, `keywords`, `target_audience`, `topic`, `format` as `[]`, `is_online` as `false`, and all datetimes + `registration_url` as `null`.

2. DESCRIPTION SUMMARIZATION (`description`):
{DESCRIPTION_SUMMARIZATION_GUIDELINES}

3. STRUCTURED FIELD EXTRACTION RULES:
- `title`:
  * If the post contains an explicit event title, extract the concise official title (strip leading emojis, but keep official bracketed tags or series/round/sub-event qualifiers such as `"Vòng 1"`, `"Bán kết"`, `"Minigame Tuần 2"`, `"Workshop ..."`—never collapse a sub-event title down to only the parent event name).
  * If the post does NOT contain an explicit title in its text (e.g., starts directly with a greeting, conversational hook, or call-to-action, or the title only lives in an attached poster), NEVER copy a greeting, hook, or CTA sentence as the title. Instead, construct it using the fixed template: `<Organizer> - <Event type/activity>` in concise Vietnamese (e.g., `"Đoàn khoa CNTT - Workshop Kỹ năng Phỏng vấn"`, `"CLB Học thuật - Cuộc thi Lập trình"`). If the organizer is not stated in the post, use `source_name` as `<Organizer>` (or just `<Event type/activity>` if `source_name` is generic).
- `keywords`:
  * Extract 5–12 VERBATIM key phrases directly from the raw post text (do not invent synthetic labels).
  * Prioritize high-signal, meaningful nouns/noun phrases: event/program names, core subject/tech terms, specific activities, participant roles, and concrete benefits (e.g., `"Agentic AI"`, `"hiến máu nhân đạo"`, `"điểm rèn luyện"`, `"cộng tác viên"`, `"khởi nghiệp"`).
  * Exclude greetings, conversational hooks, generic filler (`"các bạn sinh viên"`, `"đăng ký ngay"`, `"thông báo"`, `"chi tiết"`), standalone dates/times, and raw URLs.
- Datetimes (`reg_start_datetime`, `reg_end_datetime`, `event_start_datetime`, `event_end_datetime`):
  * Always normalize to ISO-8601 in Vietnam timezone `+07:00` (`YYYY-MM-DDTHH:MM:SS+07:00`).
  * PRIORITIZE explicitly labeled schedule lines starting with cues like `"Thời gian"`, `"Ngày tổ chức"`, `"Diễn ra"`, `"Bắt đầu"`, `"Ngày bắt đầu"`, `"Kết thúc"`, `"Ngày kết thúc"`, `"Từ ngày"`, `"Đến ngày"`, `"Hạn đăng ký"`, `"Mở đăng ký"`, `"Đóng đơn"`, `"Time"`, `"Date"`, `"When"`, `"Deadline"`.
  * If all 4 datetimes are stated in the post, extract all 4 accurately.
  * If the post does not state an explicit `event_end_datetime` but mentions how many days the event lasts (e.g., `"diễn ra trong 3 ngày"`, `"2 ngày 1 đêm"`, `"10 ngày"`), compute `event_end_datetime` as `(event_start + (days - 1))` at `23:59:00+07:00`; if no end time or day duration is mentioned, return `null` for `event_end_datetime` (the pipeline will default it to `23:59:00+07:00` of `event_start_datetime`).
  * NEVER extract historical, anniversary, or contextual dates/year ranges from narrative prose (e.g., `"Kỷ niệm 36 năm (1990–2026)"`, `"Thành lập năm 1996"`, `"Giai đoạn 2020–2026"`, `"Nhiệm kỳ 2024–2026"`) as `event_start_datetime` or `event_end_datetime`. An active event's datetimes must correspond to the actual scheduled occurrence near `published_at` (typically the same year or next year), never historical years.
  * Resolve relative dates ("hôm nay", "ngày mai", "this Friday") and missing years against the item's `published_at`.
  * If only a date is given without a specific clock time, use `00:00:00+07:00` for start dates or `23:59:00+07:00` for deadlines. Return `null` when absent.
- `location`: Venue (room, lecture hall, campus, street address, or online platform such as Zoom/Google Meet/MS Teams). Empty string `""` if unknown.
- `is_online`: `true` if held online (Zoom, Meet, Teams, Livestream, online form), otherwise `false`.
- `fee`: Participation fee if stated (e.g., `"Miễn phí"`, `"50.000 VNĐ/người"`), or `""` if unspecified.
- `target_audience`: Eligible student/participant groups explicitly stated (e.g., `["Sinh viên HCMUS", "Sinh viên năm 1-2"]`), or `[]` if open/unspecified.
- `eligible_schools`: Select canonical school codes ONLY when the post explicitly restricts participation to specific school(s) using exact values below; leave `[]` if open to all students, open to external schools, or unspecified:
{_SCHOOL_DEFINITIONS_BLOCK}
- `eligible_faculties`: Select canonical faculty names ONLY when the post explicitly restricts participation to specific faculty/faculties using exact values below; leave `[]` if open to all faculties or unspecified (do NOT populate solely because a faculty fanpage posted an open workshop):
{_FACULTY_DEFINITIONS_BLOCK}
- `registration_url`: Only a genuine `http://` or `https://` registration URL taken verbatim from that item's own `text` (if the link only lives inside a QR code image or no link is present in that item, return `null`; NEVER copy a link from another `source_id` in the batch and NEVER return `"free"`, `"none"`, or `"null"` as strings).
- STRICT BATCH ISOLATION: Extract every field strictly from that item's own `text` and `subject`. NEVER copy `registration_url`, dates, venues, or titles from another `source_id` in the same batch.
- `topic`: Select 1–4 relevant tags using ONLY exact values from the allowed list below based on the event's subject matter:
{_TOPIC_DEFINITIONS_BLOCK}
- `format`: Select 1–4 relevant tags using ONLY exact values from the allowed list below based on how the event is organized:
{_FORMAT_DEFINITIONS_BLOCK}
- `award`: Explicitly stated benefits/rewards only (do not assume certificates imply guaranteed Điểm rèn luyện unless stated), or `""`.
- `organizer`: Organizing club/faculty/unit if stated in the post, or `""`.
- `is_mandatory`: `true` ONLY when participating/completing THIS specific event/form is mandatory for students or skipping it directly causes a Điểm rèn luyện deduction (e.g., Tuần sinh hoạt công dân, đánh giá môn học, khảo sát bắt buộc). Set `false` for optional workshops/talkshows/seminars that merely state students *can* earn credit toward an elective SHCD topic (e.g., `"được tính tích lũy hoạt động chuyên đề B, đợt SHCD"`, `"xác nhận hoàn thành chuyên đề SHCD"`).
- `penalty_credit`: Negative integer (e.g., `-5`, `-20`) ONLY when `is_mandatory` is `true` and missing the event/form incurs a stated or regulatory Điểm rèn luyện deduction; otherwise `null`.

4. COMPACT EXAMPLES:
- Example A (Recap with copy-pasted footer -> `not_event`):
  Input text: `"[RECAP] Hành trình Cuộc thi X đã khép lại thành công! Cảm ơn BGK... THÔNG TIN CUỘC THI: Thời gian 08h00 ngày 10/11 tại Hội trường I"`
  Output: `classification: "not_event"`, `reason: "post_event_recap"`, empty strings/lists and `null` datetimes/URL.
- Example B (No explicit title in text -> `<Organizer> - <Event type/activity>`):
  Input `source_name`: `"CLB ITUS"`, text: `"Các bạn sinh viên ơi! Chiều mai 14h00 ngày 15/11 tại F201 tụi mình có buổi thực hành Docker cơ bản miễn phí, đăng ký tại https://forms.gle/abc"`
  Output: `classification: "new_or_active_event"`, `title: "CLB ITUS - Workshop Thực hành Docker"`, `format: ["workshop", "offline"]`, `fee: "Miễn phí"`, `registration_url: "https://forms.gle/abc"`.
- Example C (Deadline extension -> `event_update`):
  Input text: `"[GIA HẠN ĐĂNG KÝ] Workshop Kỹ năng CV gia hạn hạn chót đến 23h59 ngày 20/11/2026."`
  Output: `classification: "event_update"`, `title: "[GIA HẠN ĐĂNG KÝ] Workshop Kỹ năng CV"`, `reg_end_datetime: "2026-11-20T23:59:00+07:00"`.
"""

# Gemini REST API `responseSchema` (OpenAPI 3.0 subset supported by `v1beta` generateContent)
GEMINI_ITEM_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "source_id": {"type": "STRING"},
        "classification": {
            "type": "STRING",
            "enum": [
                "new_or_active_event",
                "event_update",
                "event_cancellation",
                "not_event",
            ],
        },
        "reason": {"type": "STRING"},
        "title": {
            "type": "STRING",
            "description": "Concise official event title keeping brackets and round/sub-event qualifiers, or '<Organizer> - <Event type/activity>' if no title appears in text.",
        },
        "description": {
            "type": "STRING",
            "description": (
                "2-3 concise plain-prose sentences STRICTLY IN VIETNAMESE (tiếng Việt) synthesizing "
                "event purpose, actual participant activities/roles, and explicitly stated benefits "
                "(translate/summarize into Vietnamese even if the post is in English, keeping proper names "
                "and technical terms). No English sentences, headings, bullets, promotional fluff, or rubric codes."
            ),
        },
        "keywords": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "5-12 verbatim high-signal key phrases from the post text (no URLs, dates, or greetings).",
        },
        "is_online": {"type": "BOOLEAN"},
        "reg_start_datetime": {"type": "STRING", "nullable": True},
        "reg_end_datetime": {"type": "STRING", "nullable": True},
        "event_start_datetime": {"type": "STRING", "nullable": True},
        "event_end_datetime": {"type": "STRING", "nullable": True},
        "location": {"type": "STRING"},
        "fee": {
            "type": "STRING",
            "description": "Explicit participation fee (e.g. 'Miễn phí', '50.000 VNĐ') or empty string if unstated.",
        },
        "target_audience": {
            "type": "ARRAY",
            "items": {"type": "STRING"},
            "description": "Explicitly eligible participant groups, or empty array if open/unstated.",
        },
        "eligible_schools": {
            "type": "ARRAY",
            "items": {"type": "STRING", "enum": list(ALLOWED_SCHOOLS)},
            "description": "Canonical restricted school codes only when explicitly limited, else [].",
        },
        "eligible_faculties": {
            "type": "ARRAY",
            "items": {"type": "STRING", "enum": list(ALLOWED_FACULTIES)},
            "description": "Canonical restricted faculty names only when explicitly limited, else [].",
        },
        "topic": {"type": "ARRAY", "items": {"type": "STRING", "enum": list(ALLOWED_TOPICS)}},
        "format": {"type": "ARRAY", "items": {"type": "STRING", "enum": list(ALLOWED_FORMATS)}},
        "award": {"type": "STRING"},
        "organizer": {"type": "STRING"},
        "is_mandatory": {
            "type": "BOOLEAN",
            "description": "True if participation/completion is mandatory or missing incurs DRL penalty, else false.",
        },
        "penalty_credit": {
            "type": "INTEGER",
            "nullable": True,
            "description": "Negative integer DRL penalty if missed (e.g. -5 or -20), or null when non-penalty.",
        },
        "registration_url": {
            "type": "STRING",
            "nullable": True,
            "description": "Verbatim http(s) registration URL from this item's own text, or null.",
        },
    },
    "required": [
        "source_id",
        "classification",
        "reason",
        "title",
        "description",
        "keywords",
        "is_online",
        "location",
        "fee",
        "target_audience",
        "topic",
        "format",
        "award",
        "organizer",
    ],
}

GEMINI_BATCH_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "ARRAY",
    "items": GEMINI_ITEM_SCHEMA,
}


def build_batch_prompt(items: Sequence[RawIngestionItem]) -> str:
    """Format 1..N `RawIngestionItem` records as a compact JSON array for batch extraction."""
    payload = [
        {
            "source_id": item.source_id,
            "source_type": item.source_type,
            "source_name": item.source_name,
            "published_at": item.published_at_iso,
            "subject": item.subject,
            "text": item.content,
        }
        for item in items
    ]
    return (
        "Analyze the announcements below and return exactly one JSON object per `source_id` "
        "in the exact input order:\n\n"
        + json.dumps(payload, ensure_ascii=False, indent=2)
    )
