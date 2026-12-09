"""Data contracts and controlled vocabularies for `[EXT]` (`src/extraction`)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import hashlib
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence
import unicodedata
from zoneinfo import ZoneInfo

from database import now_iso_utc7, to_iso_utc7
from database.drl_db_manager import infer_semester_end_datetime, infer_semester_label
from .eligibility import ALLOWED_FACULTIES, ALLOWED_SCHOOLS

try:
    UTC7 = ZoneInfo("Asia/Ho_Chi_Minh")
except Exception:
    UTC7 = timezone(timedelta(hours=7))

SourceChannel = Literal["facebook", "email", "manual"]
EventClassification = Literal[
    "new_or_active_event",
    "event_update",
    "event_cancellation",
    "not_event",
]
ExtractionMethod = Literal["prefilter", "gemini", "groq", "heuristic"]
PersistenceAction = Literal[
    "created",
    "updated",
    "cancelled",
    "duplicate",
    "ignored",
    "skipped_seen",
    "error",
]

# Controlled vocabularies aligned with downstream CLF, CRD, and RCM modules
ALLOWED_TOPICS: dict[str, str] = {
    # 1. Học thuật, Khoa học & Đổi mới
    "học thuật": "kiến thức nền tảng trên giảng đường, ôn tập môn học, phương pháp học tập và trao đổi chuyên môn học phần.",
    "nghiên cứu khoa học": "thực hiện đề tài nghiên cứu (NCKH), công bố bài báo khoa học, phương pháp luận nghiên cứu và giải thưởng học thuật.",
    "khởi nghiệp": "ý tưởng kinh doanh, gọi vốn (pitching), xây dựng mô hình kinh doanh (startup) và kết nối hệ sinh thái khởi nghiệp.",
    "đổi mới sáng tạo": "sáng chế kỹ thuật, giải pháp công nghệ mới, cải tiến quy trình và ứng dụng sáng tạo giải quyết vấn đề thực tiễn.",

    # 2. Công nghệ thông tin & Kỹ thuật
    "lập trình": "thuật toán, cấu trúc dữ liệu, phát triển phần mềm, lập trình web/mobile/game và kỹ thuật phần mềm.",
    "AI": "AI, học máy (Machine Learning), khoa học dữ liệu (Data Science), thị giác máy tính và xử lý ngôn ngữ tự nhiên.",
    "an toàn thông tin": "bảo mật hệ thống, phòng thủ mạng, mật mã học, kiểm thử xâm nhập (CTF) và an ninh mạng.",
    "điện tử - viễn thông": "thiết kế vi mạch (IC), hệ thống nhúng, IoT, robot, tự động hóa và kỹ thuật truyền thông.",

    # 3. Khoa học tự nhiên & Môi trường
    "toán học": "toán ứng dụng, giải tích, đại số, xác suất thống kê, tối ưu hóa và mô hình hóa toán học.",
    "vật lý": "vật lý ứng dụng, cơ học, quang học, thiên văn học, vật liệu mới và kỹ thuật hạt nhân.",
    "hóa học": "hóa phân tích, hóa dược, công nghệ vật liệu, hóa học xanh và thực hành phòng thí nghiệm.",
    "sinh học": "công nghệ sinh học, vi sinh, di truyền học, sinh thái học, bảo tồn đa dạng sinh học và y sinh.",
    "môi trường": "khoa học môi trường, biến đổi khí hậu, năng lượng tái tạo, quản lý tài nguyên và lối sống xanh.",

    # 4. Kinh tế, Xã hội & Ngôn ngữ
    "kinh tế - kinh doanh": "tài chính, ngân hàng, kế toán, kiểm toán, quản trị kinh doanh, marketing và thương mại điện tử.",
    "tiếng anh": "giao tiếp tiếng Anh, tranh biện tiếng Anh, luyện thi chứng chỉ (IELTS, TOEIC) và học thuật bằng tiếng Anh.",
    "ngoại ngữ khác": "ngôn ngữ và văn hóa Nhật, Hàn, Trung, Pháp, Đức và kỹ năng biên phiên dịch đa ngôn ngữ.",
    "pháp luật": "kiến thức pháp luật, quyền và nghĩa vụ công dân, an toàn giao thông, phòng cháy chữa cháy và luật an ninh mạng.",
    "chính trị - xã hội": "thời sự xã hội, lịch sử dân tộc, tư tưởng Hồ Chí Minh, chủ quyền biển đảo và định hướng công dân.",
    "công tác đoàn - đảng": "lý luận chính trị, phát triển Đảng viên mới, nghiệp vụ công tác thanh niên và sinh hoạt tổ chức Đoàn - Hội.",

    # 5. Phát triển bản thân & Nghề nghiệp
    "kỹ năng mềm": "giao tiếp, thuyết trình, làm việc nhóm, quản lý thời gian, tư duy phản biện và lãnh đạo bản thân.",
    "kỹ năng số": "tin học văn phòng, thiết kế cơ bản, khai thác công cụ số, ứng dụng AI trong học tập và làm việc.",
    "hướng nghiệp": "định hướng lộ trình nghề nghiệp, khám phá ngành nghề, kỹ năng viết CV và phỏng vấn tuyển dụng.",
    "việc làm và thực tập": "cơ hội tuyển dụng trực tiếp, chương trình thực tập sinh (Internship) và kết nối nhà tuyển dụng.",

    # 6. Cộng đồng, Tình nguyện & Sức khỏe
    "cộng đồng": "phục vụ lợi ích chung tại trường học và địa phương, cải tạo cảnh quan, điều phối giao thông và hỗ trợ tân sinh viên.",
    "thiện nguyện": "chăm sóc, quyên góp và hỗ trợ vật chất/tinh thần cho người yếu thế, mái ấm, vùng thiên tai và sinh viên khó khăn.",
    "y tế": "chăm sóc sức khỏe cộng đồng, hiến máu nhân đạo, sơ cấp cứu, phòng chống dịch bệnh và y học dự phòng.",
    "sức khỏe thể chất": "dinh dưỡng, rèn luyện thể lực, phòng chống tác hại chất kích thích và chăm sóc sức khỏe sinh sản.",
    "sức khỏe tinh thần": "quản lý căng thẳng (stress), cân bằng cảm xúc, phòng chống trầm cảm học đường và tham vấn tâm lý.",

    # 7. Văn hóa, Nghệ thuật & Giải trí
    "âm nhạc": "ca hát, biểu diễn nhạc cụ, sáng tác nhạc, giao lưu Acoustic và thưởng thức âm nhạc.",
    "vũ đạo và sân khấu": "nhảy hiện đại, múa dân gian, kịch nói, diễn xuất và nghệ thuật biểu diễn sân khấu.",
    "mỹ thuật và thiết kế": "hội họa, vẽ tranh, thiết kế đồ họa (poster, nhận diện), điêu khắc và thủ công mỹ nghệ.",
    "nhiếp ảnh và làm phim": "chụp ảnh nghệ thuật, phóng sự ảnh, quay dựng video, sản xuất phim ngắn và sáng tạo nội dung số.",
    "văn học và viết lách": "sáng tác thơ, tản văn, truyện ngắn, báo chí sinh viên và văn hóa đọc sách.",
    "văn hóa truyền thống": "bản sắc văn hóa dân tộc, di sản văn hóa, trò chơi dân gian và truyền thống lịch sử nhà trường.",
    "hội nhập quốc tế": "giao lưu văn hóa đa quốc gia, trao đổi sinh viên quốc tế và kỹ năng công dân toàn cầu.",

    # 8. Thể thao & Trò chơi
    "thể thao đồng đội": "bóng đá, bóng chuyền, bóng rổ, kéo co và các môn vận động phối hợp tập thể.",
    "thể thao cá nhân": "cầu lông, bóng bàn, bơi lội, điền kinh, chạy bộ, võ thuật và thể hình.",
    "thể thao trí tuệ": "cờ vua, cờ tướng, giải Rubik, giải mật thư, Sudoku và các trò chơi chiến thuật tư duy.",
    "thể thao điện tử": "Esports đối kháng như Liên Quân Mobile, Valorant, Liên Minh Huyền Thoại, FC Online.",
    "giải trí và đố vui": "đố vui kiến thức tổng hợp, Board Game, giao lưu gắn kết và các hoạt động giải trí nhẹ nhàng.",

    # 9. Quyền lợi & Đời sống sinh viên
    "học bổng và tài chính": "học bổng khuyến khích học tập, học bổng doanh nghiệp, miễn giảm học phí và hỗ trợ tín dụng sinh viên.",
    "thi đua và danh hiệu": "xét chọn danh hiệu Sinh viên 5 tốt, Thanh niên tiên tiến làm theo lời Bác và tuyên dương thành tích."
}
# ALLOWED_TOPICS: tuple[str, ...] = (
#     "học thuật",
#     "khoa học",
#     "lập trình",
#     "AI",
#     "hướng nghiệp",
#     "kỹ năng",
#     "cộng đồng",
#     "thiện nguyện",
#     "quyên góp",
#     "thể thao",
#     "văn nghệ",
#     "pháp luật",
#     "chính trị - xã hội",
#     "hội nhập",
#     "khởi nghiệp",
# )

ALLOWED_FORMATS: dict[str, str] = {
    # 1. Hình thức Truyền đạt & Thảo luận
    "workshop": "buổi thực hành chuyên đề ngắn hạn, người tham gia trực tiếp thao tác công cụ hoặc giải quyết bài tập dưới sự hướng dẫn.",
    "seminar": "hội thảo chuyên đề học thuật hoặc nghiên cứu, tập trung trình bày báo cáo chuyên sâu và phản biện khoa học.",
    "talkshow": "buổi trò chuyện giao lưu cởi mở giữa khách mời, người dẫn chương trình và khán giả theo phong cách gần gũi.",
    "tọa đàm": "buổi thảo luận đối thoại đa chiều giữa các chuyên gia, nhà quản lý và sinh viên để phân tích một vấn đề cụ thể.",
    "hội nghị": "sự kiện chính thức quy mô lớn nhằm tổng kết công tác, triển khai nghị quyết, đại hội hoặc báo cáo khoa học cấp trường.",
    "diễn đàn": "không gian mở để sinh viên trực tiếp phát biểu ý kiến, tranh luận và đề xuất sáng kiến cho nhà trường hoặc xã hội.",
    "tập huấn": "khóa huấn luyện nghiệp vụ, kỹ năng thực hành ngắn ngày có giáo trình và bài kiểm tra/đánh giá đầu ra.",
    "lớp học": "chuỗi buổi giảng dạy có hệ thống kiến thức (lớp ôn tập, lớp cảm tình Đảng, lớp kỹ năng) diễn ra theo lịch cố định.",
    "sinh hoạt chuyên đề": "buổi sinh hoạt định kỳ của chi đoàn, chi hội hoặc CLB tập trung vào một chủ điểm thảo luận nội bộ.",

    # 2. Hình thức Tranh tài & Vận động
    "cuộc thi": "sân chơi tranh tài có thể lệ, vòng loại, chấm điểm bởi ban giám khảo và trao giải thưởng xếp hạng.",
    "hackathon": "cuộc thi chế tạo sản phẩm hoặc giải bài toán công nghệ cường độ cao diễn ra liên tục trong 24h - 48h.",
    "hội thao": "sự kiện thi đấu thể dục thể thao tổng hợp nhiều bộ môn diễn ra đồng thời trong một khoảng thời gian.",
    "hội diễn": "sự kiện biểu diễn và chấm điểm các tiết mục nghệ thuật sân khấu giữa các đơn vị lớp, khoa hoặc CLB.",
    "giải đấu": "hệ thống các trận thi đấu đối kháng (thể thao hoặc Esports) phân chia bảng đấu, vòng loại trực tiếp hoặc tính điểm.",
    "giải chạy": "hoạt động chạy bộ (Marathon, việt dã) tổ chức tập trung tại cung đường thực tế hoặc ghi nhận qua ứng dụng trực tuyến.",
    "thử thách": "chuỗi nhiệm vụ diễn ra trong nhiều ngày (challenge) yêu cầu người tham gia duy trì thực hiện và báo cáo tiến độ.",

    # 3. Hình thức Sự kiện & Trải nghiệm thực tế
    "ngày hội": "sự kiện quy mô lớn kết hợp nhiều không gian hoạt động cùng lúc (gian hàng trưng bày, trò chơi, tư vấn, sân khấu).",
    "triển lãm": "không gian trưng bày các sản phẩm nghiên cứu, đồ án, tác phẩm nghệ thuật hoặc ấn phẩm để người tham dự tự do tham quan.",
    "tham quan thực tế": "chuyến đi đến doanh nghiệp (Company Tour), nhà máy, bảo tàng, di tích hoặc phòng thí nghiệm ngoài giảng đường.",
    "cắm trại": "hoạt động dã ngoại tập trung ngoài trời hoặc qua đêm, kết hợp dựng trại, trò chơi lớn và sinh hoạt tập thể.",
    "đêm nhạc": "chương trình biểu diễn âm nhạc phục vụ khán giả thưởng thức (Acoustic, Concert, Gala âm nhạc).",
    "lễ tuyên dương": "sự kiện nghi thức trang trọng nhằm vinh danh và trao thưởng cho các cá nhân, tập thể đạt thành tích.",

    # 4. Hình thức Hành động cộng đồng & Đóng góp
    "chiến dịch": "đợt hoạt động quy mô lớn, có tính tổ chức cao, diễn ra tập trung trong nhiều ngày tại địa bàn cụ thể (Mùa hè xanh, Xuân tình nguyện).",
    "hoạt động tình nguyện": "hoạt động đóng góp sức lực trực tiếp tại chỗ (dọn dẹp vệ sinh, điều phối giao thông, hỗ trợ sự kiện) trong thời gian ngắn.",
    "hiến máu": "hoạt động đăng ký và tham gia hiến máu nhân đạo tại các điểm tiếp nhận máu lưu động hoặc bệnh viện.",
    "quyên góp": "hoạt động đóng góp hiện vật (sách, quần áo, nhu yếu phẩm) hoặc tài chính thông qua điểm tiếp nhận hoặc chuyển khoản.",

    # 5. Hình thức Nhân sự, Hành chính & Đánh giá
    "tuyển cộng tác viên": "đợt đăng ký và phỏng vấn chọn nhân sự hỗ trợ vận hành (hậu cần, truyền thông, lễ tân) cho một sự kiện.",
    "tuyển thành viên": "đợt tuyển quân định kỳ (nộp đơn, phỏng vấn) để gia nhập các câu lạc bộ, đội, nhóm hoặc ban chuyên môn.",
    "tuyển ban tổ chức": "đợt tuyển chọn nhân sự nòng cốt tham gia lập kế hoạch và điều hành toàn diện một chương trình.",
    "khảo sát": "hình thức điền biểu mẫu trực tuyến (Google Form, cổng thông tin) để thu thập ý kiến hoặc đánh giá chất lượng.",
    "nộp hồ sơ": "hình thức chuẩn bị và nộp minh chứng, giấy tờ (trực tuyến hoặc bản cứng) để xét duyệt danh hiệu, học bổng.",

    # 6. Không gian & Phương thức triển khai
    "online": "tổ chức hoàn toàn trên môi trường mạng qua Zoom, Google Meet, website hoặc nền tảng mạng xã hội.",
    "offline": "tổ chức trực tiếp tại giảng đường, hội trường, khuôn viên trường hoặc địa điểm thực tế.",
    "hybrid": "tổ chức kết hợp đồng thời hai hình thức tham dự trực tiếp tại địa điểm và phát sóng trực tuyến.",

    # 7. Cấu trúc đối tượng tham gia
    "cá nhân": "người tham gia đăng ký, thực hiện nhiệm vụ hoặc dự thi độc lập với tư cách cá nhân.",
    "đồng đội": "người tham gia bắt buộc hoặc được khuyến khích lập nhóm/đội thi từ 2 người trở lên để cùng thực hiện."
}
# ALLOWED_FORMATS: tuple[str, ...] = (
#     "workshop",
#     "seminar",
#     "talkshow",
#     "tọa đàm",
#     "hội nghị",
#     "cuộc thi",
#     "ngày hội",
#     "tình nguyện",
#     "hiến máu",
#     "khảo sát",
#     "triển lãm",
#     "tham quan",
#     "tuyển cộng tác viên",
#     "online",
#     "offline",
#     "cá nhân",
#     "đồng đội",
# )


def coerce_utc7_datetime(value: Any) -> datetime:
    """Coerce datetime, ISO string, or epoch into a timezone-aware UTC+7 `datetime`."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC7)
        return value.astimezone(UTC7)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(float(value), tz=UTC7)
    if isinstance(value, str) and value.strip():
        s = value.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC7)
            return dt.astimezone(UTC7)
        except ValueError:
            pass
    return datetime.now(UTC7)


