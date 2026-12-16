"""Student / Client (`U`) Dashboard, Subscription, Progress (`PRG`), Notification (`NTF`), & Evidence API.

Implements the end-to-end client workflow in `docs/SYSTEM_ARCHITECTURE.md` on `drl_database.db`:
- Step 1–3 (`POST /api/client/discover`): Combines active `events` with `SCH(U)` + `CRD(U)` + `RCM(U)` (`MMR`).
- Step 4 (`PATCH /api/client/profile`, `POST /api/client/subscriptions`): Saves `users.weights` and inserts
  `event_subscription` (`status = 'registered'` when `registration_url IS NULL`, else `'interested'`).
- Step 5–6 (`sync_user_lifecycle_and_notifications`): Generates idempotent `reg_start` & `event_start`
  reminders in `notifications` (`NTF(U)`), transitions started events to `'in_progress'`, and surfaces
  post-deadline / post-event confirmation prompts (`PRG(U)`).
- Step 7 (`PATCH /api/client/subscriptions/{event_id}`): Finalizes `'done'` events once via
  `finalize_completed_subscriptions()` (`CRD(U)`), updating `event_subscription.credit` & `users.credits`.
- Evidence Management: Stores PDF/PNG/JPG files (`<= 10 MB`) in `feeds/evidence/` and metadata in
  `event_subscription.other_awards`.
"""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import re
import shutil
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, unquote, urlparse
import uuid

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse

from config import FEEDS_DIR
from database import (
    DRLDatabaseManager,
    add_fanpage,
    decode_json_list,
    encode_json_list,
    get_drl_db,
    normalize_fb_url,
    now_iso_utc7,
)
from database.drl_db_manager import (
    PROGRAM_DAI_TRA,
    UTC7_TIMEZONE,
    infer_event_semester,
    infer_semester_label,
    normalize_program,
    parse_event_category,
    parse_program_strict,
)
from src.backend.recommendation_controller import get_prototype_service
from src.backend.runtime import manager, trigger_unified_scrape
from src.credit_calculation.credit_calculator import (
    DEFAULT_MAX_CREDIT,
    CreditCalculator,
    apply_subscription_penalty_for_status,
    finalize_completed_subscriptions,
    infer_rubric_item,
    normalize_role,
    sync_user_penalty_points,
)
from src.db_event_adapter import _extract_organizer_from_sources
from src.extraction.eligibility import (
    assess_user_eligibility,
    normalize_faculty_token,
    normalize_school_token,
)
from src.model import User, require_current_user
from src.notification import mark_notifications_read
from src.progress_tracking import VALID_SUBSCRIPTION_STATUSES, check_user_progress

router = APIRouter(tags=["student-dashboard"])

EVIDENCE_ROOT: Path = FEEDS_DIR / "evidence"
MAX_EVIDENCE_BYTES: int = 10 * 1024 * 1024  # 10 MB per file
ALLOWED_EVIDENCE_EXTS: Dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}

RUBRIC_CATEGORY_META: Tuple[Dict[str, Any], ...] = (
    {
        "category": 1,
        "code": "C1",
        "title": "Mục 1 · Ý thức học tập",
        "short_title": "Mục 1 · Học tập",
        "tag_label": "HỌC TẬP",
        "color": "#146C54",
    },
    {
        "category": 2,
        "code": "C2",
        "title": "Mục 2 · Chấp hành nội quy, quy chế",
        "short_title": "Mục 2 · Nội quy, quy chế",
        "tag_label": "NỘI QUY",
        "color": "#3C9A7E",
    },
    {
        "category": 3,
        "code": "C3",
        "title": "Mục 3 · Hoạt động chính trị, xã hội",
        "short_title": "Mục 3 · Hoạt động xã hội",
        "tag_label": "HOẠT ĐỘNG XÃ HỘI",
        "color": "#E8B84B",
    },
    {
        "category": 4,
        "code": "C4",
        "title": "Mục 4 · Ý thức công dân, cộng đồng",
        "short_title": "Mục 4 · Cộng đồng",
        "tag_label": "CỘNG ĐỒNG",
        "color": "#7B8FB2",
    },
    {
        "category": 5,
        "code": "C5",
        "title": "Mục 5 · Công tác lớp, đoàn thể",
        "short_title": "Mục 5 · Công tác đoàn thể",
        "tag_label": "ĐOÀN THỂ",
        "color": "#BA85A8",
    },
)


def _parse_iso_utc7(val: Any) -> Optional[datetime]:
    if not val or not isinstance(val, str):
        return None
    s = val.strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt.replace(tzinfo=UTC7_TIMEZONE) if dt.tzinfo is None else dt.astimezone(UTC7_TIMEZONE)
    except ValueError:
        return None


_SUB_STATUS_PRIORITY: Dict[str, int] = {
    "done": 5,
    "in_progress": 4,
    "registered": 3,
    "interested": 2,
    "missed": 1,
}


