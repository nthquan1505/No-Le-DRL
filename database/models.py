"""Domain models backed strictly by `drl_database.db` (`DRLDatabaseManager`).

Legacy `webapp.db` and `rss_bot.db` SQLAlchemy tables have been retired; all persistent
records map to the 6 canonical tables in `SYSTEM_ARCHITECTURE.md`:
`events`, `users`, `event_subscription`, `fanpages`, `notifications`, and `rubric`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import json
import re
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse
import uuid

from config import LOCAL_TIMEZONE
from .drl_db_manager import (
    DEFAULT_PROGRAM,
    decode_json_list,
    infer_event_semester,
    normalize_program,
    parse_event_category,
)


def local_now() -> datetime:
    return datetime.now(LOCAL_TIMEZONE)


def local_now_iso() -> str:
    return local_now().isoformat()


def ensure_local_tz(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=LOCAL_TIMEZONE)
    return dt.astimezone(LOCAL_TIMEZONE)


def _to_iso_str(val: Any) -> Optional[str]:
    if val is None:
        return None
    if isinstance(val, datetime):
        dt = ensure_local_tz(val)
        return dt.isoformat() if dt else None
    text = str(val).strip()
    return text or None


def _derive_slug_from_fb_url(raw_url: str) -> str:
    """Derive a deterministic file-safe slug from a Facebook fanpage URL."""
    u = (raw_url or "").strip()
    if not u:
        return "unknown"
    if not u.startswith(("http://", "https://")):
        if "facebook.com" in u or "fb.com" in u:
            u = "https://" + u
        else:
            return re.sub(r"[^a-zA-Z0-9._-]", "", u.strip("/")) or "unknown"

    parsed = urlparse(u)
    path = parsed.path.strip("/")
    if path == "profile.php":
        qs = parse_qs(parsed.query)
        page_id = qs.get("id", ["unknown"])[0]
        return f"profile_{page_id}"

    parts = [p for p in path.split("/") if p]
    if not parts:
        return "unknown"
    if parts[0] in ("pages", "people") and len(parts) >= 3:
        slug = f"{parts[1]}_{parts[2]}"
    else:
        slug = parts[0]
    return re.sub(r"[^a-zA-Z0-9._-]", "_", slug) or "unknown"


@dataclass
class User:
    """Client user record (`users` table in `drl_database.db`)."""

    user_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    username: str = ""
    password: str = ""
    email: Optional[str] = None
    school_id: Optional[int] = 1
    faculty: Optional[str] = None
    program: str = DEFAULT_PROGRAM
    default_coordinate: Optional[str] = None
    start_year: int = 2025
    weights: List[float] = field(default_factory=lambda: [0.25, 0.25, 0.25, 0.25])
    credits: List[int] = field(default_factory=lambda: [0, 0, 0, 0, 0])
    preferred_topics: List[str] = field(default_factory=list)
    preferred_formats: List[str] = field(default_factory=list)
    target_score: Optional[int] = None
    penalty_points: int = 0
    manual_penalty: int = 0

    @property
    def id(self) -> str:
        return self.user_id

    @property
    def client_id(self) -> str:
        return self.username

    @classmethod
    def from_db_row(cls, row: Dict[str, Any]) -> "User":
        weights = [float(x) for x in decode_json_list(row.get("weights"), [0.25, 0.25, 0.25, 0.25])]
        credits = [int(x) for x in decode_json_list(row.get("credits"), [0, 0, 0, 0, 0])]
        topics = [str(x) for x in decode_json_list(row.get("preferred_topics"), []) if str(x).strip()]
        formats = [str(x) for x in decode_json_list(row.get("preferred_formats"), []) if str(x).strip()]
        return cls(
            user_id=str(row.get("user_id") or ""),
            username=str(row.get("username") or row.get("user_id") or ""),
            password=str(row.get("password") or ""),
            email=row.get("email"),
            school_id=int(row["school_id"]) if row.get("school_id") is not None else None,
            faculty=str(row["faculty"]).strip() if row.get("faculty") is not None and str(row["faculty"]).strip() else None,
            program=normalize_program(row.get("program")),
            default_coordinate=row.get("default_coordinate"),
            start_year=int(row.get("start_year") or 2025),
            weights=weights,
            credits=credits,
            preferred_topics=topics,
            preferred_formats=formats,
            target_score=int(row["target_score"]) if row.get("target_score") is not None else None,
            penalty_points=min(0, int(row.get("penalty_points") or 0)),
            manual_penalty=min(0, int(row.get("manual_penalty") or 0)),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "user_id": self.user_id,
            "username": self.username,
            "email": self.email,
            "school_id": self.school_id,
            "faculty": self.faculty,
            "program": normalize_program(self.program),
            "default_coordinate": self.default_coordinate,
            "start_year": self.start_year,
            "weights": list(self.weights),
            "credits": list(self.credits),
            "preferred_topics": list(self.preferred_topics),
            "preferred_formats": list(self.preferred_formats),
            "target_score": self.target_score,
            "penalty_points": min(0, int(self.penalty_points or 0)),
            "manual_penalty": min(0, int(self.manual_penalty or 0)),
        }


def _extract_organizer(sources: Optional[str]) -> str:
    text = str(sources or "").strip()
    if not text:
        return ""
    m = re.search(r"\borganizer\s*:\s*(.+)$", text, re.IGNORECASE)
    return m.group(1).strip() if m else text


@dataclass
class EventRecord:
    """Event record (`events` table in `drl_database.db`)."""

    event_id: int = 0
    title: str = ""
    description: str = ""
    keywords: List[str] = field(default_factory=list)
    is_online: bool = False
    is_cancelled: bool = False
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
    registration_url: Optional[str] = None
    created_at: str = field(default_factory=local_now_iso)
    updated_at: str = field(default_factory=local_now_iso)
    sources: str = ""
    post_url: Optional[str] = None
    images_url: List[str] = field(default_factory=list)
    category: Optional[str] = None
    min_credit: Optional[int] = None
    is_mandatory: bool = False
    penalty_credit: int = 0
    semester: Optional[str] = None
    parent_event_id: Optional[int] = None

    @property
    def id(self) -> int:
        return self.event_id

    @property
    def organizer(self) -> str:
        return _extract_organizer(self.sources)

    @property
    def source_type(self) -> str:
        low = (self.sources or "").lower()
        return "email" if "email" in low and "facebook" not in low else (self.sources or "facebook")

    @property
    def registration(self) -> Optional[str]:
        return self.registration_url

    @classmethod
    def from_db_row(cls, row: Dict[str, Any]) -> "EventRecord":
        return cls(
            event_id=int(row.get("event_id") or 0),
            title=str(row.get("title") or ""),
            description=str(row.get("description") or ""),
            keywords=[str(x) for x in decode_json_list(row.get("keywords"), []) if str(x).strip()],
            is_online=bool(row.get("is_online", False)),
            is_cancelled=bool(row.get("is_cancelled", False)),
            reg_start_datetime=row.get("reg_start_datetime"),
            reg_end_datetime=row.get("reg_end_datetime"),
            event_start_datetime=row.get("event_start_datetime"),
            event_end_datetime=row.get("event_end_datetime"),
            location=str(row.get("location") or ""),
            coordinate=row.get("coordinate"),
            fee=str(row.get("fee") or ""),
            target_audience=[str(x) for x in decode_json_list(row.get("target_audience"), []) if str(x).strip()],
            eligible_schools=[str(x) for x in decode_json_list(row.get("eligible_schools"), []) if str(x).strip()],
            eligible_faculties=[str(x) for x in decode_json_list(row.get("eligible_faculties"), []) if str(x).strip()],
            topic=[str(x) for x in decode_json_list(row.get("topic"), []) if str(x).strip()],
            format=[str(x) for x in decode_json_list(row.get("format"), []) if str(x).strip()],
            award=str(row.get("award") or ""),
            registration_url=row.get("registration_url"),
            created_at=str(row.get("created_at") or local_now_iso()),
            updated_at=str(row.get("updated_at") or local_now_iso()),
            sources=str(row.get("sources") or ""),
            post_url=row.get("post_url"),
            images_url=[str(x) for x in decode_json_list(row.get("images_url"), []) if str(x).strip()],
            category=str(row["category"]).strip() if row.get("category") is not None and str(row["category"]).strip() else None,
            min_credit=int(row["min_credit"]) if row.get("min_credit") is not None else None,
            is_mandatory=bool(row.get("is_mandatory", False)),
            penalty_credit=min(0, int(row.get("penalty_credit") or 0)),
            semester=(
                str(row["semester"]).strip()
                if row.get("semester") is not None and str(row["semester"]).strip()
                else infer_event_semester(row)
            ),
            parent_event_id=int(row["parent_event_id"]) if row.get("parent_event_id") is not None else None,
        )

    def to_dict(self) -> Dict[str, Any]:
        cat_tags = list(self.topic)
        maj_cat, sub_cat = parse_event_category(self.category)
        if maj_cat is not None:
            cat_tags = [f"C{maj_cat}", *cat_tags]
        elif self.category:
            cat_tags = [str(self.category), *cat_tags]
        return {
            "event_id": self.event_id,
            "title": self.title,
            "description": self.description,
            "organizer": self.organizer,
            "keywords": list(self.keywords),
            "is_online": bool(self.is_online),
            "is_cancelled": bool(self.is_cancelled),
            "event_start_datetime": self.event_start_datetime,
            "reg_start_datetime": self.reg_start_datetime,
            "reg_end_datetime": self.reg_end_datetime,
            "event_end_datetime": self.event_end_datetime,
            "location": self.location,
            "coordinate": self.coordinate,
            "source_type": self.source_type,
            "sources": self.sources,
            "created_at": _to_iso_str(self.created_at),
            "updated_at": _to_iso_str(self.updated_at),
            "fee": self.fee,
            "target_audience": list(self.target_audience),
            "eligible_schools": list(self.eligible_schools),
            "eligible_faculties": list(self.eligible_faculties),
            "topic": list(self.topic),
            "award": self.award,
            "registration": self.registration_url,
            "registration_url": self.registration_url,
            "category": cat_tags,
            "rubric_category": self.category,
            "rubric_item_id": sub_cat,
            "min_credit": self.min_credit,
            "is_mandatory": bool(self.is_mandatory),
            "penalty_credit": min(0, int(self.penalty_credit or 0)),
            "semester": self.semester,
            "parent_event_id": self.parent_event_id,
            "format": list(self.format),
            "post_url": self.post_url,
            "images_url": list(self.images_url),
        }


@dataclass
class EventSubscription:
    """Subscription record (`event_subscription` table in `drl_database.db`)."""

    user_id: str = ""
    event_id: int = 0
    gain: Optional[float] = None
    fit: Optional[float] = None
    interested: Optional[float] = None
    urgency: Optional[float] = None
    role: str = "participant"
    status: str = "interested"
    credit: Optional[int] = None
    penalty_credit: int = 0
    other_awards: str = ""
    semester: Optional[str] = None
    event: Optional[EventRecord] = None

    @classmethod
    def from_db_row(cls, row: Dict[str, Any], event: Optional[EventRecord] = None) -> "EventSubscription":
        return cls(
            user_id=str(row.get("user_id") or ""),
            event_id=int(row.get("event_id") or 0),
            gain=float(row["gain"]) if row.get("gain") is not None else None,
            fit=float(row["fit"]) if row.get("fit") is not None else None,
            interested=float(row["interested"]) if row.get("interested") is not None else None,
            urgency=float(row["urgency"]) if row.get("urgency") is not None else None,
            role=str(row.get("role") or "participant"),
            status=str(row.get("status") or "interested"),
            credit=int(row["credit"]) if row.get("credit") is not None else None,
            penalty_credit=min(0, int(row.get("penalty_credit") or 0)),
            other_awards=str(row.get("other_awards") or ""),
            semester=str(row["semester"]).strip() if row.get("semester") is not None and str(row["semester"]).strip() else None,
            event=event,
        )

    def to_dict(self, include_event: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "user_id": self.user_id,
            "event_id": self.event_id,
            "gain": self.gain,
            "fit": self.fit,
            "interested": self.interested,
            "urgency": self.urgency,
            "role": self.role,
            "status": self.status,
            "progress": self.status,
            "audience": self.role,
            "evidence": self.other_awards,
            "credit": self.credit,
            "penalty_credit": min(0, int(self.penalty_credit or 0)),
            "other_awards": self.other_awards,
            "semester": self.semester,
        }
        if include_event and self.event is not None:
            data["event"] = self.event.to_dict()
        return data


@dataclass
class Fanpage:
    """Tracked Facebook fanpage record (`fanpages` table in `drl_database.db`)."""

    fanpage_id: int = 0
    fanpage_name: str = ""
    facebook_url: str = ""
    number_of_events: int = 0
    last_checked_at: Optional[datetime] = None

    @property
    def id(self) -> int:
        return self.fanpage_id

    @property
    def name(self) -> str:
        return self.fanpage_name

    @name.setter
    def name(self, value: str) -> None:
        self.fanpage_name = value

    @property
    def url(self) -> str:
        return self.facebook_url

    @property
    def slug(self) -> str:
        return _derive_slug_from_fb_url(self.facebook_url)

    @property
    def is_active(self) -> bool:
        return True

    @classmethod
    def from_db_row(cls, row: Dict[str, Any]) -> "Fanpage":
        return cls(
            fanpage_id=int(row.get("fanpage_id") or 0),
            fanpage_name=str(row.get("fanpage_name") or ""),
            facebook_url=str(row.get("facebook_url") or ""),
            number_of_events=int(row.get("number_of_events") or 0),
        )

    def to_dict(self) -> Dict[str, Any]:
        last_checked = ensure_local_tz(self.last_checked_at)
        slug = self.slug
        display_name = self.fanpage_name or slug
        return {
            "fanpage_id": self.fanpage_id,
            "fanpage_name": display_name,
            "facebook_url": self.facebook_url,
            "number_of_events": self.number_of_events,
            "id": self.fanpage_id,
            "url": self.facebook_url,
            "slug": slug,
            "name": display_name,
            "is_active": True,
            "last_checked_at": last_checked.isoformat() if last_checked else None,
            "rss_file": f"feeds/{slug}.xml",
        }


@dataclass
class UserSubscription:
    """Compatibility fanpage subscription DTO."""

    id: int = 0
    client_id: str = ""
    fanpage_id: int = 0
    created_at: datetime = field(default_factory=local_now)


@dataclass
class Post:
    """Transient scraped post DTO passed between scraper, extractor, and WebSocket UI."""

    id: int = 0
    post_id: str = ""
    fanpage_id: int = 0
    post_url: str = ""
    content: str = ""
    media_urls_json: str = "[]"
    published_at: datetime = field(default_factory=local_now)
    scraped_at: datetime = field(default_factory=local_now)
    fanpage: Optional[Fanpage] = None

    @property
    def media_urls(self) -> List[str]:
        try:
            return json.loads(self.media_urls_json)
        except Exception:
            return []

    @media_urls.setter
    def media_urls(self, urls: List[str]) -> None:
        self.media_urls_json = json.dumps(list(urls or []), ensure_ascii=False)

    def to_dict(self) -> Dict[str, Any]:
        pub_dt = ensure_local_tz(self.published_at)
        scr_dt = ensure_local_tz(self.scraped_at)
        fp = self.fanpage
        return {
            "id": self.id,
            "post_id": self.post_id,
            "fanpage_id": self.fanpage_id,
            "fanpage_name": (fp.name or fp.slug) if fp else None,
            "fanpage_url": fp.url if fp else None,
            "post_url": self.post_url,
            "content": self.content,
            "media_urls": self.media_urls,
            "published_at": pub_dt.isoformat() if pub_dt else None,
            "scraped_at": scr_dt.isoformat() if scr_dt else None,
        }


@dataclass
class PostAnalysis:
    """Compatibility DTO for post analysis status."""

    id: int = 0
    post_id: str = ""
    fanpage_id: int = 0
    is_event: bool = False
    event_json: str = "{}"
    analyzed_at: datetime = field(default_factory=local_now)


@dataclass
class EmailMessage:
    """Transient / JSON-logged email inbox DTO."""

    id: int = 0
    message_id: str = ""
    client_id: str = "anonymous"
    subject: str = ""
    sender: Optional[str] = None
    content: str = ""
    media_urls_json: str = "[]"
    received_at: datetime = field(default_factory=local_now)
    ingested_at: datetime = field(default_factory=local_now)
    status: str = "pending"
    is_event: bool = False
    event_id: Optional[int] = None
    changes_json: str = "{}"
    analysis_json: str = "{}"

    @property
    def media_urls(self) -> List[str]:
        try:
            return json.loads(self.media_urls_json)
        except Exception:
            return []

    def to_dict(self) -> Dict[str, Any]:
        rec_dt = ensure_local_tz(self.received_at)
        ing_dt = ensure_local_tz(self.ingested_at)
        try:
            changes = json.loads(self.changes_json or "{}")
        except Exception:
            changes = {}
        try:
            analysis = json.loads(self.analysis_json or "{}")
        except Exception:
            analysis = {}
        return {
            "id": self.id,
            "message_id": self.message_id,
            "client_id": self.client_id,
            "subject": self.subject,
            "sender": self.sender,
            "content": self.content,
            "media_urls": self.media_urls,
            "received_at": rec_dt.isoformat() if rec_dt else None,
            "ingested_at": ing_dt.isoformat() if ing_dt else None,
            "status": self.status,
            "is_event": self.is_event,
            "event_id": self.event_id,
            "changes": changes,
            "event": analysis if self.is_event else None,
        }
