"""Deterministic field sanitizer & offline heuristic extractor (`src/extraction/heuristics.py`).

Serves two roles:
1. Post-LLM Sanitizer (`sanitize_and_enrich_draft`): enforces `+07:00` ISO-8601 timestamps,
   chronological sanity, clean `registration_url` unwrapping (`None` instead of `'free'`/`'null'`),
   and missing field backfilling from raw text.
2. Offline Fallback (`heuristic_extract_item`): extracts structured event drafts with zero
   cloud API calls when LLM keys are absent or temporarily unreachable.
"""

from __future__ import annotations

from datetime import datetime, timedelta
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
import unicodedata
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

from database import to_iso_utc7

from .contracts import (
    ALLOWED_FORMATS,
    ALLOWED_TOPICS,
    UTC7,
    EventClassification,
    ExtractedEventDraft,
    ExtractionMethod,
    RawIngestionItem,
    coerce_utc7_datetime,
)
from .eligibility import (
    infer_eligibility_from_audience,
    normalize_faculty_token,
    normalize_school_token,
)
from .prefilter import normalize_vi_ascii, reason_about_post
from .url_safety import validate_external_url

# ---------------------------------------------------------------------------
# URL Cleaning & Registration Link Extraction
# ---------------------------------------------------------------------------
PLACEHOLDER_URL_VALUES = frozenset(
    {
        "",
        "free",
        "null",
        "none",
        "n/a",
        "na",
        "tba",
        "tbd",
        "qr",
        "quét mã qr",
        "quet ma qr",
        "không cần đăng ký",
        "khong can dang ky",
    }
)

TRACKING_QUERY_KEYS = frozenset(
    {"fbclid", "__cft__", "__tn__", "utm_source", "utm_medium", "utm_campaign", "mibextid"}
)

RAW_URL_RE = re.compile(r"https?://[^\s<>()\"'\]\[]+", re.IGNORECASE)

PREFERRED_REG_HOST_HINTS: Tuple[str, ...] = (
    "forms.gle",
    "docs.google.com/forms",
    "forms.office.com",
    "azota.vn",
    "myaloha.vn",
    "bit.ly",
    "tinyurl",
    "linktr.ee",
    "scan.page",
    "quickom",
    "eventbrite",
    "lu.ma",
)

NON_REGISTRATION_FB_PATH_RE = re.compile(
    r"^/(?:[^/]+/)?(?:posts|photos|videos|reels?|permalink\.php|story\.php|hashtag)/?",
    re.IGNORECASE,
)


def clean_registration_url(raw_url: Any, _depth: int = 0) -> Optional[str]:
    """Unwrap Facebook redirect links, strip tracking params, and enforce Tier-1 URL safety."""
    if raw_url is None or _depth > 2:
        return None
    text = str(raw_url).strip().rstrip(".,;:!?)>\"'")
    if text.lower() in PLACEHOLDER_URL_VALUES:
        return None
    if not text.startswith(("http://", "https://")):
        return None

    parsed = urlparse(text)
    host = (parsed.netloc or "").lower()

    # Unwrap https://l.facebook.com/l.php?u=...
    if host in ("l.facebook.com", "lm.facebook.com") and parsed.path.startswith("/l.php"):
        qs = parse_qs(parsed.query)
        inner = qs.get("u", [None])[0]
        if inner:
            return clean_registration_url(unquote(inner), _depth=_depth + 1)

    # Strip tracking query parameters while keeping functional ones (e.g. Google Form viewform)
    if parsed.query:
        raw_pairs = parse_qs(parsed.query, keep_blank_values=True)
        filtered = {
            k: v
            for k, v in raw_pairs.items()
            if k.lower() not in TRACKING_QUERY_KEYS and not k.lower().startswith("__cft__")
        }
        new_query = urlencode(filtered, doseq=True)
        parsed = parsed._replace(query=new_query)

    cleaned = urlunparse(parsed).strip()
    if not cleaned.startswith(("http://", "https://")):
        return None
    safety = validate_external_url(cleaned, check_dangerous_ext=True)
    return safety.normalized_url if safety.is_safe else None


def find_registration_url_in_text(text: str, self_post_url: Optional[str] = None) -> Optional[str]:
    """Find the best candidate registration URL directly inside post/email text."""
    if not text:
        return None

    candidates: List[str] = []
    for match in RAW_URL_RE.finditer(text):
        cleaned = clean_registration_url(match.group(0))
        if not cleaned:
            continue
        if self_post_url and cleaned.rstrip("/") == clean_registration_url(self_post_url or ""):
            continue
        parsed = urlparse(cleaned)
        host = (parsed.netloc or "").lower()
        if "facebook.com" in host or "fb.com" in host:
            if NON_REGISTRATION_FB_PATH_RE.search(parsed.path or "") or parsed.path.strip("/") in ("",):
                continue
        candidates.append(cleaned)

    if not candidates:
        return None

    for url in candidates:
        low = url.lower()
        if any(hint in low for hint in PREFERRED_REG_HOST_HINTS):
            return url
    return candidates[0]


# ---------------------------------------------------------------------------
# Vietnamese Date/Time Parsing & Chronological Sanity
# ---------------------------------------------------------------------------
DATE_DMY_RE = re.compile(
    r"\b(\d{1,2})[/\-\.](\d{1,2})(?:[/\-\.](\d{2,4}))?\b"
)
TIME_HM_RE = re.compile(
    r"\b(\d{1,2})\s*(?:h|g|:)\s*(\d{2})?(?:\s*(am|pm|sáng|chiều|tối))?\b",
    re.IGNORECASE,
)
TIME_RANGE_RE = re.compile(
    r"\b(\d{1,2})\s*(?:h|g|:)\s*(\d{2})?\s*(?:-|–|đến|tới|to)\s*(\d{1,2})\s*(?:h|g|:)\s*(\d{2})?\b",
    re.IGNORECASE,
)