def _index_subscriptions_by_event(rows: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    """Index `event_subscription` rows by `event_id`, preferring highest-priority lifecycle status."""
    by_eid: Dict[int, Dict[str, Any]] = {}
    for s in rows:
        if s.get("event_id") is None:
            continue
        eid = int(s["event_id"])
        cur = by_eid.get(eid)
        if cur is None:
            by_eid[eid] = s
            continue
        new_p = _SUB_STATUS_PRIORITY.get(str(s.get("status") or "").strip().lower(), 0)
        cur_p = _SUB_STATUS_PRIORITY.get(str(cur.get("status") or "").strip().lower(), 0)
        if new_p > cur_p or (new_p == cur_p and int(s.get("credit") or 0) > int(cur.get("credit") or 0)):
            by_eid[eid] = s
    return by_eid


def _dedupe_event_penalty(subs: List[Dict[str, Any]]) -> int:
    """Sum missed `penalty_credit` at most once per distinct `event_id` across multi-role rows."""
    per_event: Dict[int, int] = {}
    for s in subs:
        if str(s.get("status") or "").strip().lower() != "missed":
            continue
        eid = s.get("event_id")
        if eid is None:
            continue
        pen = min(0, int(s.get("penalty_credit") or 0))
        if pen < 0:
            key = int(eid)
            if key not in per_event or pen < per_event[key]:
                per_event[key] = pen
    return sum(per_event.values())


def _is_subscription_done(sub_row: Optional[Dict[str, Any]]) -> bool:
    """Return True when the user's `event_subscription.status` marks the event as completed (`'done'`)."""
    return bool(sub_row and str(sub_row.get("status") or "").strip().lower() == "done")


def _semester_sort_key(label: str) -> Tuple[int, int, str]:
    m = re.match(r"^\s*HK\s*(\d+)\s*,\s*(\d{2,4})\s*[-–/]\s*(\d{2,4})\s*$", label, re.IGNORECASE)
    if m:
        term_no = int(m.group(1))
        y1 = int(m.group(2)) % 100
        return (y1, term_no, label)
    return (-1, -1, label)


def _is_event_ended(
    ev_row: Dict[str, Any],
    now_dt: datetime,
    *,
    program: Optional[str] = None,
) -> bool:
    """Return True if an event belongs to a strictly past semester or is past its end datetime (or start-day/deadline fallback when end is omitted)."""
    current_sem = infer_semester_label(now_dt, program=program)
    ev_sem = infer_event_semester(ev_row, program=program) or ""
    if current_sem and ev_sem:
        cur_key = _semester_sort_key(current_sem)
        ev_key = _semester_sort_key(ev_sem)
        if cur_key[0] >= 0 and ev_key[0] >= 0:
            if ev_key[:2] < cur_key[:2]:
                return True
        elif ev_sem.lower() != current_sem.lower():
            return True

    ev_end = _parse_iso_utc7(ev_row.get("event_end_datetime"))
    if ev_end is not None:
        return ev_end < now_dt

    ev_start = _parse_iso_utc7(ev_row.get("event_start_datetime"))
    reg_end = _parse_iso_utc7(ev_row.get("reg_end_datetime"))
    fallback_candidates: List[datetime] = []
    if ev_start is not None:
        fallback_candidates.append(ev_start.replace(hour=23, minute=59, second=59, microsecond=999999))
    if reg_end is not None:
        fallback_candidates.append(reg_end)
    if fallback_candidates:
        return max(fallback_candidates) < now_dt
    return False


def _safe_segment(val: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]", "_", (val or "").strip()) or "item"


def _parse_evidence_list(other_awards_raw: Any) -> List[Dict[str, Any]]:
    """Decode structured evidence file records stored in `event_subscription.other_awards`."""
    if not other_awards_raw:
        return []
    if isinstance(other_awards_raw, list):
        return [x for x in other_awards_raw if isinstance(x, dict)]
    text = str(other_awards_raw).strip()
    if not text or text.lower() == "none":
        return []
    if text.startswith("["):
        try:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                return [x for x in parsed if isinstance(x, dict)]
        except Exception:
            return []
    return [
        {
            "file_id": "note_1",
            "filename": text,
            "file_type": "NOTE",
            "size_bytes": 0,
            "uploaded_at": None,
            "url": None,
        }
    ]


def _serialize_evidence_list(items: List[Dict[str, Any]]) -> str:
    return json.dumps(items, ensure_ascii=False) if items else ""


def _rank_label_for_score(score: int) -> str:
    if score >= 90:
        return "Xếp loại Xuất sắc"
    if score >= 80:
        return "Xếp loại Giỏi"
    if score >= 65:
        return "Xếp loại Khá"
    if score >= 50:
        return "Xếp loại Trung bình"
    if score >= 35:
        return "Xếp loại Yếu"
    return "Chưa xếp loại"


def _derive_topic_tag(ev_row: Dict[str, Any], cat_int: Optional[int]) -> Tuple[str, str]:
    """Return `(uppercase_badge_label, icon_kind)` for an event card."""
    topics = " ".join(str(x).lower() for x in decode_json_list(ev_row.get("topic"), []))
    formats = " ".join(str(x).lower() for x in decode_json_list(ev_row.get("format"), []))
    title_low = str(ev_row.get("title") or "").lower()
    merged = f"{topics} {formats} {title_low}"

    if any(k in merged for k in ("tình nguyện", "thiện nguyện", "hiến máu", "mùa hè xanh", "xuân tình nguyện", "chủ nhật xanh")):
        return "TÌNH NGUYỆN", "heart"
    if any(k in merged for k in ("môi trường", "sống xanh", "cộng đồng", "quyên góp", "gây quỹ")):
        return "CỘNG ĐỒNG", "leaf"
    if any(k in merged for k in ("kỹ năng", "workshop", "hướng nghiệp", "talkshow", "tọa đàm")):
        return "KỸ NĂNG", "award"
    if any(k in merged for k in ("thể thao", "văn nghệ", "ca nhạc", "ngày hội", "hội trại")):
        return "PHONG TRÀO", "users"
    if cat_int and 1 <= cat_int <= 5:
        meta = RUBRIC_CATEGORY_META[cat_int - 1]
        icon_map = {1: "book", 2: "shield", 3: "users", 4: "leaf", 5: "award"}
        return meta["tag_label"], icon_map.get(cat_int, "book")
    return "HOẠT ĐỘNG", "book"


def _clamp01(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        return round(max(0.0, min(1.0, f)), 6)
    except (TypeError, ValueError):
        return None


def sync_user_lifecycle_and_notifications(
    db: DRLDatabaseManager,
    user_id: str,
    *,
    now_dt: Optional[datetime] = None,
) -> List[Dict[str, Any]]:
    """Execute `PRG` + `NTF` + `CRD` lifecycle sync via `src/progress_tracking`."""
    return check_user_progress(user_id, db=db, now_dt=now_dt, finalize_credits=True).prompts


_DEFAULT_SEMESTERS: Tuple[str, ...] = (
    "HK1, 26-27",
    "HK2, 25-26",
    "HK1, 25-26",
)


def _list_available_semesters(
    db: DRLDatabaseManager,
    *,
    user_id: Optional[str] = None,
    program: Optional[str] = None,
) -> List[str]:
    eff_program = program
    if eff_program is None and user_id:
        u_row = db.fetch_one("SELECT program FROM users WHERE user_id = ?;", (user_id,), table="users")
        eff_program = (u_row or {}).get("program")
    norm_prog = normalize_program(eff_program)

    found: set[str] = set()
    if user_id:
        sub_rows = db.fetch_all(
            "SELECT DISTINCT semester FROM event_subscription WHERE user_id = ? AND semester IS NOT NULL AND TRIM(semester) <> '';",
            (user_id,),
            fallback=[],
        )
    else:
        sub_rows = db.fetch_all(
            "SELECT DISTINCT semester FROM event_subscription WHERE semester IS NOT NULL AND TRIM(semester) <> '';",
            fallback=[],
        )
    for r in sub_rows:
        if isinstance(r, dict) and r.get("semester") is not None and str(r["semester"]).strip():
            found.add(str(r["semester"]).strip())

    ev_rows = db.fetch_all(
        "SELECT event_start_datetime, reg_end_datetime, reg_start_datetime, event_end_datetime, created_at "
        "FROM events WHERE COALESCE(is_cancelled, FALSE) = FALSE;",
        fallback=[],
    )
    for er in ev_rows:
        sem = infer_event_semester(er, program=norm_prog)
        if sem:
            found.add(sem)

    defaults = {
        s
        for s in _DEFAULT_SEMESTERS
        if not (norm_prog == PROGRAM_DAI_TRA and s.upper().startswith("HK3"))
    }
    if norm_prog == PROGRAM_DAI_TRA:
        found = {s for s in found if not s.upper().startswith("HK3")}
    merged = sorted(found | defaults, key=_semester_sort_key, reverse=True)
    return merged


def _fetch_subevents_by_parent(
    db: Any,
    parent_ids: List[int],
) -> Dict[int, List[Dict[str, Any]]]:
    """Fetch non-cancelled child subevents grouped by `parent_event_id`."""
    unique_ids = sorted({int(pid) for pid in parent_ids if pid is not None})
    if not unique_ids:
        return {}
    placeholders = ", ".join("?" for _ in unique_ids)
    rows = db.fetch_all(
        f"""
        SELECT event_id, parent_event_id, title, event_start_datetime, event_end_datetime,
               reg_start_datetime, reg_end_datetime, location
        FROM events
        WHERE parent_event_id IN ({placeholders})
          AND COALESCE(is_cancelled, FALSE) = FALSE
        ORDER BY COALESCE(event_start_datetime, reg_start_datetime, ''), event_id ASC;
        """,
        tuple(unique_ids),
        table="events",
    )
    grouped: Dict[int, List[Dict[str, Any]]] = {}
    for row in rows:
        pid = row.get("parent_event_id")
        if pid is None:
            continue
        grouped.setdefault(int(pid), []).append(
            {
                "event_id": int(row["event_id"]),
                "parent_event_id": int(pid),
                "title": str(row.get("title") or ""),
                "event_start_datetime": row.get("event_start_datetime"),
                "event_end_datetime": row.get("event_end_datetime"),
                "reg_start_datetime": row.get("reg_start_datetime"),
                "reg_end_datetime": row.get("reg_end_datetime"),
                "location": row.get("location"),
            }
        )
    return grouped


def _fetch_parent_descriptions(
    db: Any,
    rows: List[Dict[str, Any]],
) -> Dict[int, str]:
    """Fetch parent event descriptions for subevents that lack their own description."""
    parent_ids = sorted(
        {
            int(r["parent_event_id"])
            for r in rows
            if r.get("parent_event_id") is not None and not str(r.get("description") or "").strip()
        }
    )
    if not parent_ids:
        return {}
    placeholders = ", ".join("?" for _ in parent_ids)
    parent_rows = db.fetch_all(
        f"SELECT event_id, description FROM events WHERE event_id IN ({placeholders});",
        tuple(parent_ids),
        table="events",
    )
    return {
        int(pr["event_id"]): str(pr.get("description") or "").strip()
        for pr in parent_rows
        if str(pr.get("description") or "").strip()
    }


def _resolve_user_faculty(u_row: Optional[Dict[str, Any]]) -> Optional[str]:
    """Return canonical user faculty from `users.faculty`, falling back to `preferred_topics`."""
    if not u_row:
        return None
    direct = normalize_faculty_token(u_row.get("faculty"))
    if direct:
        return direct
    for item in decode_json_list(u_row.get("preferred_topics"), []):
        fac = normalize_faculty_token(item)
        if fac:
            return fac
    return None


def _resolve_user_school_name(db: DRLDatabaseManager, u_row: Optional[Dict[str, Any]]) -> str:
    """Resolve canonical user school code from `users.school_id` -> `rubric.school_name`."""
    school_name = "HCMUS"
    if u_row and u_row.get("school_id") is not None:
        r_row = db.fetch_one(
            "SELECT school_name FROM rubric WHERE school_id = ?;",
            (int(u_row["school_id"]),),
            table="rubric",
        )
        if r_row and r_row.get("school_name"):
            school_name = str(r_row["school_name"])
    return normalize_school_token(school_name) or school_name


def _format_event_for_client(
    ev_row: Dict[str, Any],
    *,
    calc: CreditCalculator,
    rec_info: Optional[Dict[str, Any]] = None,
    sub_row: Optional[Dict[str, Any]] = None,
    sub_roles: Optional[List[str]] = None,
    subevents: Optional[List[Dict[str, Any]]] = None,
    parent_description: Optional[str] = None,
    user_school: Optional[str] = None,
    user_faculty: Optional[str] = None,
    user_program: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Dict[str, Any]:
    now = now_dt or datetime.now(UTC7_TIMEZONE)
    eid = int(ev_row["event_id"])
    raw_cat_val = ev_row.get("category")
    db_maj_cat, db_sub_cat = parse_event_category(raw_cat_val)
    inferred_ref, inferred_cat = infer_rubric_item(ev_row)
    cat_int = db_maj_cat if db_maj_cat is not None else inferred_cat
    if db_sub_cat:
        inferred_ref = db_sub_cat
    elif rec_info and rec_info.get("rubric_item_id"):
        inferred_ref = str(rec_info["rubric_item_id"])
    if not inferred_ref and cat_int:
        inferred_ref = {1: "1.9", 2: "2.3", 3: "3.5", 4: "4.3", 5: "5.2"}.get(cat_int)

    min_cred = ev_row.get("min_credit")
    if min_cred is None:
        min_cred = calc.credit_calc(ev_row, role="participant")
    est_points = int(min_cred or 0)

    tag_label, icon_kind = _derive_topic_tag(ev_row, cat_int)
    organizer = _extract_organizer_from_sources(ev_row.get("sources")) or "Nhà trường / Đoàn - Hội"
    reg_url = str(ev_row.get("registration_url") or "").strip()
    reg_end = _parse_iso_utc7(ev_row.get("reg_end_datetime"))
    ev_start = _parse_iso_utc7(ev_row.get("event_start_datetime"))
    ev_end = _parse_iso_utc7(ev_row.get("event_end_datetime"))

    is_ended = _is_event_ended(ev_row, now, program=user_program)
    if not reg_url:
        # Walk-in / no-form events remain open for registration until the event ends.
        is_open = not is_ended
    else:
        effective_close = reg_end or ev_end or ev_start
        is_open = True if effective_close is None else (effective_close >= now)

    comps = (rec_info or {}).get("components") or {}
    parent_eid = ev_row.get("parent_event_id")
    desc_text = str(ev_row.get("description") or "").strip()
    if not desc_text and parent_description:
        desc_text = str(parent_description).strip()
    raw_target_aud = decode_json_list(ev_row.get("target_audience"), [])
    elig = assess_user_eligibility(
        decode_json_list(ev_row.get("eligible_schools"), []),
        decode_json_list(ev_row.get("eligible_faculties"), []),
        user_school=user_school,
        user_faculty=user_faculty,
        raw_audience=raw_target_aud,
    )
    return {
        "event_id": eid,
        "parent_event_id": int(parent_eid) if parent_eid is not None else None,
        "subevents": list(subevents) if subevents else [],
        "title": str(ev_row.get("title") or ""),
        "description": desc_text,
        "organizer": organizer,
        "sources": ev_row.get("sources"),
        "is_online": bool(ev_row.get("is_online", False)),
        "is_cancelled": bool(ev_row.get("is_cancelled", False)),
        "reg_start_datetime": ev_row.get("reg_start_datetime"),
        "reg_end_datetime": ev_row.get("reg_end_datetime"),
        "event_start_datetime": ev_row.get("event_start_datetime"),
        "event_end_datetime": ev_row.get("event_end_datetime"),
        "location": str(ev_row.get("location") or ("Trực tuyến (Online)" if ev_row.get("is_online") else "Đang cập nhật")),
        "coordinate": ev_row.get("coordinate"),
        "fee": str(ev_row.get("fee") or "Miễn phí"),
        "target_audience": raw_target_aud,
        "eligible_schools": elig["eligible_schools"],
        "eligible_faculties": elig["eligible_faculties"],
        "eligibility_status": elig["status"],
        "eligibility_reason": elig["reason"],
        "is_audience_restricted": elig["is_restricted"],
        "topic": decode_json_list(ev_row.get("topic"), []),
        "format": decode_json_list(ev_row.get("format"), []),
        "award": str(ev_row.get("award") or "Cộng điểm rèn luyện khi tham gia đầy đủ và điểm danh theo quy định của BTC."),
        "registration_url": ev_row.get("registration_url"),
        "post_url": ev_row.get("post_url"),
        "images_url": decode_json_list(ev_row.get("images_url"), []),
        "created_at": ev_row.get("created_at"),
        "updated_at": ev_row.get("updated_at"),
        "semester": (
            str(sub_row["semester"]).strip()
            if sub_row and sub_row.get("semester") is not None and str(sub_row["semester"]).strip()
            else infer_event_semester(ev_row, program=user_program)
        ),
        "category": cat_int,
        "category_raw": str(raw_cat_val).strip() if raw_cat_val is not None and str(raw_cat_val).strip() else None,
        "rubric_item_id": inferred_ref,
        "min_credit": est_points,
        "is_mandatory": bool(ev_row.get("is_mandatory", False)),
        "penalty_credit": min(0, int(ev_row.get("penalty_credit") or 0)),
        "tag_label": tag_label,
        "icon_kind": icon_kind,
        "is_open": is_open,
        "is_ended": is_ended,
        "score_total": rec_info.get("score_total") if rec_info else None,
        "is_mmr_selected": bool(rec_info.get("is_mmr_selected")) if rec_info else False,
        "mmr_rank": rec_info.get("mmr_rank") if rec_info else None,
        "gain": comps.get("gain"),
        "fit": comps.get("fit"),
        "interested": comps.get("interest"),
        "urgency": comps.get("urgency"),
        "reasoning_headline": ((rec_info or {}).get("reasoning") or {}).get("headline"),
        "explanation": rec_info.get("explanation") if rec_info else None,
        "matched_profile_tags": (rec_info or {}).get("matched_profile_tags") or [],
        "subscription": (
            {
                "status": sub_row.get("status"),
                "role": sub_row.get("role"),
                "roles": (
                    list(sub_roles)
                    if sub_roles
                    else [normalize_role(sub_row.get("role"))]
                ),
                "credit": sub_row.get("credit"),
                "penalty_credit": min(0, int(sub_row.get("penalty_credit") or 0)),
                "semester": (
                    str(sub_row["semester"]).strip()
                    if sub_row.get("semester") is not None and str(sub_row["semester"]).strip()
                    else infer_event_semester(ev_row, program=user_program)
                ),
                "evidence_count": len(_parse_evidence_list(sub_row.get("other_awards"))),
            }
            if sub_row
            else None
        ),
    }


def _query_subscriptions_with_events(
    db: DRLDatabaseManager,
    user_id: str,
    *,
    semester: Optional[str] = None,
    calc: Optional[CreditCalculator] = None,
    user_school: Optional[str] = None,
    user_faculty: Optional[str] = None,
    user_program: Optional[str] = None,
    now_dt: Optional[datetime] = None,
) -> Tuple[List[Dict[str, Any]], int]:
    now = now_dt or datetime.now(UTC7_TIMEZONE)
    active_calc = calc or CreditCalculator(db=db)
    eff_program = user_program
    if eff_program is None:
        u_prog_row = db.fetch_one("SELECT program FROM users WHERE user_id = ?;", (user_id,), table="users")
        eff_program = normalize_program((u_prog_row or {}).get("program"))
    else:
        eff_program = normalize_program(eff_program)
    sem_filter = (semester or "").strip()
    if sem_filter and sem_filter.lower() != "all":
        subs_raw = db.fetch_all(
            """
            SELECT es.*
            FROM event_subscription es
            WHERE es.user_id = ? AND es.semester LIKE ?
            ORDER BY es.event_id DESC;
            """,
            (user_id, f"%{sem_filter}%"),
            table="event_subscription",
        )
    else:
        subs_raw = db.fetch_all(
            "SELECT * FROM event_subscription WHERE user_id = ? ORDER BY event_id DESC;",
            (user_id,),
            table="event_subscription",
        )

    events_by_id: Dict[int, Dict[str, Any]] = {}
    if subs_raw:
        sub_eids = sorted({int(s["event_id"]) for s in subs_raw})
        placeholders = ", ".join("?" for _ in sub_eids)
        events_by_id = {
            int(r["event_id"]): r
            for r in db.fetch_all(
                f"SELECT * FROM events WHERE event_id IN ({placeholders});",
                tuple(sub_eids),
                table="events",
            )
        }

    subevents_by_parent = _fetch_subevents_by_parent(db, list(events_by_id.keys()))
    parent_descs = _fetch_parent_descriptions(db, list(events_by_id.values()))
    roles_by_eid: Dict[int, List[str]] = {}
    for sr in subs_raw:
        r_eid = int(sr["event_id"])
        r_role = normalize_role(sr.get("role"))
        bucket = roles_by_eid.setdefault(r_eid, [])
        if r_role not in bucket:
            bucket.append(r_role)

    subscriptions: List[Dict[str, Any]] = []
    missing_evidence_count = 0

    for s in subs_raw:
        eid = int(s["event_id"])
        ev_row = events_by_id.get(eid)
        if not ev_row:
            continue
        p_eid = ev_row.get("parent_event_id")
        ev_client = _format_event_for_client(
            ev_row,
            calc=active_calc,
            sub_row=s,
            sub_roles=roles_by_eid.get(eid),
            subevents=subevents_by_parent.get(eid),
            parent_description=parent_descs.get(int(p_eid)) if p_eid is not None else None,
            user_school=user_school,
            user_faculty=user_faculty,
            user_program=eff_program,
            now_dt=now,
        )
        ev_files = _parse_evidence_list(s.get("other_awards"))
        if len(ev_files) == 0:
            missing_evidence_count += 1
        role = normalize_role(s.get("role"))
        est_role_pts = (
            int(s["credit"])
            if s.get("credit") is not None
            else active_calc.credit_calc(ev_row, role=role)
        )
        subscriptions.append(
            {
                "user_id": user_id,
                "event_id": eid,
                "status": str(s.get("status") or "interested"),
                "role": role,
                "semester": (
                    str(s["semester"]).strip()
                    if s.get("semester") is not None and str(s["semester"]).strip()
                    else ev_client.get("semester")
                ),
                "gain": s.get("gain"),
                "fit": s.get("fit"),
                "interested": s.get("interested"),
                "urgency": s.get("urgency"),
                "credit": s.get("credit"),
                "penalty_credit": min(0, int(s.get("penalty_credit") or 0)),
                "display_points": est_role_pts,
                "evidence_files": ev_files,
                "evidence_count": len(ev_files),
                "event": ev_client,
            }
        )
    return subscriptions, missing_evidence_count


def _build_dashboard_payload(
    db: DRLDatabaseManager,
    user_id: str,
    *,
    semester: Optional[str] = None,
) -> Dict[str, Any]:
    now = datetime.now(UTC7_TIMEZONE)
    prg_prompts = sync_user_lifecycle_and_notifications(db, user_id, now_dt=now)

    u_row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (user_id,), table="users")
    if not u_row:
        raise HTTPException(status_code=404, detail="User record not found.")

    max_caps = list(DEFAULT_MAX_CREDIT)
    school_name = "HCMUS"
    school_id = u_row.get("school_id")
    if school_id is not None:
        r_row = db.fetch_one("SELECT * FROM rubric WHERE school_id = ?;", (int(school_id),), table="rubric")
        if r_row:
            if r_row.get("school_name"):
                school_name = str(r_row["school_name"])
            decoded_mc = decode_json_list(r_row.get("max_credit"), list(DEFAULT_MAX_CREDIT))
            max_caps = [int(decoded_mc[i]) if i < len(decoded_mc) else DEFAULT_MAX_CREDIT[i] for i in range(5)]

    raw_credits = decode_json_list(u_row.get("credits"), [0, 0, 0, 0, 0])
    user_credits = [min(max_caps[i], max(0, int(raw_credits[i]) if i < len(raw_credits) else 0)) for i in range(5)]
    weights = [float(x) for x in decode_json_list(u_row.get("weights"), [0.25, 0.25, 0.25, 0.25])]
    while len(weights) < 4:
        weights.append(0.25)

    user_faculty = _resolve_user_faculty(u_row)
    user_program = normalize_program(u_row.get("program"))
    calc = CreditCalculator(db=db)
    subscriptions, missing_evidence_count = _query_subscriptions_with_events(
        db,
        user_id,
        semester=semester,
        calc=calc,
        user_school=school_name,
        user_faculty=user_faculty,
        user_program=user_program,
        now_dt=now,
    )

    categories_summary: List[Dict[str, Any]] = []
    for idx, meta in enumerate(RUBRIC_CATEGORY_META):
        categories_summary.append(
            {
                **meta,
                "achieved": user_credits[idx],
                "max_credit": max_caps[idx],
            }
        )

    raw_sum = sum(user_credits)
    event_penalty = _dedupe_event_penalty(subscriptions)
    manual_penalty = min(0, int(u_row.get("manual_penalty") or 0))
    penalty_points = max(-100, min(0, event_penalty + manual_penalty))
    if not semester and int(u_row.get("penalty_points") or 0) != penalty_points:
        db.update_records("users", {"penalty_points": penalty_points}, {"user_id": user_id})
    total_score = max(0, min(100, raw_sum) + penalty_points)
    raw_user_target = u_row.get("target_score")
    user_target_score = max(0, min(100, int(raw_user_target))) if raw_user_target is not None else None
    target_score = user_target_score if user_target_score is not None else (90 if total_score < 90 else 100)

    notifs = db.fetch_all(
        "SELECT * FROM notifications WHERE user_id = ? ORDER BY notification_id DESC LIMIT 50;",
        (user_id,),
        table="notifications",
    )
    unread_count = sum(1 for n in notifs if not bool(n.get("is_read", False)))

    pet_row = db.fetch_one(
        "SELECT focus_mode, last_mood, pos_x, pos_y, updated_at FROM user_pet_state WHERE user_id = ?;",
        (user_id,),
        table="user_pet_state",
    )
    pet_state = {
        "focus_mode": bool(pet_row.get("focus_mode", False)) if pet_row else False,
        "last_mood": str(pet_row.get("last_mood") or "idle") if pet_row else "idle",
        "pos_x": float(pet_row["pos_x"]) if pet_row and pet_row.get("pos_x") is not None else None,
        "pos_y": float(pet_row["pos_y"]) if pet_row and pet_row.get("pos_y") is not None else None,
        "updated_at": pet_row.get("updated_at") if pet_row else None,
    }

    start_year = int(u_row.get("start_year") or 2025)
    cohort = f"K{str(start_year)[-2:]}"

    # Upcoming 3-day schedule (Today, Tomorrow, Day after tomorrow in UTC+7)
    today_date = now.date()
    day_dates = [today_date + timedelta(days=offset) for offset in range(3)]
    day_labels = ("Hôm nay", "Ngày mai", "Ngày mốt")
    all_user_subs = db.fetch_all(
        "SELECT * FROM event_subscription WHERE user_id = ?;",
        (user_id,),
        table="event_subscription",
    )
    subs_by_eid = _index_subscriptions_by_event(all_user_subs)

    all_active_events = db.fetch_all(
        "SELECT * FROM events WHERE COALESCE(is_cancelled, FALSE) = FALSE ORDER BY event_id DESC;",
        table="events",
    )
    upcoming_day_buckets: List[List[Tuple[datetime, int, Dict[str, Any]]]] = [[], [], []]
    upcoming_unique_events: Dict[int, Dict[str, Any]] = {}
    upcoming_subevents_by_parent = _fetch_subevents_by_parent(
        db,
        [int(ev_row["event_id"]) for ev_row in all_active_events if ev_row.get("parent_event_id") is None],
    )
    upcoming_parent_descs = {
        int(ev_row["event_id"]): str(ev_row.get("description") or "").strip()
        for ev_row in all_active_events
        if ev_row.get("parent_event_id") is None and str(ev_row.get("description") or "").strip()
    }

    tracked_upcoming_statuses = {"interested", "registered", "in_progress", "done"}
    for ev_row in all_active_events:
        eid = int(ev_row["event_id"])
        sub_for_ev = subs_by_eid.get(eid)
        sub_st = str((sub_for_ev or {}).get("status") or "").strip().lower()
        if sub_st not in tracked_upcoming_statuses:
            continue
        ev_start = _parse_iso_utc7(ev_row.get("event_start_datetime"))
        ev_end = _parse_iso_utc7(ev_row.get("event_end_datetime"))
        if ev_start is None:
            continue
        start_d = ev_start.date()
        end_d = ev_end.date() if (ev_end is not None and ev_end.date() >= start_d) else start_d
        if end_d < day_dates[0] or start_d > day_dates[2]:
            continue

        p_eid = ev_row.get("parent_event_id")
        formatted = upcoming_unique_events.get(eid)
        if formatted is None:
            formatted = _format_event_for_client(
                ev_row,
                calc=calc,
                sub_row=subs_by_eid.get(eid),
                subevents=upcoming_subevents_by_parent.get(eid),
                parent_description=upcoming_parent_descs.get(int(p_eid)) if p_eid is not None else None,
                user_school=school_name,
                user_faculty=user_faculty,
                user_program=user_program,
                now_dt=now,
            )
            upcoming_unique_events[eid] = formatted

        for idx, target_d in enumerate(day_dates):
            if start_d <= target_d <= end_d:
                upcoming_day_buckets[idx].append((ev_start, eid, formatted))

    upcoming_days_payload: List[Dict[str, Any]] = []
    for idx, target_d in enumerate(day_dates):
        hidden_parent_ids = {
            int(item[2]["parent_event_id"])
            for item in upcoming_day_buckets[idx]
            if item[2].get("parent_event_id") is not None
        }
        bucket = sorted(
            (item for item in upcoming_day_buckets[idx] if int(item[2]["event_id"]) not in hidden_parent_ids),
            key=lambda item: (item[0], item[1]),
        )
        upcoming_days_payload.append(
            {
                "offset": idx,
                "date": target_d.isoformat(),
                "label": day_labels[idx],
                "events": [
                    {
                        "event_id": item[2]["event_id"],
                        "parent_event_id": item[2].get("parent_event_id"),
                        "title": item[2]["title"],
                        "category": item[2]["category"],
                        "event_start_datetime": item[2]["event_start_datetime"],
                        "event_end_datetime": item[2]["event_end_datetime"],
                    }
                    for item in bucket
                ],
            }
        )

    return {
        "user": {
            "user_id": str(u_row["user_id"]),
            "username": str(u_row.get("username") or u_row["user_id"]),
            "email": u_row.get("email"),
            "school_id": school_id,
            "school_name": school_name,
            "faculty": user_faculty,
            "program": user_program,
            "start_year": start_year,
            "cohort": cohort,
            "default_coordinate": u_row.get("default_coordinate"),
            "weights": weights[:4],
            "credits": user_credits,
            "preferred_topics": decode_json_list(u_row.get("preferred_topics"), []),
            "preferred_formats": decode_json_list(u_row.get("preferred_formats"), []),
            "target_score": user_target_score,
            "penalty_points": penalty_points,
            "manual_penalty": manual_penalty,
            "has_completed_tour": bool(u_row.get("has_completed_tour", False)),
            "email_notifications_enabled": bool(u_row.get("email_notifications_enabled", True)),
        },
        "rubric": {
            "school_id": school_id,
            "school_name": school_name,
            "max_credit": max_caps,
        },
        "summary": {
            "total_score": total_score,
            "raw_positive_sum": raw_sum,
            "penalty_points": penalty_points,
            "event_penalty": event_penalty,
            "manual_penalty": manual_penalty,
            "max_total": 100,
            "rank_label": _rank_label_for_score(total_score),
            "target_score": target_score,
            "points_to_target": max(0, target_score - total_score),
            "missing_evidence_count": missing_evidence_count,
            "categories": categories_summary,
        },
        "subscriptions": subscriptions,
        "semesters": _list_available_semesters(db, user_id=user_id, program=user_program),
        "selected_semester": (semester or "").strip() or "all",
        "notifications": {
            "unread_count": unread_count,
            "items": notifs,
        },
        "prg_prompts": prg_prompts,
        "pet_state": pet_state,
        "upcoming_3days": {
            "reference_date": today_date.isoformat(),
            "days": upcoming_days_payload,
            "events": list(upcoming_unique_events.values()),
        },
        "hidden_event_ids": _get_hidden_event_int_ids(user_id),
    }


def _get_hidden_event_int_ids(user_id: str) -> List[int]:
    """Return integer DB `event_id`s currently hidden in P4 `RecProfileStore`."""
    try:
        svc = get_prototype_service()
        loaded = svc.profile_store.load_state(user_id)
        if loaded is None:
            return []
        out: List[int] = []
        seen = set()
        for raw in loaded[0].profile.hidden_event_ids:
            s = str(raw or "").strip()
            if s.startswith("db_") and s[3:].isdigit():
                eid = int(s[3:])
            elif s.isdigit():
                eid = int(s)
            else:
                continue
            if eid not in seen:
                seen.add(eid)
                out.append(eid)
        return out
    except Exception:
        return []


def _revert_client_behavior_safe(
    user_id: str,
    event_id: int,
    actions: Sequence[str],
) -> None:
    """Best-effort bridge to revert P4 behavior(s) and recompute learned weights."""
    try:
        svc = get_prototype_service()
        svc.revert_recommendation_behavior(
            {
                "user_id": user_id,
                "event_id": f"db_{int(event_id)}",
                "actions": list(actions),
            }
        )
    except Exception:
        pass


def _record_client_behavior_safe(
    user_id: str,
    event_id: int,
    action: str,
    *,
    score_components: Optional[Dict[str, Optional[float]]] = None,
    event_title: Optional[str] = None,
) -> None:
    """Best-effort bridge from `/api/client/*` actions into P4 `UserProfileManager` & `rec_behavior_log`."""
    try:
        clean_sc: Optional[Dict[str, float]] = None
        if score_components:
            vals = {k: float(v) for k, v in score_components.items() if v is not None}
            if vals:
                clean_sc = vals
        svc = get_prototype_service()
        svc.record_recommendation_behavior(
            {
                "user_id": user_id,
                "event_id": f"db_{int(event_id)}",
                "action": action,
                "score_components": clean_sc,
                "event_title": event_title,
                "dedup": True,
            }
        )
    except Exception:
        pass


@router.get("/api/client/dashboard")
async def api_get_client_dashboard(
    semester: Optional[str] = Query(None, description="Optional semester filter for subscriptions (e.g. 'HK1, 25-26')"),
    user: User = Depends(require_current_user),
):
    """Load student overview, rubric progress, subscriptions, notifications, and PRG prompts."""
    db = get_drl_db()
    return await asyncio.to_thread(_build_dashboard_payload, db, user.user_id, semester=semester)


@router.get("/api/client/subscriptions")
async def api_query_client_subscriptions(
    semester: Optional[str] = Query(None, description="Semester filter for event_subscription JOIN events (e.g. 'HK1, 25-26')"),
    user: User = Depends(require_current_user),
):
    """Query `event_subscription` where `user_id = user.user_id` and `event_subscription.semester LIKE %semester%`."""
    def _query() -> Dict[str, Any]:
        db = get_drl_db()
        sem_clean = (semester or "").strip()
        u_row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (user.user_id,), table="users")
        user_program = normalize_program((u_row or {}).get("program"))
        subs, missing_ev = _query_subscriptions_with_events(
            db,
            user.user_id,
            semester=sem_clean or None,
            user_program=user_program,
        )
        max_caps = list(DEFAULT_MAX_CREDIT)
        if u_row and u_row.get("school_id") is not None:
            r_row = db.fetch_one("SELECT max_credit FROM rubric WHERE school_id = ?;", (int(u_row["school_id"]),), table="rubric")
            if r_row and r_row.get("max_credit"):
                decoded_mc = decode_json_list(r_row["max_credit"], list(DEFAULT_MAX_CREDIT))
                max_caps = [int(decoded_mc[i]) if i < len(decoded_mc) else DEFAULT_MAX_CREDIT[i] for i in range(5)]

        if sem_clean and sem_clean.lower() != "all":
            cat_totals = [0, 0, 0, 0, 0]
            for s in subs:
                if s.get("status") == "done":
                    c_idx = int((s.get("event") or {}).get("category") or 1) - 1
                    if 0 <= c_idx < 5:
                        cat_totals[c_idx] += max(0, int(s.get("display_points") or 0))
            achieved_by_cat = [min(max_caps[i], cat_totals[i]) for i in range(5)]
        else:
            raw_credits = decode_json_list(u_row.get("credits"), [0, 0, 0, 0, 0]) if u_row else [0, 0, 0, 0, 0]
            achieved_by_cat = [min(max_caps[i], max(0, int(raw_credits[i]) if i < len(raw_credits) else 0)) for i in range(5)]

        categories_summary = [
            {
                **meta,
                "achieved": achieved_by_cat[idx],
                "max_credit": max_caps[idx],
            }
            for idx, meta in enumerate(RUBRIC_CATEGORY_META)
        ]
        raw_sum = sum(achieved_by_cat)
        event_penalty = _dedupe_event_penalty(subs)
        manual_penalty = (
            min(0, int(u_row.get("manual_penalty") or 0))
            if (not sem_clean or sem_clean.lower() == "all") and u_row
            else 0
        )
        penalty_points = max(-100, min(0, event_penalty + manual_penalty))
        total_score = max(0, min(100, raw_sum) + penalty_points)
        return {
            "ok": True,
            "selected_semester": sem_clean if (sem_clean and sem_clean.lower() != "all") else "all",
            "semesters": _list_available_semesters(db, user_id=user.user_id, program=user_program),
            "count": len(subs),
            "subscriptions": subs,
            "summary": {
                "total_score": total_score,
                "raw_positive_sum": raw_sum,
                "penalty_points": penalty_points,
                "event_penalty": event_penalty,
                "manual_penalty": manual_penalty,
                "max_total": 100,
                "rank_label": _rank_label_for_score(total_score),
                "missing_evidence_count": missing_ev,
                "categories": categories_summary,
            },
        }

    return await asyncio.to_thread(_query)


@router.post("/api/client/discover")
async def api_discover_events(
    request: Request,
    payload: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Return active `events` enriched with live `SCH(U) + CRD(U) + RCM(U) (MMR)` scores for `Khám phá`."""
    calendar_token = None
    try:
        from src.backend.google_web import credential

        calendar_token = credential(request)
    except Exception:
        calendar_token = None

    def _run_discover() -> Dict[str, Any]:
        db = get_drl_db()
        now = datetime.now(UTC7_TIMEZONE)
        calc = CreditCalculator(db=db)

        req = dict(payload or {})
        req["use_db_user"] = True
        req["user_id"] = user.user_id
        req["use_learned_profile"] = True
        req.pop("persona_id", None)
        ref_now = _parse_iso_utc7(req.get("reference_now")) or now
        req.setdefault("reference_now", ref_now.isoformat())
        mmr_cfg = dict(req.get("mmr") or {})
        mmr_cfg.setdefault("enabled", True)
        mmr_cfg.setdefault("top_n", 24)
        req["mmr"] = mmr_cfg

        include_ended = bool(req.get("include_ended", req.get("include_completed", False)))
        include_hidden = bool(req.get("include_hidden", False))
        sem_raw = str(req.get("semester") or "").strip()
        sem_filter = sem_raw if (sem_raw and sem_raw.lower() != "all") else ""
        u_row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (user.user_id,), table="users")
        user_school = _resolve_user_school_name(db, u_row)
        user_faculty = _resolve_user_faculty(u_row)
        user_program = normalize_program((u_row or {}).get("program"))

        rows = db.fetch_all(
            """
            SELECT e.*
            FROM events e
            WHERE COALESCE(e.is_cancelled, FALSE) = FALSE
              AND COALESCE(e.moderation_status, 'approved') = 'approved'
              AND e.parent_event_id IS NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM event_subscription s
                  WHERE s.user_id = ?
                    AND s.event_id = e.event_id
                    AND LOWER(TRIM(COALESCE(s.status, ''))) = 'done'
              )
            ORDER BY e.event_id DESC;
            """,
            (user.user_id,),
            table="events",
        )
        if sem_filter:
            sem_filter_low = sem_filter.lower()
            rows = [
                r
                for r in rows
                if sem_filter_low in str(infer_event_semester(r, program=user_program) or "").lower()
            ]

        subs_map = _index_subscriptions_by_event(
            db.fetch_all(
                "SELECT * FROM event_subscription WHERE user_id = ?;",
                (user.user_id,),
                table="event_subscription",
            )
        )
        fanpages_list = _list_fanpages_with_follow_state(db, user.user_id)
        followed_fp_ids = {int(fp["fanpage_id"]) for fp in fanpages_list if fp.get("is_followed")}
        raw_fp_ids = req.get("fanpage_ids")
        selected_fp_ids: set[int] = set()
        if isinstance(raw_fp_ids, list):
            for x in raw_fp_ids:
                try:
                    selected_fp_ids.add(int(x))
                except (TypeError, ValueError):
                    pass
        followed_only = bool(req.get("followed_only", False))
        eligible_only = bool(req.get("eligible_only", False))
        raw_fac_filter = str(req.get("faculty_filter") or "").strip()
        faculty_filter_norm = (
            normalize_faculty_token(raw_fac_filter)
            if raw_fac_filter and raw_fac_filter.lower() not in ("all", "any")
            else None
        )
        raw_school_filter = str(req.get("school_filter") or "").strip()
        school_filter_norm = (
            normalize_school_token(raw_school_filter)
            if raw_school_filter and raw_school_filter.lower() not in ("all", "any")
            else None
        )

        keep_ended = include_ended
        visible_rows = []
        matched_fp_by_eid: Dict[int, List[int]] = {}
        ongoing_counts_by_fp: Dict[int, int] = {int(fp["fanpage_id"]): 0 for fp in fanpages_list}
        for r in rows:
            eid = int(r["event_id"])
            is_ended = _is_event_ended(r, ref_now, program=user_program)
            m_fps = _match_event_fanpage_ids(r, fanpages_list)
            matched_fp_by_eid[eid] = m_fps
            if not is_ended:
                for fid in m_fps:
                    ongoing_counts_by_fp[fid] = ongoing_counts_by_fp.get(fid, 0) + 1
            if _is_subscription_done(subs_map.get(eid)):
                continue
            if not keep_ended and is_ended:
                continue
            if selected_fp_ids and not (selected_fp_ids.intersection(m_fps)):
                continue
            if followed_only and not (followed_fp_ids.intersection(m_fps)):
                continue
            if eligible_only or faculty_filter_norm or school_filter_norm:
                r_schools = decode_json_list(r.get("eligible_schools"), [])
                r_faculties = decode_json_list(r.get("eligible_faculties"), [])
                r_aud = decode_json_list(r.get("target_audience"), [])
                if eligible_only:
                    if assess_user_eligibility(
                        r_schools,
                        r_faculties,
                        user_school=user_school,
                        user_faculty=user_faculty,
                        raw_audience=r_aud,
                    )["status"] != "eligible":
                        continue
                if faculty_filter_norm or school_filter_norm:
                    if assess_user_eligibility(
                        r_schools,
                        r_faculties,
                        user_school=school_filter_norm or user_school,
                        user_faculty=faculty_filter_norm or (None if school_filter_norm else user_faculty),
                        raw_audience=r_aud,
                    )["status"] != "eligible":
                        continue
            visible_rows.append(r)

        for fp in fanpages_list:
            fp["ongoing_event_count"] = int(ongoing_counts_by_fp.get(int(fp["fanpage_id"]), 0))
        fanpages_list.sort(
            key=lambda fp: (
                0 if fp.get("is_followed") else 1,
                -int(fp.get("ongoing_event_count") or 0),
                str(fp.get("name") or "").lower(),
            )
        )

        rec_out: Dict[str, Any] = {}
        rec_by_db_id: Dict[int, Dict[str, Any]] = {}
        hidden_db_ids: set[int] = set()
        if visible_rows:
            try:
                svc = get_prototype_service()
                loaded_p4 = svc.profile_store.load_state(user.user_id)
                if loaded_p4 is not None and not include_hidden:
                    for hid in loaded_p4[0].profile.hidden_event_ids:
                        hid_str = str(hid or "")
                        if hid_str.startswith("db_") and hid_str[3:].isdigit():
                            hidden_db_ids.add(int(hid_str[3:]))
                        elif hid_str.isdigit():
                            hidden_db_ids.add(int(hid_str))
                    if hidden_db_ids:
                        visible_rows = [r for r in visible_rows if int(r["event_id"]) not in hidden_db_ids]

                rec_out = svc.run_recommendation(req, calendar_token=calendar_token)
                mmr_ranks: Dict[str, int] = {
                    str(ev["event_id"]): idx
                    for idx, ev in enumerate(rec_out.get("selected_events") or [], start=1)
                }
                selected_by_id: Dict[str, Dict[str, Any]] = {
                    str(ev["event_id"]): ev
                    for ev in (rec_out.get("selected_events") or [])
                }
                for item in rec_out.get("ranked_events") or []:
                    eid_str = str(item.get("event_id") or "")
                    if eid_str.startswith("db_") and eid_str[3:].isdigit():
                        db_id = int(eid_str[3:])
                        enriched = dict(item)
                        enriched["is_mmr_selected"] = eid_str in mmr_ranks
                        enriched["mmr_rank"] = mmr_ranks.get(eid_str)
                        sel_item = selected_by_id.get(eid_str)
                        if sel_item and "explanation" in sel_item:
                            enriched["explanation"] = sel_item.get("explanation")
                        rec_by_db_id[db_id] = enriched
            except Exception:
                rec_out = {}
                rec_by_db_id = {}

        # Preload user credits & rubric caps once so `gain_calc` does zero extra DB queries
        u_credits_cached: Optional[List[int]] = None
        max_caps_cached = list(DEFAULT_MAX_CREDIT)
        if u_row is not None:
            raw_uc = decode_json_list(u_row.get("credits"), [0, 0, 0, 0, 0])
            u_credits_cached = [int(raw_uc[i]) if i < len(raw_uc) else 0 for i in range(5)]
            if u_row.get("school_id") is not None:
                r_row = db.fetch_one(
                    "SELECT max_credit FROM rubric WHERE school_id = ?;",
                    (int(u_row["school_id"]),),
                    table="rubric",
                )
                if r_row and r_row.get("max_credit"):
                    dec_mc = decode_json_list(r_row["max_credit"], list(DEFAULT_MAX_CREDIT))
                    max_caps_cached = [int(dec_mc[i]) if i < len(dec_mc) else DEFAULT_MAX_CREDIT[i] for i in range(5)]

        subevents_by_parent = _fetch_subevents_by_parent(
            db,
            [int(r["event_id"]) for r in visible_rows if r.get("parent_event_id") is None],
        )
        events_out: List[Dict[str, Any]] = []
        for r in visible_rows:
            eid = int(r["event_id"])
            item = _format_event_for_client(
                r,
                calc=calc,
                rec_info=rec_by_db_id.get(eid),
                sub_row=subs_map.get(eid),
                subevents=subevents_by_parent.get(eid),
                user_school=user_school,
                user_faculty=user_faculty,
                user_program=user_program,
                now_dt=ref_now,
            )
            item["fanpage_ids"] = matched_fp_by_eid.get(eid, [])
            if item["gain"] is None and u_credits_cached is not None:
                item["gain"] = round(
                    calc.gain_calc(
                        r,
                        user_credits=u_credits_cached,
                        max_credit=max_caps_cached,
                    ),
                    4,
                )
            events_out.append(item)

        total_count = len(events_out)
        raw_page = req.get("page")
        raw_page_size = req.get("page_size")
        page_num: Optional[int] = None
        page_size_num: Optional[int] = None
        has_more = False
        if raw_page is not None or raw_page_size is not None:
            try:
                page_num = max(1, int(raw_page or 1))
                page_size_num = max(1, min(100, int(raw_page_size or 24)))
                start_idx = (page_num - 1) * page_size_num
                end_idx = start_idx + page_size_num
                has_more = end_idx < total_count
                events_out = events_out[start_idx:end_idx]
            except (TypeError, ValueError):
                page_num = None
                page_size_num = None

        return {
            "count": len(events_out),
            "total_count": total_count,
            "page": page_num,
            "page_size": page_size_num,
            "has_more": has_more,
            "events": events_out,
            "fanpages": fanpages_list,
            "semesters": _list_available_semesters(db, user_id=user.user_id, program=user_program),
            "selected_semester": sem_filter or "all",
            "explanation_banner": (rec_out.get("explanation") or {}).get("banner") if rec_out else None,
            "why_not_summary": rec_out.get("why_not_summary") if rec_out else None,
            "calendar_status": (rec_out.get("demo_module4_state") or {}).get("calendar_status") if rec_out else None,
            "profile_learning": rec_out.get("profile_learning") if rec_out else None,
        }

    return await asyncio.to_thread(_run_discover)


@router.get("/api/client/hidden")
async def api_client_hidden_events(user: User = Depends(require_current_user)):
    """Return events currently hidden (`dismiss`) by the logged-in user."""
    def _load_hidden() -> Dict[str, Any]:
        db = get_drl_db()
        svc = get_prototype_service()
        loaded = svc.profile_store.load_state(user.user_id)
        if loaded is None:
            return {"count": 0, "events": []}

        hidden_ordered_ids: List[int] = []
        seen_ids = set()
        for raw in reversed(list(loaded[0].profile.hidden_event_ids or [])):
            s = str(raw or "").strip()
            if s.startswith("db_") and s[3:].isdigit():
                eid = int(s[3:])
            elif s.isdigit():
                eid = int(s)
            else:
                continue
            if eid not in seen_ids:
                seen_ids.add(eid)
                hidden_ordered_ids.append(eid)

        if not hidden_ordered_ids:
            return {"count": 0, "events": []}

        dismiss_meta: Dict[int, Dict[str, Any]] = {}
        try:
            for log in svc.profile_store.list_behaviors(user.user_id, limit=250):
                if log.get("action") != "dismiss":
                    continue
                s = str(log.get("event_id") or "").strip()
                if s.startswith("db_") and s[3:].isdigit():
                    log_eid = int(s[3:])
                elif s.isdigit():
                    log_eid = int(s)
                else:
                    continue
                if log_eid not in dismiss_meta:
                    dismiss_meta[log_eid] = {
                        "dismiss_reason": log.get("dismiss_reason"),
                        "dismissed_at": log.get("created_at"),
                    }
        except Exception:
            pass

        placeholders = ", ".join("?" for _ in hidden_ordered_ids)
        rows = db.fetch_all(
            f"SELECT * FROM events WHERE event_id IN ({placeholders}) AND COALESCE(is_cancelled, 0) = 0;",
            tuple(hidden_ordered_ids),
            table="events",
        )
        rows_by_id = {int(r["event_id"]): r for r in rows}
        subs_map = _index_subscriptions_by_event(
            db.fetch_all(
                "SELECT * FROM event_subscription WHERE user_id = ?;",
                (user.user_id,),
                table="event_subscription",
            )
        )

        u_row = db.fetch_one("SELECT program FROM users WHERE user_id = ?;", (user.user_id,), table="users")
        user_program = normalize_program((u_row or {}).get("program"))
        calc = CreditCalculator(db=db)
        ref_now = datetime.now(UTC7_TIMEZONE)
        events_out: List[Dict[str, Any]] = []
        for eid in hidden_ordered_ids:
            row = rows_by_id.get(eid)
            if row is None:
                continue
            item = _format_event_for_client(
                row,
                calc=calc,
                sub_row=subs_map.get(eid),
                user_program=user_program,
                now_dt=ref_now,
            )
            meta = dismiss_meta.get(eid) or {}
            item["dismiss_reason"] = meta.get("dismiss_reason")
            item["dismissed_at"] = meta.get("dismissed_at")
            events_out.append(item)

        return {"count": len(events_out), "events": events_out}

    return await asyncio.to_thread(_load_hidden)


@router.get("/api/client/events/{event_id}")
async def api_client_event_detail(
    event_id: int,
    user: User = Depends(require_current_user),
):
    """Return full formatted detail for a single event (used by Planner/Calendar click modal)."""
    def _load_single() -> Dict[str, Any]:
        db = get_drl_db()
        row = db.fetch_one(
            "SELECT * FROM events WHERE event_id = ?;",
            (int(event_id),),
            table="events",
        )
        if not row:
            raise HTTPException(status_code=404, detail="Không tìm thấy hoạt động.")

        sub_rows = db.fetch_all(
            "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, int(event_id)),
            table="event_subscription",
        )
        sub_row = sub_rows[0] if sub_rows else None
        sub_roles = [normalize_role(r.get("role")) for r in sub_rows] if sub_rows else None
        subevents_by_parent = (
            _fetch_subevents_by_parent(db, [int(event_id)])
            if row.get("parent_event_id") is None
            else {}
        )
        u_row = db.fetch_one("SELECT program FROM users WHERE user_id = ?;", (user.user_id,), table="users")
        user_program = normalize_program((u_row or {}).get("program"))
        calc = CreditCalculator(db=db)
        ref_now = datetime.now(UTC7_TIMEZONE)
        item = _format_event_for_client(
            row,
            calc=calc,
            sub_row=sub_row,
            sub_roles=sub_roles,
            subevents=subevents_by_parent.get(int(event_id)),
            user_program=user_program,
            now_dt=ref_now,
        )
        return {"event": item}

    return await asyncio.to_thread(_load_single)


@router.patch("/api/client/profile")
async def api_update_client_profile(
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Update `users.username`, `weights`, `preferred_topics`, `preferred_formats`, `default_coordinate`, or `credits`."""
    def _update() -> Dict[str, Any]:
        db = get_drl_db()
        updates: Dict[str, Any] = {}

        if "username" in body and body["username"] is not None:
            new_username = " ".join(str(body["username"]).split()).strip()
            if not new_username:
                raise HTTPException(status_code=400, detail="Tên người dùng không được để trống.")
            if len(new_username) < 2 or len(new_username) > 64:
                raise HTTPException(status_code=400, detail="Tên người dùng phải từ 2 đến 64 ký tự.")
            if new_username.upper() == "ADMIN" and str(user.user_id).strip().upper() != "ADMIN":
                raise HTTPException(status_code=400, detail="Không thể sử dụng tên người dùng này.")
            existing = db.fetch_one(
                "SELECT user_id FROM users WHERE username = ?;",
                (new_username,),
                table="users",
            )
            if existing and str(existing.get("user_id")) != str(user.user_id):
                raise HTTPException(status_code=409, detail="Tên người dùng này đã được sử dụng.")
            updates["username"] = new_username

        if "start_year" in body and body["start_year"] is not None:
            try:
                new_year = int(body["start_year"])
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="Năm nhập học không hợp lệ.")
            if not (2000 <= new_year <= 2100):
                raise HTTPException(status_code=400, detail="Năm nhập học phải từ 2000 đến 2100.")
            updates["start_year"] = new_year

        if "weights" in body and body["weights"] is not None:
            raw_list = body["weights"]
            if not isinstance(raw_list, list) or len(raw_list) != 4:
                raise HTTPException(status_code=400, detail="Trọng số không hợp lệ.")
            raw_w: List[float] = []
            for item in raw_list:
                if isinstance(item, bool):
                    raise HTTPException(status_code=400, detail="Trọng số không hợp lệ.")
                try:
                    val = float(item)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="Trọng số không hợp lệ.")
                if not math.isfinite(val):
                    raise HTTPException(status_code=400, detail="Trọng số không hợp lệ.")
                raw_w.append(max(0.0, val))
            s = sum(raw_w)
            norm_w = [round(x / s, 4) for x in raw_w] if s > 0 else [0.25, 0.25, 0.25, 0.25]
            diff = round(1.0 - sum(norm_w), 4)
            if diff != 0.0:
                target_idx = max(range(4), key=lambda idx: norm_w[idx])
                norm_w[target_idx] = round(max(0.0, norm_w[target_idx] + diff), 4)
            updates["weights"] = norm_w

        if "preferred_topics" in body and isinstance(body["preferred_topics"], list):
            updates["preferred_topics"] = [str(x).strip() for x in body["preferred_topics"] if str(x).strip()]
            if "faculty" not in body:
                for topic_item in updates["preferred_topics"]:
                    inferred_fac = normalize_faculty_token(topic_item)
                    if inferred_fac:
                        updates["faculty"] = inferred_fac
                        break

        if "faculty" in body:
            raw_faculty = str(body.get("faculty") or "").strip()
            if not raw_faculty:
                updates["faculty"] = None
            else:
                norm_fac = normalize_faculty_token(raw_faculty)
                if not norm_fac:
                    raise HTTPException(status_code=400, detail="Khoa không hợp lệ.")
                updates["faculty"] = norm_fac

        if "program" in body and body["program"] is not None:
            parsed_prog = parse_program_strict(body["program"])
            if not parsed_prog:
                raise HTTPException(
                    status_code=400,
                    detail="Chương trình đào tạo không hợp lệ. Vui lòng chọn 'Đề án' (de_an) hoặc 'Đại trà' (dai_tra).",
                )
            updates["program"] = parsed_prog

        if "preferred_formats" in body and isinstance(body["preferred_formats"], list):
            updates["preferred_formats"] = [str(x).strip() for x in body["preferred_formats"] if str(x).strip()]

        if "default_coordinate" in body:
            coord = str(body["default_coordinate"] or "").strip()
            updates["default_coordinate"] = coord or None

        if "credits" in body and isinstance(body["credits"], list) and len(body["credits"]) == 5:
            updates["credits"] = [max(0, int(x)) for x in body["credits"]]

        if "manual_penalty" in body:
            raw_pen = body["manual_penalty"]
            if raw_pen is None or raw_pen == "":
                updates["manual_penalty"] = 0
            elif isinstance(raw_pen, bool):
                raise HTTPException(status_code=400, detail="Điểm trừ thủ công phải là số nguyên <= 0.")
            else:
                try:
                    new_pen = int(raw_pen)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="Điểm trừ thủ công phải là số nguyên <= 0.")
                if new_pen > 0 or new_pen < -100:
                    raise HTTPException(status_code=400, detail="Điểm trừ thủ công phải nằm trong khoảng -100 đến 0.")
                updates["manual_penalty"] = new_pen

        if "target_score" in body:
            raw_target = body["target_score"]
            if raw_target is None or raw_target == "":
                updates["target_score"] = None
            elif isinstance(raw_target, bool):
                raise HTTPException(status_code=400, detail="Mục tiêu điểm rèn luyện không hợp lệ.")
            else:
                try:
                    new_target = int(raw_target)
                except (TypeError, ValueError):
                    raise HTTPException(status_code=400, detail="Mục tiêu điểm rèn luyện không hợp lệ.")
                if not (0 <= new_target <= 100):
                    raise HTTPException(status_code=400, detail="Mục tiêu điểm rèn luyện phải từ 0 đến 100.")
                updates["target_score"] = new_target

        if "email_notifications_enabled" in body and body["email_notifications_enabled"] is not None:
            updates["email_notifications_enabled"] = bool(body["email_notifications_enabled"])

        if "has_completed_tour" in body and body["has_completed_tour"] is not None:
            updates["has_completed_tour"] = bool(body["has_completed_tour"])

        if updates:
            db.update_records("users", updates, {"user_id": user.user_id})
            if "program" in updates:
                db.recalculate_user_subscription_semesters(user.user_id, program=updates["program"])
            if "manual_penalty" in updates:
                sync_user_penalty_points(user.user_id, db=db)
            try:
                svc = get_prototype_service()
                svc.sync_db_user_profile(
                    user.user_id,
                    reset_current_weights=("weights" in updates),
                )
            except Exception:
                pass
        return _build_dashboard_payload(db, user.user_id)

    return await asyncio.to_thread(_update)