def _clean_str_list(items: Any) -> List[str]:
    if not items:
        return []
    if isinstance(items, str):
        items = [items]
    if not isinstance(items, Sequence):
        return []
    seen: set[str] = set()
    out: List[str] = []
    for raw in items:
        text = unicodedata.normalize("NFC", str(raw or "")).strip()
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


@dataclass(frozen=True)
class RawIngestionItem:
    """Channel-agnostic raw announcement passed from `ING` into `EXT`."""

    source_type: SourceChannel
    source_id: str
    source_name: str
    content: str
    published_at: datetime = field(default_factory=lambda: datetime.now(UTC7))
    subject: str = ""
    post_url: Optional[str] = None
    images_url: List[str] = field(default_factory=list)
    fanpage_id: Optional[int] = None

    @property
    def published_at_iso(self) -> str:
        return coerce_utc7_datetime(self.published_at).isoformat()

    @property
    def full_text(self) -> str:
        subj = unicodedata.normalize("NFC", (self.subject or "").strip())
        body = unicodedata.normalize("NFC", (self.content or "").strip())
        if subj and subj.lower() not in body.lower():
            return f"{subj}\n{body}".strip()
        return body

    @property
    def content_hash(self) -> str:
        payload = f"{self.source_type}|{self.source_id}|{self.full_text}|{'|'.join(self.images_url)}"
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @classmethod
    def from_scraped_post(
        cls,
        post: Mapping[str, Any],
        fanpage_name: str = "",
        fanpage_id: Optional[int] = None,
    ) -> "RawIngestionItem":
        raw_url = str(post.get("post_url") or "").strip() or None
        raw_id = str(post.get("post_id") or raw_url or "").strip()
        if not raw_id:
            raw_id = hashlib.sha1(str(post.get("content") or "").encode("utf-8")).hexdigest()[:16]
        source_label = (
            str(fanpage_name or post.get("fanpage_name") or post.get("author_name") or "").strip()
            or "Facebook Fanpage"
        )
        media = post.get("media_urls") or post.get("images_url") or []
        return cls(
            source_type="facebook",
            source_id=raw_id,
            source_name=source_label,
            content=unicodedata.normalize("NFC", str(post.get("content") or "")).strip(),
            published_at=coerce_utc7_datetime(post.get("published_at")),
            subject="",
            post_url=raw_url,
            images_url=_clean_str_list(media),
            fanpage_id=fanpage_id if fanpage_id is not None else post.get("fanpage_id"),
        )

    @classmethod
    def from_email(
        cls,
        content: str,
        subject: str = "",
        sender: str = "",
        message_id: Optional[str] = None,
        received_at: Optional[Any] = None,
        images_url: Optional[Sequence[str]] = None,
    ) -> "RawIngestionItem":
        norm_body = unicodedata.normalize("NFC", content or "").strip()
        norm_subj = unicodedata.normalize("NFC", subject or "").strip()
        msg_id = (message_id or "").strip()
        if not msg_id:
            digest = hashlib.sha1(f"{sender}|{norm_subj}|{norm_body}".encode("utf-8")).hexdigest()[:16]
            msg_id = f"email_{digest}"
        return cls(
            source_type="email",
            source_id=msg_id,
            source_name=(sender or "").strip() or "Email Inbox",
            content=norm_body,
            published_at=coerce_utc7_datetime(received_at),
            subject=norm_subj,
            post_url=None,
            images_url=_clean_str_list(images_url or []),
            fanpage_id=None,
        )