REG_START_LINE_RE = re.compile(
    r"(?:thời\s*gian\s*mở\s*đơn|mở\s*(?:cổng\s*)?đăng\s*ký|bắt\s*đầu\s*đăng\s*ký|mở\s*đơn)\s*[:\-–]?\s*([^\n]+)",
    re.IGNORECASE,
)
REG_LINE_CUE_RE = re.compile(
    r"(?:hạn\s*(?:chót\s*)?đăng\s*ký|đóng\s*đơn|thời\s*gian\s*đăng\s*ký|kết\s*thúc\s*đăng\s*ký|deadline\s*(?:đăng\s*ký)?)\s*[:\-–]?\s*([^\n]+)",
    re.IGNORECASE,
)
EVENT_START_LINE_RE = re.compile(
    r"(?:(?:thời\s*gian|ngày)\s*bắt\s*đầu(?:\s*(?:sự\s*kiện|chương\s*trình|diễn\s*ra))?|(?<![a-zà-ỹ])bắt\s*đầu(?:\s*(?:sự\s*kiện|chương\s*trình|diễn\s*ra|từ))?|khai\s*mạc|từ\s*ngày)\s*[:\-–]?\s*([^\n]+)",
    re.IGNORECASE,
)
EVENT_END_LINE_RE = re.compile(
    r"(?:(?:thời\s*gian|ngày)\s*kết\s*thúc(?:\s*(?:sự\s*kiện|chương\s*trình))?|(?<![a-zà-ỹ])kết\s*thúc(?:\s*(?:sự\s*kiện|chương\s*trình|vào))?|bế\s*mạc|đến\s*ngày)\s*[:\-–]?\s*([^\n]+)",
    re.IGNORECASE,
)
EVENT_TIME_LINE_RE = re.compile(
    r"(?:thời\s*gian(?:\s*(?:tổ\s*chức|diễn\s*ra|chương\s*trình|sự\s*kiện))?|ngày\s*(?:tổ\s*chức|diễn\s*ra|sự\s*kiện)|diễn\s*ra(?:\s*(?:vào|lúc|từ))?|lịch\s*trình|time|date|when)\s*[:\-–]\s*([^\n]+)",
    re.IGNORECASE,
)
HISTORICAL_CONTEXT_LINE_RE = re.compile(
    r"(?:kỷ\s*niệm|kỉ\s*niệm|thành\s*lập|nhiệm\s*ký|giai\s*đoạn|lịch\s*sử|truyền\s*thống|\b19\d{2}\s*[-–]\s*20\d{2}\b)",
    re.IGNORECASE,
)
SCHEDULE_FALLBACK_LINE_RE = re.compile(
    r"(?:thời\s*gian|bắt\s*đầu|kết\s*thúc|diễn\s*ra|tổ\s*chức|vào\s*lúc|\blúc\s+\d{1,2}\s*(?:h|g|:)|\bngày\s+\d{1,2}[/\-\.]\d{1,2})",
    re.IGNORECASE,
)
LOCATION_LINE_RE = re.compile(
    r"(?:địa\s*điểm(?:\s*tổ\s*chức)?|hình\s*thức(?:\s*&\s*địa\s*điểm)?|nơi\s*diễn\s*ra|venue|location)\s*[:\-–]\s*([^\n]+)",
    re.IGNORECASE,
)
FEE_LINE_RE = re.compile(
    r"(?:lệ\s*phí|phí\s*tham\s*(?:gia|dự)|vé\s*tham\s*dự|chi\s*phí|fee)\s*[:\-–]\s*([^\n]+)",
    re.IGNORECASE,
)
AUDIENCE_LINE_RE = re.compile(
    r"(?:đối\s*tượng(?:\s*tham\s*(?:gia|dự))?)\s*[:\-–]\s*([^\n]+)",
    re.IGNORECASE,
)
AWARD_LINE_RE = re.compile(
    r"(?:quyền\s*lợi|giải\s*thưởng|cơ\s*cấu\s*giải\s*thưởng)\s*[:\-–]\s*([^\n]+)",
    re.IGNORECASE,
)


def _infer_year(day: int, month: int, ref_dt: datetime) -> int:
    year = ref_dt.year
    try:
        candidate = datetime(year, month, day, tzinfo=UTC7)
        # Handle December posts announcing January/February events next year
        if (ref_dt - candidate).days > 120:
            return year + 1
    except ValueError:
        pass
    return year


def _parse_date_time_from_snippet(
    snippet: str,
    ref_dt: datetime,
    default_hour: int = 0,
    default_minute: int = 0,
) -> Tuple[Optional[str], Optional[str]]:
    """Parse `(start_iso, end_iso)` from a labeled schedule line, skipping historical trivia years."""
    min_year = max(2015, ref_dt.year - 1)
    max_year = max(2027, ref_dt.year + 2)
    valid_dates: List[Tuple[re.Match[str], int, int, int]] = []
    for m_date in DATE_DMY_RE.finditer(snippet):
        day = int(m_date.group(1))
        month = int(m_date.group(2))
        raw_year = m_date.group(3)
        if raw_year:
            year = int(raw_year)
            if year < 100:
                year += 2000 if year <= 40 else 1900
        else:
            year = _infer_year(day, month, ref_dt)

        if not (min_year <= year <= max_year and 1 <= month <= 12 and 1 <= day <= 31):
            continue
        valid_dates.append((m_date, year, month, day))

    if not valid_dates:
        return None, None

    # Multi-day date range on the same line (e.g., "10/12/2026 - 12/12/2026")
    if len(valid_dates) >= 2:
        m1, y1, mo1, d1 = valid_dates[0]
        m2, y2, mo2, d2 = valid_dates[1]
        between = snippet[m1.end() : m2.start()]
        if re.search(r"[-–]|đến|tới|to", between, re.IGNORECASE):
            try:
                s_dt = datetime(y1, mo1, d1, default_hour, default_minute, tzinfo=UTC7)
                e_dt = datetime(y2, mo2, d2, 23, 59, tzinfo=UTC7)
                if e_dt > s_dt:
                    return s_dt.isoformat(), e_dt.isoformat()
            except ValueError:
                pass

    for m_date, year, month, day in valid_dates:
        # Remove the matched date substring before scanning for hours/minutes
        without_date = snippet[: m_date.start()] + " " + snippet[m_date.end() :]

        m_range = TIME_RANGE_RE.search(without_date)
        if m_range:
            sh, sm = int(m_range.group(1)), int(m_range.group(2) or 0)
            eh, em = int(m_range.group(3)), int(m_range.group(4) or 0)
            try:
                s_dt = datetime(year, month, day, min(sh, 23), min(sm, 59), tzinfo=UTC7)
                e_dt = datetime(year, month, day, min(eh, 23), min(em, 59), tzinfo=UTC7)
                if e_dt <= s_dt:
                    return s_dt.isoformat(), None
                return s_dt.isoformat(), e_dt.isoformat()
            except ValueError:
                continue

        m_time = TIME_HM_RE.search(without_date)
        hour, minute = default_hour, default_minute
        if m_time:
            cand_h = int(m_time.group(1))
            cand_m = int(m_time.group(2) or 0)
            meridiem = (m_time.group(3) or "").lower()
            if meridiem in ("pm", "chiều", "tối") and cand_h < 12:
                cand_h += 12
            if 0 <= cand_h <= 23 and 0 <= cand_m <= 59:
                hour, minute = cand_h, cand_m

        try:
            dt = datetime(year, month, day, hour, minute, tzinfo=UTC7)
            return dt.isoformat(), None
        except ValueError:
            continue

    return None, None