def _format_conflict_time_label(start_dt: datetime, end_dt: datetime, *, all_day: bool = False) -> str:
    """Format a compact `dd/mm HH:MM–HH:MM` (or `Cả ngày dd/mm`) conflict label in UTC+7."""
    s_local = start_dt.astimezone(UTC7_TIMEZONE)
    e_local = end_dt.astimezone(UTC7_TIMEZONE)
    if all_day:
        return f"Cả ngày {s_local:%d/%m}"
    if s_local.date() == e_local.date():
        return f"{s_local:%d/%m %H:%M}–{e_local:%H:%M}"
    return f"{s_local:%d/%m %H:%M}–{e_local:%d/%m %H:%M}"


def _parse_gcal_event_bounds(g_ev: Dict[str, Any]) -> Optional[Tuple[datetime, datetime]]:
    """Parse start/end bounds from a `list_events_for_range` event dict."""
    s_raw = str(g_ev.get("start") or "").strip()
    e_raw = str(g_ev.get("end") or "").strip()
    if not s_raw or not e_raw:
        return None
    if g_ev.get("all_day"):
        try:
            d_start = datetime.strptime(s_raw[:10], "%Y-%m-%d").date()
            d_end = datetime.strptime(e_raw[:10], "%Y-%m-%d").date()
        except ValueError:
            return None
        return (
            datetime.combine(d_start, datetime.min.time(), tzinfo=UTC7_TIMEZONE),
            datetime.combine(d_end, datetime.min.time(), tzinfo=UTC7_TIMEZONE),
        )
    g_start = _parse_iso_utc7(s_raw)
    g_end = _parse_iso_utc7(e_raw)
    if g_start is None or g_end is None or g_end <= g_start:
        return None
    return g_start, g_end