@dataclass
class PreFilterDecision:
    """Result of Stage-1 deterministic pre-filtering."""

    is_candidate: bool
    reason: str
    matched_signals: List[str] = field(default_factory=list)
    is_lifecycle_signal: bool = False


@dataclass
class ExtractedEventDraft:
    """Normalized extraction output ready for enrichment and DB deduplication."""

    source_id: str
    classification: EventClassification
    reason: str = ""
    title: str = ""
    description: str = ""
    keywords: List[str] = field(default_factory=list)
    is_online: bool = False
    reg_start_datetime: Optional[str] = None
    reg_end_datetime: Optional[str] = None
    event_start_datetime: Optional[str] = None
    event_end_datetime: Optional[str] = None
    location: str = ""
    coordinate: Optional[str] = None
    fee: str = ""
    target_audience: List[str] = field(default_factory=list)
    eligible_schools: List[str] = field(default_factory=list)
    eligible_faculties: List[str] = field(default_factory=list)
    topic: List[str] = field(default_factory=list)
    format: List[str] = field(default_factory=list)
    award: str = ""
    organizer: str = ""
    registration_url: Optional[str] = None
    sources: str = ""
    post_url: Optional[str] = None
    images_url: List[str] = field(default_factory=list)
    semester: Optional[str] = None
    parent_event_id: Optional[int] = None
    is_mandatory: bool = False
    penalty_credit: Optional[int] = None
    extraction_method: ExtractionMethod = "heuristic"

    @property
    def is_actionable_event(self) -> bool:
        return self.classification in (
            "new_or_active_event",
            "event_update",
            "event_cancellation",
        )

    def to_event_db_payload(self, is_cancelled: bool = False) -> Dict[str, Any]:
        """Build a clean column dict for `events` in `drl_database.db` (`category` & `min_credit` left None)."""
        now = now_iso_utc7()
        ev_start_iso = to_iso_utc7(self.event_start_datetime)
        reg_end_iso = to_iso_utc7(self.reg_end_datetime)
        reg_start_iso = to_iso_utc7(self.reg_start_datetime)
        sem = (self.semester or "").strip() or infer_semester_label(
            ev_start_iso or reg_end_iso or reg_start_iso or now
        )
        ev_end_iso = to_iso_utc7(self.event_end_datetime)
        if ev_end_iso is None and sem:
            sem_end = infer_semester_end_datetime(sem)
            if sem_end and (not ev_start_iso or sem_end >= ev_start_iso):
                ev_end_iso = sem_end
            elif ev_start_iso:
                ev_end_iso = f"{ev_start_iso[:10]}T23:59:00+07:00"
        return {
            "title": self.title.strip(),
            "description": self.description.strip(),
            "keywords": _clean_str_list(self.keywords),
            "is_online": bool(self.is_online),
            "is_cancelled": bool(is_cancelled),
            "reg_start_datetime": reg_start_iso,
            "reg_end_datetime": reg_end_iso,
            "event_start_datetime": ev_start_iso,
            "event_end_datetime": ev_end_iso,
            "location": self.location.strip(),
            "coordinate": self.coordinate,
            "fee": self.fee.strip(),
            "target_audience": _clean_str_list(self.target_audience),
            "eligible_schools": _clean_str_list(self.eligible_schools),
            "eligible_faculties": _clean_str_list(self.eligible_faculties),
            "topic": _clean_str_list(self.topic),
            "format": _clean_str_list(self.format),
            "award": self.award.strip(),
            "registration_url": self.registration_url,
            "created_at": now,
            "updated_at": now,
            "sources": self.sources.strip(),
            "post_url": self.post_url,
            "images_url": _clean_str_list(self.images_url),
            "category": None,
            "min_credit": None,
            "is_mandatory": bool(self.is_mandatory),
            "penalty_credit": min(0, int(self.penalty_credit or 0)),
            "semester": sem,
            "parent_event_id": self.parent_event_id,
        }


@dataclass
class ItemExtractionResult:
    """Outcome for a single ingested post or email."""

    source_id: str
    action: PersistenceAction
    classification: EventClassification
    extraction_method: ExtractionMethod
    reason: str
    event_id: Optional[int] = None
    changed_fields: List[str] = field(default_factory=list)
    notifications_created: int = 0
    qr_decoded_url: Optional[str] = None
    coordinate_reason: Optional[str] = None
    error: Optional[str] = None


@dataclass
class BatchExtractionSummary:
    """Aggregated outcome across a batch of ingested items."""

    total_items: int = 0
    prefilter_rejected: int = 0
    skipped_seen: int = 0
    llm_candidates: int = 0
    created: int = 0
    updated: int = 0
    cancelled: int = 0
    duplicates: int = 0
    ignored_not_event: int = 0
    errors: int = 0
    results: List[ItemExtractionResult] = field(default_factory=list)