def normalize_iso_datetime(val: Any, ref_dt: Optional[datetime] = None) -> Optional[str]:
    """Normalize an ISO string or datetime to `+07:00` ISO-8601, rejecting out-of-bounds historical years."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or s.lower() in ("null", "none", "n/a", "tba", "tbd"):
        return None
    iso = to_iso_utc7(s)
    if iso and len(iso) >= 4 and iso[:4].isdigit():
        yr = int(iso[:4])
        min_yr = max(2015, ref_dt.year - 1) if ref_dt else 2015
        max_yr = max(2028, (ref_dt.year + 2) if ref_dt else 2030)
        if yr < min_yr or yr > max_yr:
            return None
    return iso


# ---------------------------------------------------------------------------
# Rule-based Tag, Keyword & Lifecycle Inference
# ---------------------------------------------------------------------------
TOPIC_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    # 1. Học thuật, Khoa học & Đổi mới
    ("học thuật", re.compile(r"\b(?:học thuật|academic|ôn tập môn học|giải đề|kiến thức chuyên ngành)\b", re.I)),
    ("nghiên cứu khoa học", re.compile(r"\b(?:nghiên cứu khoa học|nckh|đề tài nghiên cứu|bài báo khoa học|euréka|eureka)\b", re.I)),
    ("khởi nghiệp", re.compile(r"\b(?:khởi nghiệp|startup|pitching|gọi vốn|mô hình kinh doanh|business plan|innostar)\b", re.I)),
    ("đổi mới sáng tạo", re.compile(r"\b(?:đổi mới sáng tạo|sáng chế|innovation|giải pháp sáng tạo|ý tưởng sáng tạo)\b", re.I)),

    # 2. Công nghệ thông tin & Kỹ thuật
    ("lập trình", re.compile(r"\b(?:lập trình|coding|coder|icpc|thuật toán|algorithm|software|web dev|mobile app|phát triển phần mềm|cấu trúc dữ liệu)\b", re.I)),
    ("AI", re.compile(r"\bAI\b|(?i:\b(?:trí tuệ nhân tạo|artificial intelligence|machine learning|deep learning|học máy|khoa học dữ liệu|data science|llm|genai|thị giác máy tính|nlp|xử lý ngôn ngữ tự nhiên)\b)")),
    ("an toàn thông tin", re.compile(r"\b(?:an toàn thông tin|an ninh mạng|bảo mật|cybersecurity|cyber security|ctf|capture the flag|pentest|mật mã học|infosec)\b", re.I)),
    ("điện tử - viễn thông", re.compile(r"\b(?:điện tử|viễn thông|vi mạch|thiết kế vi mạch|hệ thống nhúng|embedded|iot|internet of things|robotics|robot|tự động hóa|arduino|fpga)\b", re.I)),

    # 3. Khoa học tự nhiên & Môi trường
    ("toán học", re.compile(r"\b(?:toán học|toán ứng dụng|giải tích|đại số|xác suất thống kê|tối ưu hóa|olympic toán)\b", re.I)),
    ("vật lý", re.compile(r"\b(?:vật lý|quang học|thiên văn học|cơ học|hạt nhân|olympic vật lý)\b", re.I)),
    ("hóa học", re.compile(r"\b(?:hóa học|hoá học|hóa phân tích|hóa dược|hóa học xanh|olympic hóa)\b", re.I)),
    ("sinh học", re.compile(r"\b(?:sinh học|công nghệ sinh học|vi sinh|di truyền học|sinh thái học|y sinh|biotech)\b", re.I)),
    ("môi trường", re.compile(r"\b(?:môi trường|biến đổi khí hậu|năng lượng tái tạo|lối sống xanh|bảo vệ môi trường|tái chế|zero waste|giờ trái đất)\b", re.I)),

    # 4. Kinh tế, Xã hội & Ngôn ngữ
    ("kinh tế - kinh doanh", re.compile(r"\b(?:kinh tế|kinh doanh|tài chính|ngân hàng|kế toán|kiểm toán|quản trị kinh doanh|marketing|thương mại điện tử|e-commerce|fintech)\b", re.I)),
    ("tiếng anh", re.compile(r"\b(?:tiếng anh|english|ielts|toeic|toefl|speaking club|tranh biện tiếng anh)\b", re.I)),
    ("ngoại ngữ khác", re.compile(r"\b(?:tiếng nhật|tiếng hàn|tiếng trung|tiếng pháp|tiếng đức|jlpt|topik|hsk|ngoại ngữ|biên phiên dịch)\b", re.I)),
    ("pháp luật", re.compile(r"\b(?:pháp luật|hiến pháp|luật an ninh mạng|an toàn giao thông|phòng cháy chữa cháy|pccc|tuyên truyền luật)\b", re.I)),
    ("chính trị - xã hội", re.compile(r"\b(?:chính trị|thời sự|lịch sử dân tộc|tư tưởng hồ chí minh|mác\s*[\-–]?\s*lênin|chủ quyền biển đảo|biên giới hải đảo)\b", re.I)),
    ("công tác đoàn - đảng", re.compile(r"\b(?:công tác đoàn|công tác hội|cảm tình đảng|đảng viên|nghị quyết đại hội|chi đoàn|chi hội|nghiệp vụ công tác thanh niên|đoàn thanh niên|hội sinh viên)\b", re.I)),

    # 5. Phát triển bản thân & Nghề nghiệp
    ("kỹ năng mềm", re.compile(r"\b(?:kỹ năng mềm|soft skills|giao tiếp|thuyết trình|làm việc nhóm|teamwork|quản lý thời gian|tư duy phản biện|lãnh đạo|leadership)\b", re.I)),
    ("kỹ năng số", re.compile(r"\b(?:kỹ năng số|tin học văn phòng|mos|excel|powerpoint|canva|figma|công cụ số|ứng dụng ai)\b", re.I)),
    ("hướng nghiệp", re.compile(r"\b(?:hướng nghiệp|career|định hướng nghề nghiệp|viết cv|cv|phỏng vấn|interview|mock interview|personal branding)\b", re.I)),
    ("việc làm và thực tập", re.compile(r"\b(?:việc làm|thực tập|internship|intern|tuyển dụng|recruitment|job fair|ngày hội việc làm|fresher|trainee)\b", re.I)),

    # 6. Cộng đồng, Tình nguyện & Sức khỏe
    ("cộng đồng", re.compile(r"\b(?:cộng đồng|tiếp sức mùa thi|hỗ trợ tân sinh viên|điều phối giao thông|cải tạo cảnh quan|chủ nhật xanh|phục vụ cộng đồng)\b", re.I)),
    ("thiện nguyện", re.compile(r"\b(?:thiện nguyện|tình nguyện|mùa hè xanh|xuân tình nguyện|mái ấm|nhà mở|vùng cao|thiên tai|bão lũ|quyên góp|gây quỹ|ủng hộ)\b", re.I)),
    ("y tế", re.compile(r"\b(?:y tế|hiến máu|hiến máu nhân đạo|sơ cấp cứu|phòng chống dịch|chăm sóc sức khỏe cộng đồng)\b", re.I)),
    ("sức khỏe thể chất", re.compile(r"\b(?:sức khỏe thể chất|dinh dưỡng|thể lực|phòng chống ma túy|chất kích thích|sức khỏe sinh sản)\b", re.I)),
    ("sức khỏe tinh thần", re.compile(r"\b(?:sức khỏe tinh thần|mental health|stress|căng thẳng|trầm cảm|tham vấn tâm lý|tâm lý học đường|chữa lành|mindfulness)\b", re.I)),

    # 7. Văn hóa, Nghệ thuật & Giải trí
    ("âm nhạc", re.compile(r"\b(?:âm nhạc|ca hát|nhạc cụ|acoustic|concert|gala âm nhạc|văn nghệ|ca nhạc|ban nhạc|band)\b", re.I)),
    ("vũ đạo và sân khấu", re.compile(r"\b(?:vũ đạo|nhảy hiện đại|dance|múa|kịch nói|diễn xuất|sân khấu|nhạc kịch)\b", re.I)),
    ("mỹ thuật và thiết kế", re.compile(r"\b(?:mỹ thuật|hội họa|vẽ tranh|thiết kế đồ họa|graphic design|poster|nhận diện thương hiệu|thủ công|handmade|điêu khắc)\b", re.I)),
    ("nhiếp ảnh và làm phim", re.compile(r"\b(?:nhiếp ảnh|chụp ảnh|phóng sự ảnh|làm phim|quay dựng|video|phim ngắn|sáng tạo nội dung|content creator|vlog)\b", re.I)),
    ("văn học và viết lách", re.compile(r"\b(?:văn học|viết lách|sáng tác thơ|truyện ngắn|tản văn|báo chí|đọc sách|văn hóa đọc|review sách)\b", re.I)),
    ("văn hóa truyền thống", re.compile(r"\b(?:văn hóa truyền thống|văn hóa dân tộc|di sản|trò chơi dân gian|áo dài|truyền thống lịch sử|lễ hội truyền thống)\b", re.I)),
    ("hội nhập quốc tế", re.compile(r"\b(?:hội nhập quốc tế|giao lưu văn hóa|trao đổi sinh viên|exchange|công dân toàn cầu|quốc tế hóa|asean)\b", re.I)),

    # 8. Thể thao & Trò chơi
    ("thể thao đồng đội", re.compile(r"\b(?:bóng đá|bóng chuyền|bóng rổ|kéo co|thể thao đồng đội|futsal)\b", re.I)),
    ("thể thao cá nhân", re.compile(r"\b(?:cầu lông|bóng bàn|bơi lội|điền kinh|chạy bộ|marathon|việt dã|võ thuật|thể hình|tennis|pickleball)\b", re.I)),
    ("thể thao trí tuệ", re.compile(r"\b(?:cờ vua|cờ tướng|rubik|mật thư|sudoku|thể thao trí tuệ|cờ vây)\b", re.I)),
    ("thể thao điện tử", re.compile(r"\b(?:esports|e-sports|thể thao điện tử|liên quân|valorant|liên minh huyền thoại|lol|fc online|tft|pubg)\b", re.I)),
    ("giải trí và đố vui", re.compile(r"\b(?:đố vui|quiz|rung chuông vàng|board game|boardgame|giải trí|teambuilding|team building|gắn kết)\b", re.I)),

    # 9. Quyền lợi & Đời sống sinh viên
    ("học bổng và tài chính", re.compile(r"\b(?:học bổng|scholarship|miễn giảm học phí|tín dụng sinh viên|hỗ trợ tài chính|trợ cấp)\b", re.I)),
    ("thi đua và danh hiệu", re.compile(r"\b(?:sinh viên 5 tốt|sv5t|thanh niên tiên tiến|danh hiệu|thi đua|tuyên dương|gương mặt trẻ)\b", re.I)),
)

FORMAT_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    # 1. Hình thức Truyền đạt & Thảo luận
    ("workshop", re.compile(r"\b(?:workshop|thực hành|hands-on|bootcamp)\b", re.I)),
    ("seminar", re.compile(r"\b(?:seminar|webinar|hội thảo)\b", re.I)),
    ("talkshow", re.compile(r"\b(?:talkshow|talk\s+show)\b", re.I)),
    ("tọa đàm", re.compile(r"\b(?:tọa đàm|toạ đàm|bàn tròn)\b", re.I)),
    ("hội nghị", re.compile(r"\b(?:hội nghị|đại hội|tổng kết công tác)\b", re.I)),
    ("diễn đàn", re.compile(r"\b(?:diễn đàn|forum)\b", re.I)),
    ("tập huấn", re.compile(r"\b(?:tập huấn|training|huấn luyện nghiệp vụ)\b", re.I)),
    ("lớp học", re.compile(r"\b(?:lớp học|lớp ôn tập|lớp cảm tình đảng|lớp kỹ năng|khóa học)\b", re.I)),
    ("sinh hoạt chuyên đề", re.compile(r"\b(?:sinh hoạt chuyên đề|sinh hoạt chi đoàn|sinh hoạt chi hội|sinh hoạt định kỳ)\b", re.I)),

    # 2. Hình thức Tranh tài & Vận động
    ("cuộc thi", re.compile(r"\b(?:cuộc thi|hội thi|olympic|contest|competition)\b", re.I)),
    ("hackathon", re.compile(r"\b(?:hackathon|hack-a-thon|ideathon|datathon)\b", re.I)),
    ("hội thao", re.compile(r"\b(?:hội thao|đại hội thể dục thể thao)\b", re.I)),
    ("hội diễn", re.compile(r"\b(?:hội diễn|liên hoan văn nghệ|hội thi văn nghệ)\b", re.I)),
    ("giải đấu", re.compile(r"\b(?:giải đấu|tournament|giải bóng|giải cầu lông|giải esports)\b", re.I)),
    ("giải chạy", re.compile(r"\b(?:giải chạy|marathon|việt dã|running|chạy bộ)\b", re.I)),
    ("thử thách", re.compile(r"\b(?:thử thách|challenge)\b", re.I)),

    # 3. Hình thức Sự kiện & Trải nghiệm thực tế
    ("ngày hội", re.compile(r"\b(?:ngày hội|festival|fair)\b", re.I)),
    ("triển lãm", re.compile(r"\b(?:triển lãm|exhibition|trưng bày)\b", re.I)),
    ("tham quan thực tế", re.compile(r"\b(?:tham quan|company tour|field trip|kiến tập)\b", re.I)),
    ("cắm trại", re.compile(r"\b(?:cắm trại|hội trại|dã ngoại|camping|trại truyền thống)\b", re.I)),
    ("đêm nhạc", re.compile(r"\b(?:đêm nhạc|acoustic|concert|gala âm nhạc|minishow)\b", re.I)),
    ("lễ tuyên dương", re.compile(r"\b(?:lễ tuyên dương|vinh danh|trao giải|lễ trao)\b", re.I)),

    # 4. Hình thức Hành động cộng đồng & Đóng góp
    ("chiến dịch", re.compile(r"\b(?:chiến dịch|mùa hè xanh|xuân tình nguyện|ra quân)\b", re.I)),
    ("hoạt động tình nguyện", re.compile(r"\b(?:hoạt động tình nguyện|tình nguyện|thiện nguyện|chủ nhật xanh)\b", re.I)),
    ("hiến máu", re.compile(r"\b(?:hiến máu)\b", re.I)),
    ("quyên góp", re.compile(r"\b(?:quyên góp|gây quỹ|ủng hộ|fundraising)\b", re.I)),

    # 5. Hình thức Nhân sự, Hành chính & Đánh giá
    ("tuyển cộng tác viên", re.compile(r"\b(?:tuyển cộng tác viên|tuyển ctv|cộng tác viên)\b", re.I)),
    ("tuyển thành viên", re.compile(r"\b(?:tuyển thành viên|tuyển quân|gia nhập clb|tuyển nhân sự clb)\b", re.I)),
    ("tuyển ban tổ chức", re.compile(r"\b(?:tuyển ban tổ chức|tuyển btc)\b", re.I)),
    ("khảo sát", re.compile(r"\b(?:khảo sát|survey|lấy ý kiến)\b", re.I)),
    ("nộp hồ sơ", re.compile(r"\b(?:nộp hồ sơ|nộp minh chứng|xét duyệt hồ sơ|hồ sơ xét chọn)\b", re.I)),

    # 6. Không gian & Phương thức triển khai
    ("online", re.compile(r"\b(?:online|trực tuyến|zoom|google meet|ms teams|microsoft teams|livestream)\b", re.I)),
    ("offline", re.compile(r"\b(?:offline|trực tiếp|hội trường|giảng đường|cơ sở)\b", re.I)),
    ("hybrid", re.compile(r"\b(?:hybrid|kết hợp trực tiếp và trực tuyến|trực tiếp kết hợp trực tuyến)\b", re.I)),

    # 7. Cấu trúc đối tượng tham gia
    ("cá nhân", re.compile(r"\b(?:cá nhân|mỗi thí sinh|độc lập)\b", re.I)),
    ("đồng đội", re.compile(r"\b(?:đồng đội|theo đội|nhóm\s+\d+|team)\b", re.I)),
)

LITERAL_KEYWORD_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:workshop|seminar|webinar|talkshow|tọa đàm|hội thảo|cuộc thi|hội thi|ngày hội|hackathon|tập huấn|diễn đàn|triển lãm|hội thao|giải đấu|giải chạy|cắm trại)\b", re.I),
    re.compile(r"\b(?:tình nguyện|thiện nguyện|hiến máu|hiến máu nhân đạo|mùa hè xanh|xuân tình nguyện|chủ nhật xanh|gây quỹ|quyên góp|tiếp sức mùa thi)\b", re.I),
    re.compile(r"\b(?:điểm rèn luyện|giấy chứng nhận|sinh viên 5 tốt|học bổng|học thuật|nghiên cứu khoa học|khởi nghiệp|đổi mới sáng tạo|hướng nghiệp|kỹ năng mềm|kỹ năng số)\b", re.I),
    re.compile(r"\b(?:trí tuệ nhân tạo|AI|machine learning|data science|lập trình|an toàn thông tin|vi mạch|môi trường|tiếng anh|tham quan thực tế)\b", re.I),
    re.compile(r"\b(?:trực tuyến|trực tiếp|cộng tác viên|ban tổ chức|sinh viên)\b", re.I),
)

KEYWORD_STOPWORDS_RE = re.compile(
    r"^(?:thông\s*báo|chi\s*tiết|đăng\s*ký\s*ngay|link\s*đăng\s*ký|các\s*bạn\s*sinh\s*viên|thân\s*chào|kính\s*chào|\d+(?:[/\-.:]\d+)*)$",
    re.I,
)

CANCEL_ASCII_RE = re.compile(
    r"(?:\btam\s+hoan\b|\bhoan\s+to\s+chuc\b|\bhuy\s+to\s+chuc\b|\bhuy\s+su\s+kien\b|\bhuy\s+chuong\s+trinh\b|\bngung\s+to\s+chuc\b|\bthong\s+bao\s+huy\b|\bthong\s+bao\s+hoan\b|\bpostponed\b|\bcancelled\b|\bcanceled\b)",
    re.I,
)
UPDATE_ASCII_RE = re.compile(
    r"(?:\bgia\s+han\s+(?:dang\s+ky|thoi\s+gian|nop|form|don|han\s+chot)\b|\bkeo\s+dai\s+thoi\s+gian\s+dang\s+ky\b|\bdoi\s+(?:lich|thoi\s+gian|ngay|gio|dia\s+diem)\b|\blui\s+lich\b|\bthay\s+doi\s+(?:dia\s+diem|thoi\s+gian|lich|ngay|gio)\b|\bcap\s+nhat\s+(?:dia\s+diem|thoi\s+gian|lich|ngay|gio)\b|\brescheduled\b)",
    re.I,
)

LEADING_NOISE_TITLE_RE = re.compile(
    r"^(?:[^\wÀ-ỹ\[\(\"]+|\[\s*(?:thông\s*báo|update|cập\s*nhật|nhắc\s*nhở|reminder|hủy|tạm\s*hoãn)\s*\])+",
    re.IGNORECASE,
)

LOGISTICS_LINE_SKIP_RE = re.compile(
    r"^(?:[\W_]*)(?:thời\s*gian|địa\s*điểm|hạn\s*(?:chót\s*)?đăng\s*ký|đóng\s*đơn|"
    r"link\s*đăng\s*ký|đăng\s*ký\s*(?:ngay\s*)?tại|form\s*đăng\s*ký|quét\s*mã\s*qr|"
    r"mọi\s*thắc\s*mắc|liên\s*hệ|fanpage|hotline|email\s*:|time\s*:|venue\s*:|location\s*:|registration\s*:)",
    re.IGNORECASE,
)
GREETING_LINE_SKIP_RE = re.compile(
    r"^(?:thân\s*chào|kính\s*chào|chào\s*các\s*(?:bạn|em)|dear\s+|hello\s+)",
    re.IGNORECASE,
)


def clean_summary_description(raw_desc: str) -> str:
    """Ensure LLM/heuristic `description` is plain 2-3 sentence prose without headings or bullets."""
    text = unicodedata.normalize("NFC", raw_desc or "").strip()
    if not text:
        return ""
    lines: List[str] = []
    for raw_line in text.splitlines():
        line = re.sub(r"^(?:[\s#*•\-–]*)(?:tóm\s*tắt|summary|description)\s*:\s*", "", raw_line, flags=re.I).strip()
        line = re.sub(r"^\s*(?:[#*•\-–]+|\d+[\.\)])\s*", "", line).strip()
        if line:
            lines.append(line)
    joined = re.sub(r"\s+", " ", " ".join(lines)).strip()
    return joined


def build_fallback_description(full_text: str, title: str = "") -> str:
    """Build a concise 2-3 sentence offline summary omitting greetings, URLs, and duplicate logistics."""
    norm_title = clean_summary_description(title).lower()
    kept_lines: List[str] = []
    for raw_line in (full_text or "").splitlines():
        s = RAW_URL_RE.sub("", raw_line).strip()
        # Strip decorative symbols/emojis at line boundaries while keeping letters/numbers/punctuation
        s = re.sub(r"^[^\wÀ-ỹ\[\(]+", "", s).strip()
        if len(s) < 15 or s.startswith("#"):
            continue
        if norm_title and s.lower().strip(" !?.") == norm_title.strip(" !?."):
            continue
        if GREETING_LINE_SKIP_RE.search(s) or LOGISTICS_LINE_SKIP_RE.search(s):
            continue
        if not s.endswith((".", "!", "?")):
            s = s.rstrip(" ,;:-–") + "."
        kept_lines.append(s)
        if len(kept_lines) >= 3:
            break

    if not kept_lines:
        compact = re.sub(r"\s+", " ", RAW_URL_RE.sub("", full_text or "")).strip()
        return compact[:300].strip()

    summary = re.sub(r"\s+", " ", " ".join(kept_lines)).strip()
    return summary[:450].rsplit(" ", 1)[0] + ("..." if len(summary) > 450 else "")


def extract_verbatim_keywords(text: str, existing: Optional[Sequence[str]] = None) -> List[str]:
    """Keep verbatim keywords that appear in `text` and backfill from regex matches if sparse."""
    norm_text = unicodedata.normalize("NFC", text or "")
    low_text = norm_text.lower()
    collapsed_low_text = re.sub(r"\s+", " ", low_text)

    results: List[str] = []
    seen: set[str] = set()

    for kw in existing or []:
        clean_kw = re.sub(r"\s+", " ", unicodedata.normalize("NFC", str(kw or ""))).strip(" ,;:-–#•*")
        if len(clean_kw) < 2:
            continue
        low_kw = clean_kw.lower()
        if "http://" in low_kw or "https://" in low_kw or RAW_URL_RE.search(clean_kw):
            continue
        if KEYWORD_STOPWORDS_RE.match(clean_kw):
            continue
        if (low_kw in low_text or low_kw in collapsed_low_text) and low_kw not in seen:
            seen.add(low_kw)
            results.append(clean_kw)

    if len(results) < 5:
        for pat in LITERAL_KEYWORD_PATTERNS:
            for m in pat.finditer(norm_text):
                phrase = re.sub(r"\s+", " ", m.group(0)).strip()
                if phrase.lower() not in seen and not KEYWORD_STOPWORDS_RE.match(phrase):
                    seen.add(phrase.lower())
                    results.append(phrase)
                    if len(results) >= 10:
                        return results
    return results[:12]


_ALLOWED_TOPIC_MAP: Dict[str, str] = {t.lower(): t for t in ALLOWED_TOPICS}
_ALLOWED_FORMAT_MAP: Dict[str, str] = {f.lower(): f for f in ALLOWED_FORMATS}


def infer_topics_and_formats(text: str, topics: Sequence[str], formats: Sequence[str]) -> Tuple[List[str], List[str]]:
    out_topics: List[str] = []
    out_formats: List[str] = []
    seen_t: set[str] = set()
    seen_f: set[str] = set()

    for raw_t in topics:
        canonical = _ALLOWED_TOPIC_MAP.get(unicodedata.normalize("NFC", str(raw_t or "")).strip().lower())
        if canonical and canonical.lower() not in seen_t:
            seen_t.add(canonical.lower())
            out_topics.append(canonical)

    for raw_f in formats:
        canonical = _ALLOWED_FORMAT_MAP.get(unicodedata.normalize("NFC", str(raw_f or "")).strip().lower())
        if canonical and canonical.lower() not in seen_f:
            seen_f.add(canonical.lower())
            out_formats.append(canonical)

    for label, pat in TOPIC_PATTERNS:
        canonical = _ALLOWED_TOPIC_MAP.get(label.lower())
        if canonical and pat.search(text) and canonical.lower() not in seen_t:
            seen_t.add(canonical.lower())
            out_topics.append(canonical)

    for label, pat in FORMAT_PATTERNS:
        canonical = _ALLOWED_FORMAT_MAP.get(label.lower())
        if canonical and pat.search(text) and canonical.lower() not in seen_f:
            seen_f.add(canonical.lower())
            out_formats.append(canonical)

    return out_topics[:6], out_formats[:6]


def _is_url_grounded_in_text(candidate_url: str, text: str) -> bool:
    """Return True if `candidate_url` (raw or unwrapped from l.facebook.com) appears in `text`."""
    cand_norm = (candidate_url or "").strip().rstrip("/").lower()
    if not cand_norm:
        return False
    raw_text = text or ""
    if cand_norm in raw_text.lower():
        return True
    for match in RAW_URL_RE.finditer(raw_text):
        cleaned = clean_registration_url(match.group(0))
        if cleaned and cleaned.rstrip("/").lower() == cand_norm:
            return True
    return False


TITLE_NOISE_LINE_RE = re.compile(
    r"^(?:[\W_]*)(?:thân\s*chào|kính\s*chào|xin\s*chào|chào\s*(?:các\s*)?(?:bạn|em|mọi\s*người)|"
    r"dear\s+|hello\s+|hi\s+|các\s*bạn\s*(?:sinh\s*viên\s*)?ơi|nhanh\s*tay\s*đăng\s*ký|"
    r"đừng\s*bỏ\s*lỡ|hãy\s*cùng|link\s*đăng\s*ký|đăng\s*ký\s*ngay)",
    re.IGNORECASE,
)


def clean_title(
    raw_title: str,
    fallback_text: str,
    organizer: str = "",
    event_type_hint: str = "",
) -> str:
    """Clean leading decorative emojis/tags or derive a clean title from fallback template or first meaningful line."""
    candidate = unicodedata.normalize("NFC", (raw_title or "")).strip()
    if candidate and (RAW_URL_RE.fullmatch(candidate) or TITLE_NOISE_LINE_RE.match(candidate)):
        candidate = ""

    if not candidate:
        org_clean = unicodedata.normalize("NFC", (organizer or "")).strip()
        hint_clean = unicodedata.normalize("NFC", (event_type_hint or "")).strip()
        for line in (fallback_text or "").splitlines():
            s = RAW_URL_RE.sub("", line).strip()
            s = LEADING_NOISE_TITLE_RE.sub("", s).strip(" -–|:🔥📢📣🌟✨🎉#")
            if len(s) < 8:
                continue
            if s.startswith("#") and " " not in s:
                continue
            if GREETING_LINE_SKIP_RE.match(s) or LOGISTICS_LINE_SKIP_RE.match(s) or TITLE_NOISE_LINE_RE.match(s):
                continue
            candidate = s
            break
        if not candidate:
            if org_clean and hint_clean:
                candidate = f"{org_clean} - {hint_clean}"
            elif org_clean or hint_clean:
                candidate = f"{org_clean} - {hint_clean}".strip(" -")

    cleaned = LEADING_NOISE_TITLE_RE.sub("", candidate).strip(" -–|:🔥📢📣🌟✨🎉")
    return (cleaned or candidate)[:300].strip()


NEGATED_PENALTY_SPAN_RE = re.compile(
    r"(?:\bkhong\s+bat\s+buoc\b|\bkhong\s+bi\s+tru(?:\s+\d+\s*(?:diem(?:\s+ren\s+luyen)?|d|drl))?|\bkhong\s+tru\s+diem\b|\btu\s+nguyen\b)",
    re.IGNORECASE,
)

EXPLICIT_PENALTY_POINTS_RE = re.compile(
    r"(?:"
    r"(?:bi\s+)?tru\s+(?:ngay\s+|toi\s+da\s+)?(\d{1,2})\s*(?:diem(?:\s+ren\s+luyen)?|d\b|drl)"
    r"|(?:phat|khau\s+tru)\s+(\d{1,2})\s*(?:diem(?:\s+ren\s+luyen)?|d\b|drl)"
    r"|(?:bo\s+lo|khong\s+(?:tham\s+gia|hoan\s+thanh|thuc\s+hien|dien)|vi\s+pham)[^\n\.]{0,45}?(?:bi\s+)?tru\s*(\d{1,2})\s*(?:diem(?:\s+ren\s+luyen)?|d\b|drl)"
    r"|(?:bo\s+lo|khong\s+(?:tham\s+gia|hoan\s+thanh|thuc\s+hien|dien)|bat\s+buoc|tru\s+diem)[^\n\.]{0,45}?-\s*(\d{1,2})\s*(?:diem(?:\s+ren\s+luyen)?|d\b|drl)"
    r")",
    re.IGNORECASE,
)

SHCD_MANDATORY_RE = re.compile(
    r"(?:\btuan\s+sinh\s+hoat\s+cong\s+dan\b|\bsinh\s+hoat\s+cong\s+dan\b|\bshcd\b)",
    re.IGNORECASE,
)

SHCD_ELECTIVE_CREDIT_RE = re.compile(
    r"(?:"
    r"\btich\s+luy\b[^\n\.]{0,55}\b(?:chuyen\s+de|sinh\s+hoat\s+cong\s+dan|shcd)\b"
    r"|\b(?:duoc\s+tinh|tinh|xac\s+nhan|hoan\s+thanh|ghi\s+nhan|cong)\b[^\n\.]{0,45}\bchuyen\s+de\b[^\n\.]{0,40}\b(?:sinh\s+hoat\s+cong\s+dan|shcd)\b"
    r"|\bhoat\s+dong\s+chuyen\s+de\s+[a-z]\b"
    r"|\bchuyen\s+de\s+[a-z]\b[^\n\.]{0,35}\b(?:sinh\s+hoat\s+cong\s+dan|shcd)\b"
    r"|\bchuyen\s+de\s+(?:sinh\s+hoat\s+cong\s+dan|shcd)\b"
    r")",
    re.IGNORECASE,
)

COURSE_EVAL_MANDATORY_RE = re.compile(
    r"(?:"
    r"\bdanh\s+gia\s+mon\s+hoc\b"
    r"|\bkhao\s+sat\s+(?:mon\s+hoc|y\s+kien\s+sinh\s+vien\s+ve\s+hoat\s+dong\s+giang\s+day|hoat\s+dong\s+giang\s+day|chat\s+luong\s+giang\s+day)\b"
    r"|\bdanh\s+gia\s+(?:hoat\s+dong|chat\s+luong)\s+giang\s+day\b"
    r")",
    re.IGNORECASE,
)

GENERIC_MANDATORY_FORM_RE = re.compile(
    r"(?:\bbat\s+buoc\s+(?:tham\s+(?:gia|du)|hoan\s+thanh|thuc\s+hien|dien\s+(?:form|bieu\s+mau)|khao\s+sat|dang\s+ky)\b"
    r"|\b(?:khao\s+sat|bieu\s+mau|hoat\s+dong)\s+bat\s+buoc\b"
    r"|\b(?:bi\s+)?tru\s+(?:diem\s+ren\s+luyen|drl)\b)",
    re.IGNORECASE,
)


def extract_mandatory_penalty_signal(text: str) -> Tuple[bool, Optional[int]]:
    """Detect whether text describes a mandatory DRL activity and extract negative penalty points if any."""
    ascii_text = normalize_vi_ascii(text)
    if not ascii_text:
        return False, None

    cleaned = NEGATED_PENALTY_SPAN_RE.sub(" ", ascii_text)

    for match in EXPLICIT_PENALTY_POINTS_RE.finditer(cleaned):
        for grp in match.groups():
            if grp:
                val = max(1, min(100, int(grp)))
                return True, -val

    if SHCD_MANDATORY_RE.search(cleaned):
        has_tuan_shcd = bool(re.search(r"\btuan\s+sinh\s+hoat\s+cong\s+dan\b", cleaned, re.IGNORECASE))
        is_elective_credit = (
            bool(SHCD_ELECTIVE_CREDIT_RE.search(cleaned))
            and not has_tuan_shcd
            and not GENERIC_MANDATORY_FORM_RE.search(cleaned)
        )
        if not is_elective_credit:
            return True, -20

    if COURSE_EVAL_MANDATORY_RE.search(cleaned):
        return True, -5

    if GENERIC_MANDATORY_FORM_RE.search(cleaned):
        return True, None

    return False, None


def _coerce_negative_penalty(raw_val: Any) -> Optional[int]:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    if isinstance(raw_val, (int, float)):
        num = int(round(float(raw_val)))
        return -min(100, abs(num)) if num != 0 else None
    text = str(raw_val).strip()
    if not text:
        return None
    try:
        num = int(round(float(text)))
        return -min(100, abs(num)) if num != 0 else None
    except ValueError:
        return None


def infer_lifecycle_classification(text: str, raw_cls: Optional[str]) -> EventClassification:
    """Validate or infer `EventClassification` from raw LLM output + explicit text cues."""
    ascii_text = normalize_vi_ascii(text)
    valid: set[str] = {
        "new_or_active_event",
        "event_update",
        "event_cancellation",
        "not_event",
    }
    if raw_cls == "not_event":
        # Guard against LLM misclassifying explicit cancellation/update notices as not_event
        if CANCEL_ASCII_RE.search(ascii_text):
            return "event_cancellation"
        if UPDATE_ASCII_RE.search(ascii_text):
            return "event_update"
        return "not_event"

    if CANCEL_ASCII_RE.search(ascii_text):
        return "event_cancellation"
    if raw_cls in valid:
        return raw_cls  # type: ignore[return-value]
    if UPDATE_ASCII_RE.search(ascii_text):
        return "event_update"
    return "new_or_active_event"


def _extract_regex_fields(text: str, ref_dt: datetime) -> Dict[str, Any]:
    """Extract fallback schedule, location, fee, audience, and award from labeled lines."""
    ev_start: Optional[str] = None
    ev_end: Optional[str] = None
    reg_start: Optional[str] = None
    reg_end: Optional[str] = None
    location = ""
    fee = ""
    award = ""
    audiences: List[str] = []

    # 1. Explicit labeled event time line ("Thời gian: ...", "Diễn ra: ...", "Ngày tổ chức: ...")
    for m_ev_line in EVENT_TIME_LINE_RE.finditer(text):
        snippet = m_ev_line.group(1)
        if HISTORICAL_CONTEXT_LINE_RE.search(snippet):
            continue
        s_iso, e_iso = _parse_date_time_from_snippet(snippet, ref_dt, default_hour=8, default_minute=0)
        if s_iso:
            ev_start, ev_end = s_iso, e_iso
            break

    # 2. Explicit start / end labeled lines ("Ngày bắt đầu: ...", "Bắt đầu: ...", "Kết thúc: ...")
    if not ev_start:
        for m_st in EVENT_START_LINE_RE.finditer(text):
            snippet = m_st.group(1)
            if HISTORICAL_CONTEXT_LINE_RE.search(snippet) or re.search(r"đăng\s*ký", m_st.group(0), re.I):
                continue
            s_iso, e_iso = _parse_date_time_from_snippet(snippet, ref_dt, default_hour=8, default_minute=0)
            if s_iso:
                ev_start = s_iso
                if e_iso and not ev_end:
                    ev_end = e_iso
                break

    if not ev_end:
        for m_en in EVENT_END_LINE_RE.finditer(text):
            snippet = m_en.group(1)
            if HISTORICAL_CONTEXT_LINE_RE.search(snippet) or re.search(r"đăng\s*ký", m_en.group(0), re.I):
                continue
            e_iso, _ = _parse_date_time_from_snippet(snippet, ref_dt, default_hour=23, default_minute=59)
            if e_iso:
                ev_end = e_iso
                break

    # 3. Registration start / deadline labeled lines
    for m_reg_start in REG_START_LINE_RE.finditer(text):
        rs, _ = _parse_date_time_from_snippet(m_reg_start.group(1), ref_dt, default_hour=0, default_minute=0)
        if rs:
            reg_start = rs
            break

    for m_reg_line in REG_LINE_CUE_RE.finditer(text):
        re_dt, _ = _parse_date_time_from_snippet(m_reg_line.group(1), ref_dt, default_hour=23, default_minute=59)
        if re_dt:
            reg_end = re_dt
            break

    # 4. Safe line-scoped fallback: only scan lines with schedule cues and NEVER historical context lines
    if not ev_start:
        for line in text.splitlines():
            if not line.strip() or HISTORICAL_CONTEXT_LINE_RE.search(line):
                continue
            if SCHEDULE_FALLBACK_LINE_RE.search(line) and not REG_LINE_CUE_RE.search(line):
                s_iso, e_iso = _parse_date_time_from_snippet(line, ref_dt, default_hour=8, default_minute=0)
                if s_iso:
                    ev_start, ev_end = s_iso, e_iso
                    break

    m_loc = LOCATION_LINE_RE.search(text)
    if m_loc:
        location = m_loc.group(1).strip(" .;-–")

    m_fee = FEE_LINE_RE.search(text)
    if m_fee:
        fee = m_fee.group(1).strip(" .;-–")
    elif re.search(r"\bmiễn\s*phí\b|\bfree\s+entry\b", text, re.I):
        fee = "Miễn phí"

    m_aud = AUDIENCE_LINE_RE.search(text)
    if m_aud:
        audiences = [m_aud.group(1).strip(" .;-–")]
    elif re.search(r"\bsinh\s*viên\b", text, re.I):
        audiences = ["sinh viên"]

    m_award = AWARD_LINE_RE.search(text)
    if m_award:
        award = m_award.group(1).strip(" .;-–")
    else:
        perks: List[str] = []
        if re.search(r"\bđiểm\s*rèn\s*luyện\b|\bđrl\b", text, re.I):
            perks.append("Điểm rèn luyện")
        if re.search(r"\bgiấy\s*chứng\s*nhận\b|\bcertificate\b", text, re.I):
            perks.append("Giấy chứng nhận")
        award = ", ".join(perks)

    return {
        "reg_start_datetime": reg_start,
        "reg_end_datetime": reg_end,
        "event_start_datetime": ev_start,
        "event_end_datetime": ev_end,
        "location": location,
        "fee": fee,
        "target_audience": audiences,
        "award": award,
    }


def _infer_event_end_from_start(ev_start_iso: str, full_text: str) -> Optional[str]:
    """Compute fallback `event_end_datetime` from `ev_start_iso`:
    - If the post mentions a multi-day event duration (e.g. '3 ngày', '2 ngày 1 đêm', 'trong 5 ngày'),
      use `(ev_start + (days - 1))` at 23:59:00+07:00.
    - Otherwise, use the end of `ev_start`'s day (`YYYY-MM-DDT23:59:00+07:00`).
    """
    try:
        start_dt = datetime.fromisoformat(ev_start_iso)
    except Exception:
        return None
    if start_dt.tzinfo is None:
        start_dt = start_dt.replace(tzinfo=UTC7)

    text_low = normalize_vi_ascii(full_text or "")
    days_found: Optional[int] = None
    for m in re.finditer(r"\b(\d{1,2})\s*ngay(?:\s*\d{1,2}\s*dem)?\b", text_low):
        prefix = text_low[max(0, m.start() - 18) : m.start()]
        if re.search(r"(?:chi\s+con|con\s+lai|con|sau|truoc|cach\s+day)\s*$", prefix):
            continue
        val = int(m.group(1))
        if 2 <= val <= 60:
            days_found = val
            break

    end_day = start_dt + timedelta(days=(days_found - 1)) if days_found else start_dt
    end_dt = end_day.replace(hour=23, minute=59, second=0, microsecond=0)
    if end_dt < start_dt:
        end_dt = start_dt.replace(hour=23, minute=59, second=0, microsecond=0)
    return end_dt.isoformat()


def sanitize_and_enrich_draft(
    raw_data: Mapping[str, Any],
    item: RawIngestionItem,
    method: ExtractionMethod,
) -> ExtractedEventDraft:
    """Validate, sanitize, and backfill an LLM or heuristic extraction dictionary."""
    full_text = item.full_text
    ref_dt = coerce_utc7_datetime(item.published_at)
    cls = infer_lifecycle_classification(full_text, str(raw_data.get("classification") or "").strip() or None)

    raw_title_str = str(raw_data.get("title") or "").strip()
    effective_subject = f"{item.subject}\n{raw_title_str}".strip() if raw_title_str else item.subject
    gate = reason_about_post(item.content, subject=effective_subject)
    if (
        not gate.is_candidate
        and cls not in ("event_update", "event_cancellation")
        and gate.reason.startswith("disqualified:")
        and not gate.reason.startswith("disqualified:insufficient_event_signals")
    ):
        cls = "not_event"

    if cls == "not_event":
        return ExtractedEventDraft(
            source_id=item.source_id,
            classification="not_event",
            reason=str(raw_data.get("reason") or gate.reason or "classified_not_event").strip(),
            post_url=item.post_url,
            images_url=list(item.images_url),
            extraction_method=method,
        )

    fallback = _extract_regex_fields(full_text, ref_dt)

    topics, formats = infer_topics_and_formats(
        full_text,
        raw_data.get("topic") or [],
        raw_data.get("format") or [],
    )
    organizer = str(raw_data.get("organizer") or "").strip()
    non_mode_formats = [f for f in formats if f.lower() not in ("online", "offline", "hybrid", "cá nhân", "đồng đội")]
    raw_hint = (non_mode_formats[0] if non_mode_formats else (topics[0] if topics else "")).strip()
    event_type_hint = raw_hint[:1].upper() + raw_hint[1:] if raw_hint else ""

    title = clean_title(
        str(raw_data.get("title") or ""),
        item.subject or full_text,
        organizer=organizer or item.source_name,
        event_type_hint=event_type_hint,
    )
    desc = clean_summary_description(str(raw_data.get("description") or ""))
    if not desc:
        desc = build_fallback_description(full_text, title=title)

    raw_reg_start = normalize_iso_datetime(raw_data.get("reg_start_datetime"), ref_dt=ref_dt) or fallback.get("reg_start_datetime")
    raw_reg_end = normalize_iso_datetime(raw_data.get("reg_end_datetime"), ref_dt=ref_dt) or fallback["reg_end_datetime"]
    ev_start = normalize_iso_datetime(raw_data.get("event_start_datetime"), ref_dt=ref_dt) or fallback["event_start_datetime"]
    ev_end = normalize_iso_datetime(raw_data.get("event_end_datetime"), ref_dt=ref_dt) or fallback["event_end_datetime"]

    reg_start = raw_reg_start
    reg_end = raw_reg_end

    # Chronological sanity checks
    if ev_start and ev_end and ev_end < ev_start:
        ev_end = None

    # Apply deterministic 4-datetime backfill rules on new/active events:
    # 1. If all 4 are stated, keep them.
    # 2. If no event_end, infer from day-duration if stated, otherwise end of event_start day (23:59).
    # 3. If no reg_start, use the post's created/published time.
    # 4. If no reg_end, use event_start_datetime.
    if cls == "new_or_active_event":
        if ev_end is None and ev_start is not None:
            ev_end = _infer_event_end_from_start(ev_start, full_text)
        if reg_start is None and item.published_at is not None:
            reg_start = item.published_at_iso

    if reg_end and ev_start and reg_end > ev_start:
        # Allow ongoing multi-day registration only when bounded by event_end_datetime
        if not (ev_end and reg_end <= ev_end):
            reg_end = None

    if cls == "new_or_active_event":
        if reg_end is None and ev_start is not None:
            reg_end = ev_start

    if reg_start and reg_end and reg_end < reg_start:
        reg_start = None

    location = str(raw_data.get("location") or fallback["location"] or "").strip()

    is_online = bool(raw_data.get("is_online", False))
    if not is_online and "online" in [f.lower() for f in formats] and "offline" not in [f.lower() for f in formats]:
        is_online = True
    if re.search(r"^(?:online|trực\s*tuyến|zoom|google\s*meet|ms\s*teams)", location, re.I):
        is_online = True

    reg_url = clean_registration_url(raw_data.get("registration_url"))
    if reg_url is not None and not _is_url_grounded_in_text(reg_url, full_text):
        reg_url = None
    if reg_url is None:
        reg_url = find_registration_url_in_text(full_text, self_post_url=item.post_url)

    keywords = extract_verbatim_keywords(full_text, raw_data.get("keywords") or [])
    audiences = [str(x).strip() for x in (raw_data.get("target_audience") or fallback["target_audience"]) if str(x).strip()]
    fee = str(raw_data.get("fee") or fallback["fee"] or "").strip()
    award = str(raw_data.get("award") or fallback["award"] or "").strip()

    raw_schools_list: List[str] = []
    for s in (raw_data.get("eligible_schools") or []):
        sc = normalize_school_token(s)
        if sc and sc not in raw_schools_list:
            raw_schools_list.append(sc)
    raw_faculties_list: List[str] = []
    for f in (raw_data.get("eligible_faculties") or []):
        fac = normalize_faculty_token(f)
        if fac and fac not in raw_faculties_list:
            raw_faculties_list.append(fac)

    det_schools, det_faculties, is_open_all = infer_eligibility_from_audience(
        audiences, fallback_text=full_text
    )
    if not raw_schools_list and not is_open_all:
        raw_schools_list = det_schools
    if not raw_faculties_list and not is_open_all:
        raw_faculties_list = det_faculties

    raw_penalty = _coerce_negative_penalty(raw_data.get("penalty_credit"))
    det_mandatory, det_penalty = extract_mandatory_penalty_signal(full_text)
    penalty_credit = raw_penalty if raw_penalty is not None else det_penalty
    is_mandatory = bool(raw_data.get("is_mandatory", False)) or det_mandatory or (
        penalty_credit is not None and penalty_credit < 0
    )
    if is_mandatory and not award:
        if penalty_credit is not None and penalty_credit < 0:
            award = f"Hoạt động bắt buộc (bỏ lỡ bị trừ {abs(penalty_credit)} điểm rèn luyện)"
        else:
            award = "Hoạt động bắt buộc theo quy chế"

    return ExtractedEventDraft(
        source_id=item.source_id,
        classification=cls,
        reason=str(raw_data.get("reason") or "extracted").strip(),
        title=title,
        description=desc,
        keywords=keywords,
        is_online=is_online,
        reg_start_datetime=reg_start,
        reg_end_datetime=reg_end,
        event_start_datetime=ev_start,
        event_end_datetime=ev_end,
        location=location,
        fee=fee,
        target_audience=audiences,
        eligible_schools=raw_schools_list,
        eligible_faculties=raw_faculties_list,
        topic=topics,
        format=formats,
        award=award,
        organizer=organizer,
        registration_url=reg_url,
        post_url=item.post_url,
        images_url=list(item.images_url),
        is_mandatory=is_mandatory,
        penalty_credit=penalty_credit,
        extraction_method=method,
    )


def heuristic_extract_item(item: RawIngestionItem) -> ExtractedEventDraft:
    """Full deterministic offline extractor when no LLM API keys are available."""
    gate = reason_about_post(item.content, subject=item.subject)
    if not gate.is_candidate:
        return ExtractedEventDraft(
            source_id=item.source_id,
            classification="not_event",
            reason=gate.reason,
            post_url=item.post_url,
            images_url=list(item.images_url),
            extraction_method="heuristic",
        )

    cls = infer_lifecycle_classification(item.full_text, None)
    return sanitize_and_enrich_draft(
        {"classification": cls, "reason": f"heuristic_fallback ({gate.reason})"},
        item=item,
        method="heuristic",
    )