@router.get("/api/client/events/{event_id}/conflict-check")
async def api_check_event_conflict(
    event_id: int,
    request: Request,
    user: User = Depends(require_current_user),
):
    """Check whether registering for `event_id` conflicts with Google Calendar or registered DRL events."""
    calendar_token = None
    try:
        from src.backend.google_web import credential

        calendar_token = credential(request)
    except Exception:
        calendar_token = None

    def _load_event_and_subs() -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]]]:
        db = get_drl_db()
        ev_row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
        if not ev_row or bool(ev_row.get("is_cancelled", False)):
            return None, []
        sub_rows = db.fetch_all(
            """
            SELECT e.event_id, e.title, e.location, e.event_start_datetime, e.event_end_datetime
            FROM event_subscription s
            JOIN events e ON e.event_id = s.event_id
            WHERE s.user_id = ?
              AND s.event_id != ?
              AND COALESCE(e.is_cancelled, FALSE) = FALSE
              AND LOWER(TRIM(COALESCE(s.status, ''))) IN ('registered', 'in_progress');
            """,
            (user.user_id, int(event_id)),
            table="event_subscription",
        )
        return ev_row, sub_rows

    ev, sub_rows = await asyncio.to_thread(_load_event_and_subs)
    if ev is None:
        raise HTTPException(status_code=404, detail="Event not found or cancelled.")

    ev_start = _parse_iso_utc7(ev.get("event_start_datetime"))
    if ev_start is None:
        return {
            "event_id": int(event_id),
            "has_conflict": False,
            "conflicts": [],
            "google_calendar_checked": bool(calendar_token and calendar_token.get("access_token")),
        }

    ev_end = _parse_iso_utc7(ev.get("event_end_datetime"))
    if ev_end is None or ev_end <= ev_start:
        ev_end = ev_start + timedelta(hours=2)

    conflicts: List[Dict[str, Any]] = []

    google_checked = False
    if calendar_token and calendar_token.get("access_token"):
        try:
            from src.backend.calendar_service import list_events_for_range

            g_data = await asyncio.to_thread(
                list_events_for_range,
                calendar_token["access_token"],
                time_min=ev_start,
                time_max=ev_end,
            )
            google_checked = True
            for g_ev in g_data.get("events") or []:
                if str(g_ev.get("transparency") or "").lower() == "transparent":
                    continue
                bounds = _parse_gcal_event_bounds(g_ev)
                if bounds is None:
                    continue
                g_start, g_end = bounds
                if ev_start < g_end and ev_end > g_start:
                    cal_name = str(g_ev.get("calendar_summary") or "").strip()
                    conflicts.append(
                        {
                            "source": "google_calendar",
                            "source_label": f"Google Calendar ({cal_name})" if cal_name else "Google Calendar",
                            "title": str(g_ev.get("summary") or "(Không có tiêu đề)"),
                            "start": str(g_ev.get("start") or ""),
                            "end": str(g_ev.get("end") or ""),
                            "time_label": _format_conflict_time_label(
                                g_start, g_end, all_day=bool(g_ev.get("all_day"))
                            ),
                            "location": str(g_ev.get("location") or ""),
                        }
                    )
        except Exception:
            google_checked = False

    for sub in sub_rows:
        s_start = _parse_iso_utc7(sub.get("event_start_datetime"))
        if s_start is None:
            continue
        s_end = _parse_iso_utc7(sub.get("event_end_datetime"))
        if s_end is None or s_end <= s_start:
            s_end = s_start + timedelta(hours=2)
        if ev_start < s_end and ev_end > s_start:
            conflicts.append(
                {
                    "source": "drl_subscription",
                    "source_label": "Hoạt động ĐRL đã đăng ký",
                    "title": str(sub.get("title") or f"Sự kiện #{sub.get('event_id')}"),
                    "start": str(sub.get("event_start_datetime") or ""),
                    "end": str(sub.get("event_end_datetime") or ""),
                    "time_label": _format_conflict_time_label(s_start, s_end),
                    "location": str(sub.get("location") or ""),
                }
            )

    return {
        "event_id": int(event_id),
        "has_conflict": bool(conflicts),
        "conflicts": conflicts,
        "google_calendar_checked": google_checked,
    }


def _get_google_calendar_access_token(request: Request) -> Optional[str]:
    """Return the user's Google Calendar OAuth access token if connected, else `None`."""
    try:
        from src.backend.google_web import credential

        tok = credential(request)
        if isinstance(tok, dict) and tok.get("access_token"):
            return str(tok["access_token"])
    except Exception:
        pass
    return None


def _sync_registered_event_to_google_calendar(
    access_token: Optional[str],
    ev: Optional[Dict[str, Any]],
) -> bool:
    """Best-effort: add a newly registered DRL event to the user's primary Google Calendar."""
    if not access_token or not ev:
        return False
    ev_start = _parse_iso_utc7(ev.get("event_start_datetime"))
    if ev_start is None:
        return False
    ev_end = _parse_iso_utc7(ev.get("event_end_datetime"))
    if ev_end is None or ev_end <= ev_start:
        ev_end = ev_start + timedelta(hours=2)
    title = str(ev.get("title") or "").strip()
    if not title:
        return False
    payload: Dict[str, Any] = {
        "summary": title,
        "all_day": False,
        "start": ev_start.isoformat(),
        "end": ev_end.isoformat(),
        "location": str(ev.get("location") or "").strip(),
        "description": str(ev.get("description") or "").strip(),
        "transparency": "opaque",
    }
    try:
        from src.backend.calendar_service import create_calendar_event

        create_calendar_event(access_token, payload, calendar_id="primary")
        return True
    except Exception:
        return False


@router.post("/api/client/subscriptions")
async def api_subscribe_event(
    request: Request,
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Client Step 4: Subscribe to an event (`registered` if `registration_url IS NULL`, else `interested`)."""
    if body.get("event_id") is None:
        raise HTTPException(status_code=400, detail="event_id is required.")
    eid = int(body["event_id"])
    gcal_access_token = _get_google_calendar_access_token(request)

    def _subscribe() -> Dict[str, Any]:
        db = get_drl_db()
        ev = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (eid,), table="events")
        if not ev or bool(ev.get("is_cancelled", False)):
            raise HTTPException(status_code=404, detail="Event not found or cancelled.")

        existing_rows = db.fetch_all(
            "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, eid),
            table="event_subscription",
        )
        existing_by_role = {normalize_role(r.get("role")): r for r in existing_rows}
        existing = existing_rows[0] if existing_rows else None
        reg_url = str(ev.get("registration_url") or "").strip()
        initial_status = "registered" if not reg_url else "interested"
        requested_status = str(body.get("status") or "").strip().lower()
        if requested_status == "done":
            raise HTTPException(
                status_code=400,
                detail="Bạn cần đăng ký tham gia và chờ sự kiện bắt đầu trước khi đánh dấu hoàn thành.",
            )
        if requested_status in ("interested", "registered"):
            initial_status = requested_status
        elif requested_status and requested_status not in VALID_SUBSCRIPTION_STATUSES:
            raise HTTPException(status_code=400, detail=f"Invalid status '{requested_status}'.")

        u_row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (user.user_id,), table="users")
        user_program = normalize_program((u_row or {}).get("program"))
        sub_semester = infer_event_semester(ev, program=user_program)

        raw_roles = body.get("roles")
        target_roles: List[str] = []
        if isinstance(raw_roles, list):
            for r_item in raw_roles:
                nr = normalize_role(r_item)
                if nr not in target_roles:
                    target_roles.append(nr)
        if not target_roles:
            target_roles = [normalize_role(body.get("role") or (existing.get("role") if existing else "participant"))]

        gain_val = _clamp01(body.get("gain"))
        if gain_val is None and existing and existing.get("gain") is not None:
            gain_val = _clamp01(existing.get("gain"))
        if gain_val is None and u_row is not None:
            calc = CreditCalculator(db=db)
            gain_val = round(calc.gain_calc(ev, u_row), 6)

        was_registered = any(
            str(r.get("status") or "").strip().lower() in ("registered", "in_progress", "done")
            for r in existing_rows
        )
        record: Dict[str, Any] = {}
        for role_val in target_roles:
            ex_role = existing_by_role.get(role_val)
            record = {
                "user_id": user.user_id,
                "event_id": eid,
                "gain": gain_val,
                "fit": _clamp01(body.get("fit")) if body.get("fit") is not None else (ex_role.get("fit") if ex_role else None),
                "interested": _clamp01(body.get("interested")) if body.get("interested") is not None else (ex_role.get("interested") if ex_role else None),
                "urgency": _clamp01(body.get("urgency")) if body.get("urgency") is not None else (ex_role.get("urgency") if ex_role else None),
                "role": role_val,
                "status": ex_role["status"] if (ex_role and not body.get("status")) else initial_status,
                "credit": ex_role.get("credit") if ex_role else None,
                "penalty_credit": min(0, int(ex_role.get("penalty_credit") or 0)) if ex_role else 0,
                "other_awards": ex_role.get("other_awards") if ex_role else (existing.get("other_awards") if existing else ""),
                "semester": sub_semester,
            }
            db.insert_record("event_subscription", record, or_replace=True, raise_on_error=True)
        gcal_added = False
        if record["status"] == "registered" and not was_registered:
            gcal_added = _sync_registered_event_to_google_calendar(gcal_access_token, ev)
        if record["status"] == "done" and record["credit"] is None:
            finalize_completed_subscriptions(user.user_id, db=db)
        elif record["status"] == "missed":
            apply_subscription_penalty_for_status(user.user_id, eid, "missed", db=db)

        if eid in _get_hidden_event_int_ids(user.user_id):
            _revert_client_behavior_safe(user.user_id, eid, ("dismiss",))

        behavior_action = (
            "joined"
            if record["status"] in ("registered", "in_progress", "done")
            else "save"
        )
        _record_client_behavior_safe(
            user.user_id,
            eid,
            behavior_action,
            score_components={
                "gain": record.get("gain"),
                "fit": record.get("fit"),
                "interest": record.get("interested"),
                "urgency": record.get("urgency"),
            },
            event_title=str(ev.get("title") or "").strip() or None,
        )

        return {
            "ok": True,
            "subscription_status": record["status"],
            "registration_url": reg_url or None,
            "google_calendar_added": gcal_added,
            "dashboard": _build_dashboard_payload(db, user.user_id),
        }

    return await asyncio.to_thread(_subscribe)


def _adjust_user_category_credit(db, user_id: str, category: Optional[int], delta: int) -> None:
    """Adjust `users.credits[category - 1]` by `delta`, clamped to `[0, rubric.max_credit[category - 1]]`."""
    if not delta or category is None or not (1 <= int(category) <= 5):
        return
    u_row = db.fetch_one("SELECT credits, school_id FROM users WHERE user_id = ?;", (user_id,), table="users")
    if not u_row:
        return
    max_caps = list(DEFAULT_MAX_CREDIT)
    if u_row.get("school_id") is not None:
        r_row = db.fetch_one(
            "SELECT max_credit FROM rubric WHERE school_id = ?;",
            (int(u_row["school_id"]),),
            table="rubric",
        )
        if r_row and r_row.get("max_credit"):
            decoded = decode_json_list(r_row["max_credit"], list(DEFAULT_MAX_CREDIT))
            max_caps = [int(decoded[i]) if i < len(decoded) else DEFAULT_MAX_CREDIT[i] for i in range(5)]

    raw_credits = decode_json_list(u_row.get("credits"), [0, 0, 0, 0, 0])
    u_ints = [int(raw_credits[i]) if i < len(raw_credits) else 0 for i in range(5)]
    idx = int(category) - 1
    u_ints[idx] = min(max_caps[idx], max(0, u_ints[idx] + int(delta)))
    db.update_records("users", {"credits": u_ints}, {"user_id": user_id})


@router.patch("/api/client/subscriptions/{event_id}")
async def api_update_subscription_lifecycle(
    event_id: int,
    request: Request,
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Client Steps 5–7 (`PRG(U)` + `CRD(U)`): Update subscription `status`/`role` and finalize `'done'` credits."""
    gcal_access_token = _get_google_calendar_access_token(request)

    def _update_sub() -> Dict[str, Any]:
        db = get_drl_db()
        existing_rows = db.fetch_all(
            "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, int(event_id)),
            table="event_subscription",
        )
        if not existing_rows:
            raise HTTPException(status_code=404, detail="Subscription not found.")
        existing = existing_rows[0]
        existing_by_role = {normalize_role(r.get("role")): r for r in existing_rows}

        # Multi-role sync mode: `roles: [...]` creates records for newly selected roles and deletes deselected ones
        if "roles" in body and isinstance(body["roles"], list):
            requested_roles: List[str] = []
            for r_item in body["roles"]:
                nr = normalize_role(r_item)
                if nr not in requested_roles:
                    requested_roles.append(nr)

            ev_row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
            cat = None
            if ev_row:
                _, inferred_cat = infer_rubric_item(ev_row)
                ev_maj_cat, _ = parse_event_category(ev_row.get("category"))
                cat = ev_maj_cat if ev_maj_cat is not None else inferred_cat

            # If a deselected `'done'` role held credit while other `'done'` role(s) remain,
            # reset and recalculate remaining `'done'` role(s) so net credit reflects remaining max role.
            removed_done_credit = sum(
                int(old_row.get("credit") or 0)
                for old_role, old_row in existing_by_role.items()
                if old_role not in requested_roles and old_row.get("status") == "done"
            )
            remaining_done_roles = [
                r_name
                for r_name in requested_roles
                if r_name in existing_by_role and existing_by_role[r_name].get("status") == "done"
            ]
            if removed_done_credit > 0 and remaining_done_roles:
                total_done_credit = sum(
                    int(r.get("credit") or 0)
                    for r in existing_by_role.values()
                    if r.get("status") == "done" and int(r.get("credit") or 0) > 0
                )
                if total_done_credit > 0:
                    _adjust_user_category_credit(db, user.user_id, cat, -total_done_credit)
                db.update_records(
                    "event_subscription",
                    {"credit": None},
                    {"user_id": user.user_id, "event_id": int(event_id), "status": "done"},
                )

            # Delete deselected roles (and rollback their finalized credits if not already rolled back above)
            for old_role, old_row in list(existing_by_role.items()):
                if old_role not in requested_roles:
                    if not (removed_done_credit > 0 and remaining_done_roles):
                        if old_row.get("status") == "done" and int(old_row.get("credit") or 0) > 0:
                            _adjust_user_category_credit(db, user.user_id, cat, -int(old_row["credit"]))
                    db.delete_records(
                        "event_subscription",
                        {"user_id": user.user_id, "event_id": int(event_id), "role": old_role},
                    )

            if not requested_roles:
                sync_user_penalty_points(user.user_id, db=db)
                _revert_client_behavior_safe(user.user_id, int(event_id), ("save", "joined"))
                return {
                    "ok": True,
                    "removed": True,
                    "roles": [],
                    "finalized": [],
                    "google_calendar_added": False,
                    "dashboard": _build_dashboard_payload(db, user.user_id),
                }

            # Create records for newly selected roles
            u_row = db.fetch_one("SELECT program FROM users WHERE user_id = ?;", (user.user_id,), table="users")
            sub_sem = existing.get("semester") or infer_event_semester(
                ev_row, program=normalize_program((u_row or {}).get("program"))
            )
            template_status = str(body.get("status") or existing.get("status") or "interested").strip()
            if template_status not in VALID_SUBSCRIPTION_STATUSES:
                raise HTTPException(status_code=400, detail=f"Invalid status '{template_status}'.")
            for new_role in requested_roles:
                if new_role not in existing_by_role:
                    db.insert_record(
                        "event_subscription",
                        {
                            "user_id": user.user_id,
                            "event_id": int(event_id),
                            "gain": existing.get("gain"),
                            "fit": existing.get("fit"),
                            "interested": existing.get("interested"),
                            "urgency": existing.get("urgency"),
                            "role": new_role,
                            "status": template_status,
                            "credit": None,
                            "penalty_credit": 0,
                            "other_awards": existing.get("other_awards") or "",
                            "semester": sub_sem,
                        },
                        or_replace=True,
                        raise_on_error=True,
                    )

            # Refresh existing_rows after role add/delete so optional status update below applies cleanly
            existing_rows = db.fetch_all(
                "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                (user.user_id, int(event_id)),
                table="event_subscription",
            )
            existing = existing_rows[0]
            body_without_roles = {k: v for k, v in body.items() if k not in ("roles", "role")}
            if not body_without_roles.get("status"):
                sync_user_penalty_points(user.user_id, db=db)
                finalized = finalize_completed_subscriptions(user.user_id, db=db)
                return {
                    "ok": True,
                    "roles": requested_roles,
                    "finalized": finalized,
                    "google_calendar_added": False,
                    "dashboard": _build_dashboard_payload(db, user.user_id),
                }

        updates: Dict[str, Any] = {}
        if body.get("role") and "roles" not in body:
            updates["role"] = normalize_role(body["role"])
        if body.get("status"):
            st = str(body["status"]).strip()
            if st not in VALID_SUBSCRIPTION_STATUSES:
                raise HTTPException(status_code=400, detail=f"Invalid status '{st}'.")
            if st == "done" and str(existing.get("status") or "").strip().lower() != "done":
                cur_status = str(existing.get("status") or "").strip().lower()
                ev_check = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
                is_mand_recovery = bool(
                    cur_status == "missed"
                    and (
                        int(existing.get("penalty_credit") or 0) < 0
                        or (ev_check and (bool(ev_check.get("is_mandatory")) or int(ev_check.get("penalty_credit") or 0) < 0))
                    )
                )
                if cur_status not in ("registered", "in_progress") and not is_mand_recovery:
                    raise HTTPException(
                        status_code=400,
                        detail="Bạn cần đăng ký tham gia trước khi đánh dấu hoàn thành.",
                    )
                if ev_check:
                    now_dt = datetime.now(UTC7_TIMEZONE)
                    ev_start = _parse_iso_utc7(ev_check.get("event_start_datetime"))
                    if ev_start is not None and now_dt < ev_start:
                        raise HTTPException(
                            status_code=400,
                            detail=f"Sự kiện chưa bắt đầu (bắt đầu lúc {ev_start.strftime('%d/%m/%Y %H:%M')}). Chỉ có thể đánh dấu hoàn thành sau khi sự kiện bắt đầu.",
                        )
            updates["status"] = st

        # Rollback previously finalized credits if leaving `'done'` (e.g. `done` -> `missed`)
        if (
            "status" in updates
            and updates["status"] != "done"
        ):
            total_old_credit = sum(
                int(r.get("credit") or 0)
                for r in existing_rows
                if r.get("status") == "done" and int(r.get("credit") or 0) > 0
            )
            if total_old_credit > 0:
                ev_row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
                cat = None
                if ev_row:
                    _, inferred_cat = infer_rubric_item(ev_row)
                    ev_maj_cat, _ = parse_event_category(ev_row.get("category"))
                    cat = ev_maj_cat if ev_maj_cat is not None else inferred_cat
                _adjust_user_category_credit(db, user.user_id, cat, -total_old_credit)
            updates["credit"] = None

        # If single role changed on an already-done subscription, recalculate credit & adjust users.credits
        if (
            len(existing_rows) == 1
            and existing.get("status") == "done"
            and existing.get("credit") is not None
            and "role" in updates
            and updates["role"] != normalize_role(existing.get("role"))
            and updates.get("status", "done") == "done"
        ):
            ev_row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
            if ev_row:
                calc = CreditCalculator(db=db)
                est = calc.estimate_event_credit(ev_row, role=updates["role"])
                old_credit = int(existing.get("credit") or 0)
                new_credit = int(est.credit)
                updates["credit"] = new_credit
                ev_maj_cat, _ = parse_event_category(ev_row.get("category"))
                cat = ev_maj_cat if ev_maj_cat is not None else est.category
                _adjust_user_category_credit(db, user.user_id, cat, new_credit - old_credit)

        if updates:
            if "role" in updates and len(existing_rows) == 1:
                db.update_records(
                    "event_subscription",
                    updates,
                    {"user_id": user.user_id, "event_id": int(event_id), "role": normalize_role(existing.get("role"))},
                )
            else:
                non_role_updates = {k: v for k, v in updates.items() if k != "role"}
                if non_role_updates:
                    db.update_records(
                        "event_subscription",
                        non_role_updates,
                        {"user_id": user.user_id, "event_id": int(event_id)},
                    )

        if "status" in updates and updates["status"] != "done":
            apply_subscription_penalty_for_status(user.user_id, int(event_id), updates["status"], db=db)

        finalized = []
        if updates.get("status") == "done" or (existing.get("status") == "done" and existing.get("credit") is None):
            finalized = finalize_completed_subscriptions(user.user_id, db=db)

        prev_status = str(existing.get("status") or "").strip().lower()
        new_status = str(updates.get("status") or prev_status).strip().lower()

        if prev_status in ("registered", "in_progress", "done") and new_status in ("interested", "missed"):
            _revert_client_behavior_safe(user.user_id, int(event_id), ("joined",))
            if new_status == "interested":
                ev_meta = db.fetch_one("SELECT title FROM events WHERE event_id = ?;", (int(event_id),), table="events")
                _record_client_behavior_safe(
                    user.user_id,
                    int(event_id),
                    "save",
                    score_components={
                        "gain": existing.get("gain"),
                        "fit": existing.get("fit"),
                        "interest": existing.get("interested"),
                        "urgency": existing.get("urgency"),
                    },
                    event_title=str(ev_meta.get("title") or "").strip() if ev_meta else None,
                )
        elif updates.get("status") in ("registered", "done"):
            ev_meta = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
            _record_client_behavior_safe(
                user.user_id,
                int(event_id),
                "joined",
                score_components={
                    "gain": existing.get("gain"),
                    "fit": existing.get("fit"),
                    "interest": existing.get("interested"),
                    "urgency": existing.get("urgency"),
                },
                event_title=str(ev_meta.get("title") or "").strip() if ev_meta else None,
            )

        was_registered = str(existing.get("status") or "").strip().lower() in (
            "registered",
            "in_progress",
            "done",
        )
        gcal_added = False
        if updates.get("status") == "registered" and not was_registered:
            ev_for_gcal = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
            gcal_added = _sync_registered_event_to_google_calendar(gcal_access_token, ev_for_gcal)

        return {
            "ok": True,
            "finalized": finalized,
            "google_calendar_added": gcal_added,
            "dashboard": _build_dashboard_payload(db, user.user_id),
        }

    return await asyncio.to_thread(_update_sub)


@router.delete("/api/client/subscriptions/{event_id}")
async def api_remove_subscription(
    event_id: int,
    role: Optional[str] = Query(None, description="Optional specific role to remove; omit to remove all roles for this event"),
    user: User = Depends(require_current_user),
):
    """Remove `event_subscription` row(s) and rollback any finalized credit if `'done'`."""
    def _remove() -> Dict[str, Any]:
        db = get_drl_db()
        if role:
            norm_r = normalize_role(role)
            existing_rows = db.fetch_all(
                "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ? AND role = ?;",
                (user.user_id, int(event_id), norm_r),
                table="event_subscription",
            )
            where_del: Dict[str, Any] = {"user_id": user.user_id, "event_id": int(event_id), "role": norm_r}
        else:
            existing_rows = db.fetch_all(
                "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
                (user.user_id, int(event_id)),
                table="event_subscription",
            )
            where_del = {"user_id": user.user_id, "event_id": int(event_id)}

        total_credit_to_rollback = sum(
            int(r.get("credit") or 0)
            for r in existing_rows
            if r.get("status") == "done" and int(r.get("credit") or 0) > 0
        )
        if total_credit_to_rollback > 0:
            ev_row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
            cat = None
            if ev_row:
                _, inferred_cat = infer_rubric_item(ev_row)
                ev_maj_cat, _ = parse_event_category(ev_row.get("category"))
                cat = ev_maj_cat if ev_maj_cat is not None else inferred_cat
            _adjust_user_category_credit(db, user.user_id, cat, -total_credit_to_rollback)

        db.delete_records("event_subscription", where_del)
        remaining = db.fetch_all(
            "SELECT 1 FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, int(event_id)),
        )
        sync_user_penalty_points(user.user_id, db=db)
        if not remaining:
            _revert_client_behavior_safe(user.user_id, int(event_id), ("save", "joined"))
            ev_dir = EVIDENCE_ROOT / _safe_segment(user.user_id) / str(int(event_id))
            shutil.rmtree(ev_dir, ignore_errors=True)
        return {"ok": True, "dashboard": _build_dashboard_payload(db, user.user_id)}

    return await asyncio.to_thread(_remove)


@router.post("/api/client/subscriptions/{event_id}/evidence")
async def api_upload_evidence_file(
    event_id: int,
    request: Request,
    filename: str = Query("", description="Original filename (.pdf, .png, .jpg)"),
    x_filename: str = Header(default=""),
    user: User = Depends(require_current_user),
):
    """Upload a PDF/PNG/JPG evidence file (`<= 10 MB`) for a subscribed activity."""
    content_type = (request.headers.get("content-type") or "").lower()
    raw_bytes: bytes
    orig_name = unquote(filename or x_filename or "").strip()

    if "application/json" in content_type:
        body = await request.json()
        orig_name = str(body.get("filename") or orig_name).strip()
        b64_data = str(body.get("data_base64") or "")
        if "," in b64_data:
            b64_data = b64_data.split(",", 1)[1]
        try:
            raw_bytes = base64.b64decode(b64_data)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid base64 payload: {exc}") from exc
    else:
        raw_bytes = await request.body()

    if not orig_name:
        raise HTTPException(status_code=400, detail="Thiếu tên tệp minh chứng.")
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_EVIDENCE_EXTS:
        raise HTTPException(status_code=400, detail="Chỉ hỗ trợ tệp PDF, PNG hoặc JPG.")
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Tệp minh chứng rỗng.")
    if len(raw_bytes) > MAX_EVIDENCE_BYTES:
        raise HTTPException(status_code=413, detail="Dung lượng tệp vượt quá giới hạn 10 MB.")

    def _save_evidence() -> Dict[str, Any]:
        db = get_drl_db()
        sub = db.fetch_one(
            "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, int(event_id)),
            table="event_subscription",
        )
        if not sub:
            raise HTTPException(status_code=404, detail="Bạn chưa đăng ký hoạt động này.")

        file_id = uuid.uuid4().hex[:12]
        safe_stem = _safe_segment(Path(orig_name).stem)[:80]
        stored_name = f"{file_id}_{safe_stem}{ext}"
        target_dir = EVIDENCE_ROOT / _safe_segment(user.user_id) / str(int(event_id))
        target_dir.mkdir(parents=True, exist_ok=True)
        target_path = target_dir / stored_name
        target_path.write_bytes(raw_bytes)

        ev_list = _parse_evidence_list(sub.get("other_awards"))
        entry = {
            "file_id": file_id,
            "stored_name": stored_name,
            "filename": Path(orig_name).name,
            "file_type": "PDF" if ext == ".pdf" else ext.lstrip(".").upper(),
            "size_bytes": len(raw_bytes),
            "uploaded_at": now_iso_utc7(),
            "url": f"/api/client/evidence/{int(event_id)}/{file_id}",
        }
        ev_list.append(entry)
        db.update_records(
            "event_subscription",
            {"other_awards": _serialize_evidence_list(ev_list)},
            {"user_id": user.user_id, "event_id": int(event_id)},
        )
        return {
            "ok": True,
            "file": entry,
            "evidence_files": ev_list,
            "dashboard": _build_dashboard_payload(db, user.user_id),
        }

    return await asyncio.to_thread(_save_evidence)


@router.get("/api/client/evidence/{event_id}/{file_id}")
def api_preview_evidence_file(
    event_id: int,
    file_id: str,
    user: User = Depends(require_current_user),
):
    """Serve an uploaded evidence file inline for previewing (`👁`)."""
    db = get_drl_db()
    sub = db.fetch_one(
        "SELECT other_awards FROM event_subscription WHERE user_id = ? AND event_id = ?;",
        (user.user_id, int(event_id)),
        table="event_subscription",
    )
    if not sub:
        raise HTTPException(status_code=404, detail="Subscription not found.")
    ev_list = _parse_evidence_list(sub.get("other_awards"))
    matched = next((f for f in ev_list if str(f.get("file_id")) == file_id), None)
    if not matched or not matched.get("stored_name"):
        raise HTTPException(status_code=404, detail="Evidence file not found.")

    base = (EVIDENCE_ROOT / _safe_segment(user.user_id) / str(int(event_id))).resolve()
    target = (base / str(matched["stored_name"])).resolve()
    if base not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Evidence file missing on disk.")

    media_type = ALLOWED_EVIDENCE_EXTS.get(target.suffix.lower(), "application/octet-stream")
    return FileResponse(target, media_type=media_type, filename=matched.get("filename"))


@router.delete("/api/client/subscriptions/{event_id}/evidence/{file_id}")
async def api_delete_evidence_file(
    event_id: int,
    file_id: str,
    user: User = Depends(require_current_user),
):
    """Delete an uploaded evidence file (`🗑`) and update `event_subscription.other_awards`."""
    def _delete_ev() -> Dict[str, Any]:
        db = get_drl_db()
        sub = db.fetch_one(
            "SELECT other_awards FROM event_subscription WHERE user_id = ? AND event_id = ?;",
            (user.user_id, int(event_id)),
            table="event_subscription",
        )
        if not sub:
            raise HTTPException(status_code=404, detail="Subscription not found.")
        ev_list = _parse_evidence_list(sub.get("other_awards"))
        kept: List[Dict[str, Any]] = []
        for f in ev_list:
            if str(f.get("file_id")) == file_id:
                sname = f.get("stored_name")
                if sname:
                    p = EVIDENCE_ROOT / _safe_segment(user.user_id) / str(int(event_id)) / str(sname)
                    p.unlink(missing_ok=True)
            else:
                kept.append(f)

        db.update_records(
            "event_subscription",
            {"other_awards": _serialize_evidence_list(kept)},
            {"user_id": user.user_id, "event_id": int(event_id)},
        )
        return {
            "ok": True,
            "evidence_files": kept,
            "dashboard": _build_dashboard_payload(db, user.user_id),
        }

    return await asyncio.to_thread(_delete_ev)


@router.post("/api/client/notifications/read")
async def api_mark_notifications_read(
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Mark a single notification (`notification_id`) or all notifications as read."""
    def _mark() -> Dict[str, Any]:
        db = get_drl_db()
        nid = body.get("notification_id")
        res = mark_notifications_read(
            user.user_id,
            notification_id=int(nid) if nid is not None else None,
            db=db,
            limit=50,
        )
        return {
            "ok": True,
            "unread_count": res["unread_count"],
            "items": res["items"],
        }

    return await asyncio.to_thread(_mark)


@router.post("/api/client/pet/state")
async def api_update_pet_state(
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Persist virtual pet preferences (Focus Mode, mood, draggable position) to the database."""
    allowed_moods = {"idle", "urgent", "recommend", "celebrate", "conflict", "focus"}

    def _clamp_ratio(val: Any) -> Optional[float]:
        if val is None:
            return None
        try:
            f = float(val)
        except (TypeError, ValueError):
            return None
        return round(min(1.0, max(0.0, f)), 5)

    def _save() -> Dict[str, Any]:
        db = get_drl_db()
        existing = db.fetch_one(
            "SELECT focus_mode, last_mood, pos_x, pos_y FROM user_pet_state WHERE user_id = ?;",
            (user.user_id,),
            table="user_pet_state",
        )
        focus_mode = (
            bool(body["focus_mode"])
            if "focus_mode" in body
            else (bool(existing.get("focus_mode", False)) if existing else False)
        )
        raw_mood = str(body.get("last_mood") or (existing.get("last_mood") if existing else "idle") or "idle")
        last_mood = raw_mood if raw_mood in allowed_moods else "idle"
        pos_x = (
            _clamp_ratio(body["pos_x"])
            if "pos_x" in body
            else (_clamp_ratio(existing.get("pos_x")) if existing else None)
        )
        pos_y = (
            _clamp_ratio(body["pos_y"])
            if "pos_y" in body
            else (_clamp_ratio(existing.get("pos_y")) if existing else None)
        )
        now_str = now_iso_utc7()

        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO user_pet_state (user_id, focus_mode, last_mood, pos_x, pos_y, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id) DO UPDATE SET
                    focus_mode = excluded.focus_mode,
                    last_mood = excluded.last_mood,
                    pos_x = excluded.pos_x,
                    pos_y = excluded.pos_y,
                    updated_at = excluded.updated_at;
                """,
                (user.user_id, 1 if focus_mode else 0, last_mood, pos_x, pos_y, now_str),
            )
        return {
            "ok": True,
            "pet_state": {
                "focus_mode": focus_mode,
                "last_mood": last_mood,
                "pos_x": pos_x,
                "pos_y": pos_y,
                "updated_at": now_str,
            },
        }

    return await asyncio.to_thread(_save)


@router.post("/api/client/inbox")
async def api_client_forward_email(
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Client Step 8 (`EML(U) -> EXT(S) -> CLF(S) -> CRD(S)`): Forward an event email from a student session."""
    content = str(body.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="Nội dung email không được để trống.")
    subject = str(body.get("subject") or "").strip() or None
    sender = (
        str(body.get("sender") or "").strip()
        or getattr(user, "email", None)
        or str(user.username or user.user_id)
    )
    message_id = str(body.get("message_id") or "").strip() or None

    from events import ingest_email_message

    result = await asyncio.to_thread(
        ingest_email_message,
        content=content,
        subject=subject,
        client_id=user.user_id,
        message_id=message_id,
        sender=sender,
    )
    await manager.broadcast_to_all({"event": "inbox_updated", "result": result, "refresh_tree": True})
    if result.get("is_updated") and result.get("event"):
        await manager.broadcast_event_updated(result["event"], result.get("changes"))
    return {"ok": True, "result": result}


_RESERVED_FB_NON_FANPAGE_SEGMENTS = frozenset(
    {
        "share",
        "reel",
        "reels",
        "watch",
        "photo",
        "photo.php",
        "photos",
        "videos",
        "events",
        "groups",
        "story.php",
        "permalink.php",
        "login",
        "login.php",
        "marketplace",
        "gaming",
        "recover",
        "help",
        "settings",
        "messages",
        "notifications",
        "friends",
        "bookmarks",
    }
)


def _validate_submitted_facebook_fanpage_url(raw_url: str) -> str:
    """Validate that `raw_url` points to a Facebook fanpage and return its canonical URL."""
    candidate = str(raw_url or "").strip()
    if not candidate:
        raise HTTPException(status_code=400, detail="Vui lòng nhập đường dẫn Fanpage Facebook.")

    if not candidate.lower().startswith(("http://", "https://")):
        low = candidate.lower()
        if low.startswith(("facebook.com/", "www.facebook.com/", "m.facebook.com/", "web.facebook.com/", "fb.com/", "www.fb.com/")):
            candidate = "https://" + candidate
        else:
            raise HTTPException(
                status_code=400,
                detail="Vui lòng nhập đường dẫn Facebook hợp lệ (ví dụ: https://www.facebook.com/DoanHoiHCMUS).",
            )

    parsed = urlparse(candidate)
    host = (parsed.netloc or "").lower().split(":", 1)[0]
    is_fb_host = host in ("facebook.com", "fb.com") or host.endswith((".facebook.com", ".fb.com"))
    if not is_fb_host:
        raise HTTPException(
            status_code=400,
            detail="Chỉ chấp nhận đường dẫn thuộc tên miền facebook.com hoặc fb.com.",
        )

    path = parsed.path.strip("/")
    if not path:
        raise HTTPException(
            status_code=400,
            detail="Thiếu định danh trang Fanpage trong đường dẫn Facebook.",
        )

    if path.lower() == "profile.php":
        pid = (parse_qs(parsed.query).get("id") or [""])[0].strip()
        if not pid:
            raise HTTPException(
                status_code=400,
                detail="Đường dẫn profile.php thiếu tham số id của Fanpage.",
            )
    else:
        parts = [p for p in path.split("/") if p]
        if not parts:
            raise HTTPException(
                status_code=400,
                detail="Đường dẫn Fanpage Facebook không hợp lệ.",
            )
        if parts[0].lower() in _RESERVED_FB_NON_FANPAGE_SEGMENTS:
            raise HTTPException(
                status_code=400,
                detail="Đường dẫn này là bài viết/sự kiện/nhóm lẻ, không phải trang chính của Fanpage Facebook.",
            )

    try:
        canonical_url, _ = normalize_fb_url(candidate)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail=f"Đường dẫn Fanpage Facebook không hợp lệ: {exc}",
        ) from exc
    return canonical_url


@router.post("/api/client/fanpages")
async def api_client_submit_fanpage(
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Allow a student to submit a Facebook Fanpage URL to Admin `ING` (`fanpages` table)."""
    canonical_url = _validate_submitted_facebook_fanpage_url(str(body.get("url") or ""))
    raw_name = str(body.get("name") or "").strip() or None

    try:
        fp, created = await asyncio.to_thread(add_fanpage, canonical_url, raw_name)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    display_name = fp.name or fp.slug
    if not created:
        return {
            "ok": True,
            "created": False,
            "already_exists": True,
            "scrape_mode": "already_tracked",
            "fanpage": fp.to_dict(),
            "message": f'Fanpage "{display_name}" đã tồn tại trong danh sách theo dõi.',
        }

    scrape_res = await trigger_unified_scrape(fp.slug)
    scrape_mode = scrape_res.get("mode", "queued_for_actions")
    await manager.broadcast_to_all(
        {
            "event": "fanpage_submitted",
            "message": f"[ING] Sinh viên {user.username or user.user_id} đóng góp Fanpage mới: {display_name} ({fp.url})",
            "fanpage": fp.to_dict(),
            "submitted_by": user.username or user.user_id,
            "refresh_tree": True,
        }
    )
    return {
        "ok": True,
        "created": True,
        "already_exists": False,
        "scrape_mode": scrape_mode,
        "fanpage": fp.to_dict(),
        "message": f'Đã thêm Fanpage "{display_name}" và gửi tới Admin (ING) để thu thập hoạt động!',
    }


def _extract_slug_from_fb_url(url: str) -> str:
    try:
        _, slug = normalize_fb_url(url)
        return (slug or "").strip().lower()
    except Exception:
        return ""


def _list_fanpages_with_follow_state(db: DRLDatabaseManager, user_id: str) -> List[Dict[str, Any]]:
    """Return all tracked fanpages annotated with `is_followed` for `user_id`."""
    fps = db.fetch_all("SELECT * FROM fanpages ORDER BY fanpage_id ASC;", table="fanpages")
    followed_rows = db.fetch_all(
        "SELECT fanpage_id FROM user_followed_fanpages WHERE user_id = ?;",
        (str(user_id),),
        table="user_followed_fanpages",
    )
    followed_set = {int(r["fanpage_id"]) for r in followed_rows if r.get("fanpage_id") is not None}
    out: List[Dict[str, Any]] = []
    for row in fps:
        fid = int(row["fanpage_id"])
        url = str(row.get("facebook_url") or "").strip()
        name = str(row.get("fanpage_name") or row.get("name") or "").strip()
        slug = _extract_slug_from_fb_url(url) if url else ""
        out.append(
            {
                "fanpage_id": fid,
                "name": name or slug or f"Fanpage #{fid}",
                "slug": slug,
                "url": url,
                "is_followed": fid in followed_set,
                "ongoing_event_count": 0,
            }
        )
    out.sort(key=lambda fp: (0 if fp["is_followed"] else 1, fp["name"].lower()))
    return out


def _match_event_fanpage_ids(ev_row: Dict[str, Any], fanpages_list: List[Dict[str, Any]]) -> List[int]:
    """Match an event row against tracked fanpages using `sources` and `post_url`."""
    src_low = str(ev_row.get("sources") or "").lower()
    purl_low = str(ev_row.get("post_url") or "").lower()
    if not src_low and not purl_low:
        return []
    matched: List[int] = []
    for fp in fanpages_list:
        slug = str(fp.get("slug") or "").lower()
        name = str(fp.get("name") or "").lower()
        if (slug and (slug in src_low or slug in purl_low)) or (name and len(name) >= 3 and name in src_low):
            matched.append(int(fp["fanpage_id"]))
    return matched


@router.get("/api/client/fanpages")
async def api_client_list_fanpages(user: User = Depends(require_current_user)):
    """List all tracked fanpages with the current student's follow state."""
    def _load() -> Dict[str, Any]:
        db = get_drl_db()
        fps = _list_fanpages_with_follow_state(db, user.user_id)
        return {
            "fanpages": fps,
            "followed_ids": [fp["fanpage_id"] for fp in fps if fp["is_followed"]],
        }
    return await asyncio.to_thread(_load)


@router.post("/api/client/fanpages/{fanpage_id}/follow")
async def api_client_follow_fanpage(fanpage_id: int, user: User = Depends(require_current_user)):
    """Follow a specific fanpage for feed filtering."""
    def _follow() -> Dict[str, Any]:
        db = get_drl_db()
        fp = db.fetch_one("SELECT fanpage_id FROM fanpages WHERE fanpage_id = ?;", (int(fanpage_id),), table="fanpages")
        if not fp:
            raise HTTPException(status_code=404, detail="Fanpage not found.")
        db.insert_record(
            "user_followed_fanpages",
            {"user_id": str(user.user_id), "fanpage_id": int(fanpage_id), "created_at": now_iso_utc7()},
            or_replace=True,
            raise_on_error=True,
        )
        fps = _list_fanpages_with_follow_state(db, user.user_id)
        return {
            "ok": True,
            "fanpage_id": int(fanpage_id),
            "is_followed": True,
            "followed_ids": [f["fanpage_id"] for f in fps if f["is_followed"]],
        }
    return await asyncio.to_thread(_follow)


@router.delete("/api/client/fanpages/{fanpage_id}/follow")
async def api_client_unfollow_fanpage(fanpage_id: int, user: User = Depends(require_current_user)):
    """Unfollow a specific fanpage."""
    def _unfollow() -> Dict[str, Any]:
        db = get_drl_db()
        db.execute_write(
            "DELETE FROM user_followed_fanpages WHERE user_id = ? AND fanpage_id = ?;",
            (str(user.user_id), int(fanpage_id)),
        )
        fps = _list_fanpages_with_follow_state(db, user.user_id)
        return {
            "ok": True,
            "fanpage_id": int(fanpage_id),
            "is_followed": False,
            "followed_ids": [f["fanpage_id"] for f in fps if f["is_followed"]],
        }
    return await asyncio.to_thread(_unfollow)


@router.post("/api/client/tour/complete")
async def api_client_complete_tour(user: User = Depends(require_current_user)):
    """Mark the first-time user onboarding tour as completed for the current student."""
    def _mark() -> Dict[str, Any]:
        db = get_drl_db()
        db.update_records("users", {"has_completed_tour": True}, {"user_id": str(user.user_id)})
        return {"ok": True, "has_completed_tour": True}
    return await asyncio.to_thread(_mark)


# ============================================================================
# Semester Summary (`Tổng kết học kỳ`) — HCMUS 1028/QĐ-KHTN-CTSV
# ============================================================================

_SUMMARY_RANK_BANDS: Tuple[Tuple[str, str, int], ...] = (
    ("XUAT_SAC", "Xuất sắc", 90),
    ("TOT", "Tốt", 80),
    ("KHA", "Khá", 65),
    ("TRUNG_BINH", "Trung bình", 50),
    ("YEU", "Yếu", 35),
    ("KEM", "Kém", 0),
)


def _default_semester_summary_form() -> Dict[str, Any]:
    """Smart positive defaults aligned with HCMUS 1028/QĐ-KHTN-CTSV."""
    return {
        "gpa_scale": "10",
        "gpa": None,
        "prev_gpa": None,
        "maintained_excellent": False,
        "no_academic_violation": True,
        "no_university_rule_violation": True,
        "completed_course_evaluation": True,
        "no_law_violation": True,
        "class_exec_completed": False,
        "union_party_excellent": False,
        "policy_hardship_scholarship": False,
        "policy_orphan_both": False,
        "policy_disabled": False,
        "policy_poor_household": False,
        "policy_tuition_exemption": False,
        "residence_declared": True,
        "civic_week_status": "completed",  # completed | failed_reflection | missed
        "discipline_level": "none",  # none | reprimand | warning
        "missed_surveys_count": 0,
        "failed_official_duty_count": 0,
        "violation_notes": "",
        "external_activities": [],
    }


def _parse_optional_gpa(raw: Any, scale: str) -> Optional[float]:
    if raw is None or raw == "":
        return None
    try:
        val = float(str(raw).strip().replace(",", "."))
    except (TypeError, ValueError):
        return None
    if val != val:  # NaN
        return None
    max_val = 4.0 if scale == "4" else 10.0
    return round(max(0.0, min(max_val, val)), 2)


def _clamp_nonneg_int(raw: Any, max_val: int = 10) -> int:
    try:
        return max(0, min(max_val, int(raw or 0)))
    except (TypeError, ValueError):
        return 0


def _sanitize_semester_summary_form(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    base = _default_semester_summary_form()
    if not isinstance(raw, dict):
        return base

    scale = "4" if str(raw.get("gpa_scale") or "10").strip() == "4" else "10"
    civic = str(raw.get("civic_week_status") or "completed").strip().lower()
    if civic not in ("completed", "failed_reflection", "missed"):
        civic = "completed"

    disc = str(raw.get("discipline_level") or "none").strip().lower()
    if disc not in ("none", "reprimand", "warning"):
        disc = "none"

    ext_clean: List[Dict[str, Any]] = []
    raw_ext = raw.get("external_activities")
    if isinstance(raw_ext, list):
        for idx, item in enumerate(raw_ext[:20]):
            if not isinstance(item, dict):
                continue
            title = str(item.get("title") or "").strip()[:160]
            if not title:
                continue
            try:
                cat = int(item.get("category") or 3)
            except (TypeError, ValueError):
                cat = 3
            cat = max(1, min(5, cat))
            try:
                pts = int(item.get("points") or 0)
            except (TypeError, ValueError):
                pts = 0
            pts = max(1, min(30, pts))
            ext_clean.append(
                {
                    "id": str(item.get("id") or f"ext_{idx + 1}")[:48],
                    "title": title,
                    "category": cat,
                    "points": pts,
                    "evidence_note": str(item.get("evidence_note") or "").strip()[:300],
                }
            )

    def _b(key: str, default: bool) -> bool:
        return bool(raw[key]) if key in raw else default

    return {
        "gpa_scale": scale,
        "gpa": _parse_optional_gpa(raw.get("gpa"), scale),
        "prev_gpa": _parse_optional_gpa(raw.get("prev_gpa"), scale),
        "maintained_excellent": _b("maintained_excellent", False),
        "no_academic_violation": _b("no_academic_violation", True),
        "no_university_rule_violation": _b("no_university_rule_violation", True),
        "completed_course_evaluation": _b("completed_course_evaluation", True),
        "no_law_violation": _b("no_law_violation", True),
        "class_exec_completed": _b("class_exec_completed", False),
        "union_party_excellent": _b("union_party_excellent", False),
        "policy_hardship_scholarship": _b("policy_hardship_scholarship", False),
        "policy_orphan_both": _b("policy_orphan_both", False),
        "policy_disabled": _b("policy_disabled", False),
        "policy_poor_household": _b("policy_poor_household", False),
        "policy_tuition_exemption": _b("policy_tuition_exemption", False),
        "residence_declared": _b("residence_declared", True),
        "civic_week_status": civic,
        "discipline_level": disc,
        "missed_surveys_count": _clamp_nonneg_int(raw.get("missed_surveys_count"), 10),
        "failed_official_duty_count": _clamp_nonneg_int(raw.get("failed_official_duty_count"), 10),
        "violation_notes": str(raw.get("violation_notes") or "").strip()[:2000],
        "external_activities": ext_clean,
    }


def _gpa_to_10_scale(gpa: Optional[float], scale: str) -> Optional[float]:
    if gpa is None:
        return None
    if scale == "4":
        return round(min(10.0, max(0.0, gpa * 2.5)), 2)
    return round(min(10.0, max(0.0, gpa)), 2)


def _score_gpa_1_2(gpa_10: Optional[float]) -> int:
    if gpa_10 is None or gpa_10 < 5.0:
        return 0
    if gpa_10 < 6.5:
        return 5
    if gpa_10 < 8.0:
        return 7
    if gpa_10 < 9.0:
        return 10
    return 15


def _score_gpa_delta_1_4(delta_10: Optional[float]) -> int:
    if delta_10 is None or delta_10 < 0.1:
        return 0
    if delta_10 < 0.2:
        return 2
    if delta_10 < 0.4:
        return 4
    if delta_10 < 0.6:
        return 6
    if delta_10 < 0.8:
        return 8
    return 10


def _classify_summary_rank(score: int) -> Tuple[str, str]:
    for code, label, min_s in _SUMMARY_RANK_BANDS:
        if score >= min_s:
            return code, label
    return "KEM", "Kém"


def compute_semester_summary(
    form_raw: Optional[Dict[str, Any]],
    auto_credits_by_cat: List[int],
    max_caps: Optional[List[int]] = None,
) -> Dict[str, Any]:
    """Deterministic semester DRL summary calculation per HCMUS 1028/QĐ-KHTN-CTSV."""
    form = _sanitize_semester_summary_form(form_raw)
    caps = [int(max_caps[i]) if (max_caps and i < len(max_caps)) else DEFAULT_MAX_CREDIT[i] for i in range(5)]
    auto_credits = [max(0, int(auto_credits_by_cat[i])) if i < len(auto_credits_by_cat) else 0 for i in range(5)]
    self_credits = [0, 0, 0, 0, 0]
    ext_credits = [0, 0, 0, 0, 0]
    breakdown_items: List[Dict[str, Any]] = []
    warnings: List[Dict[str, Any]] = []

    # --- Mục 1: Ý thức học tập ---
    gpa_10 = _gpa_to_10_scale(form["gpa"], form["gpa_scale"])
    prev_gpa_10 = _gpa_to_10_scale(form["prev_gpa"], form["gpa_scale"])
    gpa_delta_10 = round(gpa_10 - prev_gpa_10, 2) if (gpa_10 is not None and prev_gpa_10 is not None) else None

    if form["no_academic_violation"]:
        self_credits[0] += 15
        breakdown_items.append({"code": "1.1", "category": 1, "label": "Không vi phạm quy chế đào tạo & thi cử", "points": 15})
    else:
        warnings.append(
            {
                "severity": "warning",
                "code": "1.1_VIOLATION",
                "message": "Vi phạm quy chế đào tạo/thi cử: không được cộng +15 điểm Mục 1.1.",
            }
        )

    gpa_pts = _score_gpa_1_2(gpa_10)
    if gpa_pts > 0:
        self_credits[0] += gpa_pts
        breakdown_items.append({"code": "1.2", "category": 1, "label": f"Điểm trung bình học kỳ ({gpa_10:.2f}/10)", "points": gpa_pts})

    if form["maintained_excellent"]:
        self_credits[0] += 5
        breakdown_items.append({"code": "1.3", "category": 1, "label": "Giữ vững xếp loại Xuất sắc so với HK trước", "points": 5})

    gpa_delta_pts = _score_gpa_delta_1_4(gpa_delta_10)
    if gpa_delta_pts > 0 and gpa_delta_10 is not None:
        self_credits[0] += gpa_delta_pts
        breakdown_items.append({"code": "1.4", "category": 1, "label": f"Tăng ĐTB học kỳ (+{gpa_delta_10:.2f} điểm)", "points": gpa_delta_pts})

    # --- Mục 2: Chấp hành nội quy, quy chế ---
    if form["no_university_rule_violation"]:
        self_credits[1] += 15
        breakdown_items.append({"code": "2.1", "category": 2, "label": "Không vi phạm nội quy, quy chế nhà trường", "points": 15})
    else:
        warnings.append(
            {
                "severity": "warning",
                "code": "2.1_VIOLATION",
                "message": "Vi phạm nội quy, quy chế nhà trường: không được cộng +15 điểm Mục 2.1.",
            }
        )

    if form["completed_course_evaluation"]:
        self_credits[1] += 5
        breakdown_items.append({"code": "2.2", "category": 2, "label": "Đánh giá môn học (> 50% số môn)", "points": 5})
    else:
        warnings.append(
            {
                "severity": "info",
                "code": "2.2_INCOMPLETE",
                "message": "Chưa hoàn thành đánh giá trên 50% số môn học (-5 điểm cơ hội Mục 2.2).",
            }
        )

    # --- Mục 4: Ý thức công dân & cộng đồng ---
    if form["no_law_violation"]:
        self_credits[3] += 10
        breakdown_items.append({"code": "4.1", "category": 4, "label": "Không vi phạm pháp luật", "points": 10})
    else:
        warnings.append(
            {
                "severity": "danger",
                "code": "4.1_LAW_VIOLATION",
                "message": "Có vi phạm pháp luật: không được cộng +10 điểm Mục 4.1. Vui lòng ghi rõ giải trình.",
            }
        )

    if form["class_exec_completed"]:
        self_credits[3] += 10
        breakdown_items.append({"code": "4.7", "category": 4, "label": "Ban cán sự lớp hoàn thành nhiệm vụ", "points": 10})

    if form["union_party_excellent"]:
        self_credits[3] += 10
        breakdown_items.append({"code": "4.8", "category": 4, "label": "Đoàn viên xuất sắc / Đảng viên hoàn thành tốt", "points": 10})

    # --- Mục 5: Điểm khuyến khích / chính sách ---
    if form["policy_hardship_scholarship"]:
        self_credits[4] += 10
        breakdown_items.append({"code": "5.7", "category": 5, "label": "Học bổng vượt khó / đề xuất Hội đồng Khoa", "points": 10})
    if form["policy_orphan_both"]:
        self_credits[4] += 20
        breakdown_items.append({"code": "5.8", "category": 5, "label": "Sinh viên mồ côi cả cha lẫn mẹ", "points": 20})
    if form["policy_disabled"]:
        self_credits[4] += 10
        breakdown_items.append({"code": "5.9", "category": 5, "label": "Sinh viên khuyết tật khó khăn đi lại/sinh hoạt", "points": 10})
    if form["policy_poor_household"]:
        self_credits[4] += 10
        breakdown_items.append({"code": "5.10", "category": 5, "label": "Hộ nghèo / cận nghèo theo quy định Bộ GD&ĐT", "points": 10})

    has_5_8_to_10 = form["policy_orphan_both"] or form["policy_disabled"] or form["policy_poor_household"]
    if form["policy_tuition_exemption"] and not has_5_8_to_10:
        self_credits[4] += 10
        breakdown_items.append({"code": "5.11", "category": 5, "label": "Diện miễn giảm học phí (ngoài Mục 5.8–5.10)", "points": 10})
    elif form["policy_tuition_exemption"] and has_5_8_to_10:
        warnings.append(
            {
                "severity": "info",
                "code": "5.11_EXCLUDED",
                "message": "Mục 5.11 (Miễn giảm học phí) không cộng dồn khi đã chọn Mục 5.8, 5.9 hoặc 5.10.",
            }
        )

    # --- External activities ---
    for item in form["external_activities"]:
        c_idx = int(item["category"]) - 1
        pts = int(item["points"])
        ext_credits[c_idx] += pts
        breakdown_items.append(
            {
                "code": f"EXT-{item['category']}",
                "category": item["category"],
                "label": f"Hoạt động ngoài hệ thống: {item['title']}",
                "points": pts,
            }
        )

    # --- Mục 6: Điểm trừ không giới hạn ---
    deduction_points = 0
    if form["missed_surveys_count"] > 0:
        d = -5 * form["missed_surveys_count"]
        deduction_points += d
        breakdown_items.append(
            {
                "code": "6.1",
                "category": 6,
                "label": f"Không khai báo/khảo sát bắt buộc ({form['missed_surveys_count']} lần)",
                "points": d,
            }
        )

    if not form["residence_declared"]:
        deduction_points -= 15
        breakdown_items.append({"code": "6.2", "category": 6, "label": "Không khai báo tạm trú / ngoại trú", "points": -15})
        warnings.append(
            {
                "severity": "danger",
                "code": "6.2_RESIDENCE",
                "message": "Chưa khai báo ngoại trú/tạm trú bị trừ 15 điểm (Mục 6.2).",
            }
        )

    if form["failed_official_duty_count"] > 0:
        d = -5 * form["failed_official_duty_count"]
        deduction_points += d
        breakdown_items.append(
            {
                "code": "6.3",
                "category": 6,
                "label": f"Không hoàn thành nhiệm vụ BCS/Đoàn-Hội ({form['failed_official_duty_count']} lần)",
                "points": d,
            }
        )

    if form["civic_week_status"] == "failed_reflection":
        deduction_points -= 10
        breakdown_items.append({"code": "6.4", "category": 6, "label": "Tuần SHCD: không đạt / thiếu bài thu hoạch", "points": -10})
        warnings.append(
            {
                "severity": "warning",
                "code": "6.4_CIVIC_REFLECTION",
                "message": "Chưa đạt/thiếu bài thu hoạch Tuần SHCD bị trừ 10 điểm (Mục 6.4).",
            }
        )
    elif form["civic_week_status"] == "missed":
        deduction_points -= 20
        breakdown_items.append({"code": "6.4", "category": 6, "label": "Tuần SHCD: vắng buổi bắt buộc", "points": -20})
        warnings.append(
            {
                "severity": "danger",
                "code": "6.4_CIVIC_MISSED",
                "message": "Vắng buổi bắt buộc Tuần SHCD bị trừ 20 điểm (Mục 6.4).",
            }
        )

    article8_cap_score: Optional[int] = None
    article8_cap_reason: Optional[str] = None
    if form["discipline_level"] == "reprimand":
        deduction_points -= 10
        article8_cap_score = 79
        article8_cap_reason = "Theo Điều 8 Quy chế 1028, sinh viên bị kỷ luật mức Khiển trách có kết quả rèn luyện không vượt quá loại Khá (tối đa 79 điểm)."
        breakdown_items.append({"code": "6.5", "category": 6, "label": "Kỷ luật mức Khiển trách", "points": -10})
        warnings.append({"severity": "danger", "code": "6.5_REPRIMAND", "message": article8_cap_reason})
    elif form["discipline_level"] == "warning":
        deduction_points -= 20
        article8_cap_score = 64
        article8_cap_reason = "Theo Điều 8 Quy chế 1028, sinh viên bị kỷ luật mức Cảnh cáo có kết quả rèn luyện không vượt quá loại Trung bình (tối đa 64 điểm)."
        breakdown_items.append({"code": "6.6", "category": 6, "label": "Kỷ luật mức Cảnh cáo", "points": -20})
        warnings.append({"severity": "danger", "code": "6.6_WARNING", "message": article8_cap_reason})

    # --- Layer 1 (Group Caps) & Layer 2 (Total Cap + Article 8) ---
    raw_credits = [auto_credits[i] + self_credits[i] + ext_credits[i] for i in range(5)]
    capped_credits = [min(caps[i], max(0, raw_credits[i])) for i in range(5)]
    positive_subtotal = sum(capped_credits)
    raw_total = max(0, min(100, positive_subtotal + deduction_points))

    article8_cap_applied = False
    total_score = raw_total
    if article8_cap_score is not None and total_score > article8_cap_score:
        total_score = article8_cap_score
        article8_cap_applied = True

    rank_code, rank_label = _classify_summary_rank(total_score)

    # Next achievable rank tier (respecting Article 8 cap)
    effective_ceiling = article8_cap_score if article8_cap_score is not None else 100
    next_rank: Optional[Dict[str, Any]] = None
    for code, label, min_s in reversed(_SUMMARY_RANK_BANDS):
        if min_s > total_score and min_s <= effective_ceiling:
            next_rank = {
                "rank_code": code,
                "rank_label": label,
                "min_score": min_s,
                "points_needed": min_s - total_score,
            }
            break

    categories = [
        {
            **meta,
            "auto_points": auto_credits[idx],
            "self_points": self_credits[idx],
            "external_points": ext_credits[idx],
            "raw_points": raw_credits[idx],
            "achieved": capped_credits[idx],
            "max_credit": caps[idx],
            "is_capped": raw_credits[idx] > caps[idx],
        }
        for idx, meta in enumerate(RUBRIC_CATEGORY_META)
    ]

    return {
        "form": form,
        "gpa_10": gpa_10,
        "prev_gpa_10": prev_gpa_10,
        "gpa_delta_10": gpa_delta_10,
        "gpa_points": gpa_pts,
        "gpa_delta_points": gpa_delta_pts,
        "auto_credits": auto_credits,
        "self_credits": self_credits,
        "external_credits": ext_credits,
        "raw_credits": raw_credits,
        "capped_credits": capped_credits,
        "max_caps": caps,
        "positive_subtotal": positive_subtotal,
        "deduction_points": deduction_points,
        "raw_total": raw_total,
        "total_score": total_score,
        "article8_cap_applied": article8_cap_applied,
        "article8_cap_score": article8_cap_score,
        "article8_cap_reason": article8_cap_reason,
        "rank_code": rank_code,
        "rank_label": rank_label,
        "next_rank": next_rank,
        "warnings": warnings,
        "breakdown_items": breakdown_items,
        "categories": categories,
    }


def _ensure_semester_summaries_table(db: DRLDatabaseManager) -> None:
    """Ensure `semester_summaries` exists even on an already-initialized SQLite database."""
    try:
        with db.transaction() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS semester_summaries (
                    user_id TEXT NOT NULL,
                    semester TEXT NOT NULL,
                    form_json TEXT NOT NULL DEFAULT '{}',
                    auto_credits_json TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
                    final_credits_json TEXT NOT NULL DEFAULT '[0, 0, 0, 0, 0]',
                    deduction_points INTEGER NOT NULL DEFAULT 0,
                    total_score INTEGER NOT NULL DEFAULT 0,
                    rank_code TEXT NOT NULL DEFAULT 'KEM',
                    rank_label TEXT NOT NULL DEFAULT 'Chưa xếp loại',
                    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN ('draft', 'submitted')),
                    submitted_at TEXT,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (user_id, semester)
                );
                """
            )
    except Exception:
        pass


def _load_user_auto_semester_events(
    db: DRLDatabaseManager,
    user_id: str,
    semester: str,
) -> Tuple[List[int], List[Dict[str, Any]], List[int]]:
    """Return `(auto_credits_by_cat, completed_events_list, max_caps)` for a given semester."""
    u_row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (user_id,), table="users")
    max_caps = list(DEFAULT_MAX_CREDIT)
    if u_row and u_row.get("school_id") is not None:
        r_row = db.fetch_one("SELECT max_credit FROM rubric WHERE school_id = ?;", (int(u_row["school_id"]),), table="rubric")
        if r_row and r_row.get("max_credit"):
            decoded_mc = decode_json_list(r_row["max_credit"], list(DEFAULT_MAX_CREDIT))
            max_caps = [int(decoded_mc[i]) if i < len(decoded_mc) else DEFAULT_MAX_CREDIT[i] for i in range(5)]

    subs, _ = _query_subscriptions_with_events(db, user_id, semester=semester)
    auto_credits = [0, 0, 0, 0, 0]
    completed_events: List[Dict[str, Any]] = []
    for s in subs:
        if str(s.get("status") or "").strip().lower() != "done":
            continue
        ev = s.get("event") or {}
        c_int = int(ev.get("category") or 1)
        pts = max(0, int(s.get("display_points") or 0))
        if 1 <= c_int <= 5:
            auto_credits[c_int - 1] += pts
        completed_events.append(
            {
                "event_id": s["event_id"],
                "title": ev.get("title") or "Hoạt động",
                "category": c_int,
                "rubric_item": ev.get("rubric_item") or f"{c_int}",
                "role": s.get("role") or "participant",
                "points": pts,
                "evidence_count": int(s.get("evidence_count") or 0),
                "event_start_datetime": ev.get("event_start_datetime"),
                "organizer": ev.get("organizer"),
            }
        )
    return auto_credits, completed_events, max_caps


@router.get("/api/client/semester-summaries")
async def api_list_semester_summaries(
    user: User = Depends(require_current_user),
):
    """List all saved semester summary records for the logged-in student."""
    def _list() -> Dict[str, Any]:
        db = get_drl_db()
        _ensure_semester_summaries_table(db)
        rows = db.fetch_all(
            """
            SELECT semester, total_score, deduction_points, rank_code, rank_label, status, submitted_at, updated_at
            FROM semester_summaries
            WHERE user_id = ?
            ORDER BY updated_at DESC;
            """,
            (user.user_id,),
            table="semester_summaries",
            fallback=[],
        )
        return {
            "ok": True,
            "semesters": _list_available_semesters(db, user_id=user.user_id),
            "items": rows,
        }

    return await asyncio.to_thread(_list)


@router.get("/api/client/semester-summary")
async def api_get_semester_summary(
    semester: Optional[str] = Query(None, description="Target semester (e.g. 'HK1, 26-27')"),
    user: User = Depends(require_current_user),
):
    """Load saved draft/submission + live auto-synced event points for a semester."""
    def _get() -> Dict[str, Any]:
        db = get_drl_db()
        _ensure_semester_summaries_table(db)
        semesters = _list_available_semesters(db, user_id=user.user_id)
        target_sem = (semester or "").strip()
        if not target_sem or target_sem.lower() == "all":
            target_sem = semesters[0] if semesters else _DEFAULT_SEMESTERS[0]

        auto_credits, completed_events, max_caps = _load_user_auto_semester_events(db, user.user_id, target_sem)
        saved_row = db.fetch_one(
            "SELECT * FROM semester_summaries WHERE user_id = ? AND semester = ?;",
            (user.user_id, target_sem),
            table="semester_summaries",
        )
        saved_form: Optional[Dict[str, Any]] = None
        record_status = "unsaved"
        submitted_at: Optional[str] = None
        updated_at: Optional[str] = None
        if saved_row:
            record_status = str(saved_row.get("status") or "draft")
            submitted_at = saved_row.get("submitted_at")
            updated_at = saved_row.get("updated_at")
            try:
                parsed = json.loads(saved_row.get("form_json") or "{}")
                if isinstance(parsed, dict):
                    saved_form = parsed
            except Exception:
                saved_form = None

        computed = compute_semester_summary(saved_form, auto_credits, max_caps)
        return {
            "ok": True,
            "semester": target_sem,
            "semesters": semesters,
            "status": record_status,
            "submitted_at": submitted_at,
            "updated_at": updated_at,
            "completed_events": completed_events,
            "computed": computed,
        }

    return await asyncio.to_thread(_get)


@router.put("/api/client/semester-summary")
async def api_save_semester_summary(
    body: Dict[str, Any] = Body(default_factory=dict),
    user: User = Depends(require_current_user),
):
    """Save draft or submit official semester summary for the logged-in student."""
    def _save() -> Dict[str, Any]:
        db = get_drl_db()
        _ensure_semester_summaries_table(db)
        semesters = _list_available_semesters(db, user_id=user.user_id)
        target_sem = str(body.get("semester") or "").strip()
        if not target_sem or target_sem.lower() == "all":
            target_sem = semesters[0] if semesters else _DEFAULT_SEMESTERS[0]

        req_status = str(body.get("status") or "draft").strip().lower()
        if req_status not in ("draft", "submitted"):
            raise HTTPException(status_code=400, detail="Trạng thái phải là 'draft' hoặc 'submitted'.")

        form_payload = body.get("form") if isinstance(body.get("form"), dict) else body
        auto_credits, completed_events, max_caps = _load_user_auto_semester_events(db, user.user_id, target_sem)
        computed = compute_semester_summary(form_payload, auto_credits, max_caps)

        if req_status == "submitted" and computed["form"]["gpa"] is None:
            raise HTTPException(
                status_code=400,
                detail="Vui lòng nhập Điểm trung bình học kỳ (GPA) trước khi gửi tổng kết chính thức.",
            )

        now_str = now_iso_utc7()
        existing = db.fetch_one(
            "SELECT submitted_at FROM semester_summaries WHERE user_id = ? AND semester = ?;",
            (user.user_id, target_sem),
            table="semester_summaries",
        )
        submitted_at = now_str if req_status == "submitted" else (existing.get("submitted_at") if existing else None)

        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO semester_summaries (
                    user_id, semester, form_json, auto_credits_json, final_credits_json,
                    deduction_points, total_score, rank_code, rank_label, status, submitted_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (user_id, semester) DO UPDATE SET
                    form_json = excluded.form_json,
                    auto_credits_json = excluded.auto_credits_json,
                    final_credits_json = excluded.final_credits_json,
                    deduction_points = excluded.deduction_points,
                    total_score = excluded.total_score,
                    rank_code = excluded.rank_code,
                    rank_label = excluded.rank_label,
                    status = excluded.status,
                    submitted_at = excluded.submitted_at,
                    updated_at = excluded.updated_at;
                """,
                (
                    user.user_id,
                    target_sem,
                    json.dumps(computed["form"], ensure_ascii=False),
                    json.dumps(computed["auto_credits"]),
                    json.dumps(computed["capped_credits"]),
                    int(computed["deduction_points"]),
                    int(computed["total_score"]),
                    str(computed["rank_code"]),
                    str(computed["rank_label"]),
                    req_status,
                    submitted_at,
                    now_str,
                ),
            )

        return {
            "ok": True,
            "semester": target_sem,
            "semesters": semesters,
            "status": req_status,
            "submitted_at": submitted_at,
            "updated_at": now_str,
            "completed_events": completed_events,
            "computed": computed,
            "message": (
                f"Đã gửi tổng kết học kỳ {target_sem} thành công ({computed['total_score']}/100 · {computed['rank_label']})!"
                if req_status == "submitted"
                else f"Đã lưu bản nháp tổng kết học kỳ {target_sem}."
            ),
        }

    return await asyncio.to_thread(_save)


