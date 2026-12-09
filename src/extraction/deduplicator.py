"""Stage-4 `drl_database.db` deduplication, updates & soft-cancellation (`src/extraction/deduplicator.py`).

Implements the exact `EXT` database contract from `SYSTEM_ARCHITECTURE.md`:
- `created`: Inserts into `events` with `category = NULL` and `min_credit = NULL`; updates `fanpages.number_of_events`.
- `updated`: Non-destructively merges updated fields into `events` and notifies subscribed users in `notifications`.
- `cancelled`: Soft-cancels (`is_cancelled = 1`—never deletes `event_id`) and notifies subscribed users in `notifications`.
- `duplicate`: Appends cross-channel provenance to `sources` without touching `category` or `min_credit`.
"""

from __future__ import annotations

from datetime import date
import difflib
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from database import DRLDatabaseManager, now_iso_utc7
from database.drl_db_manager import infer_semester_label

from .contracts import ExtractedEventDraft, PersistenceAction, RawIngestionItem
from .prefilter import normalize_vi_ascii

TITLE_TAG_STRIP_RE = re.compile(
    r"\b(?:thong\s*bao|cap\s*nhat|update|nhac\s*nho|reminder|tam\s*hoan|huy\s*to\s*chuc|huy\s*su\s*kien|huy\s*chuong\s*trinh|gia\s*han|doi\s*lich|doi\s*dia\s*diem|doi\s*thoi\s*gian)\b",
    re.IGNORECASE,
)
CAMPUS_NUMBER_RE = re.compile(r"\bco\s+so\s+0?\d+\b", re.IGNORECASE)
_ROMAN_TO_INT: Dict[str, int] = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}
SERIES_EPISODE_RE = re.compile(
    r"\b(so|tap|phan|ky|chang|tuan|ngay|buoi|dot|episode|ep|part|round|vong|stage|phase|day|week)\s*[\[\(#]?\s*(\d+|i{1,3}|iv|v)\s*[\]\)]?\b",
    re.IGNORECASE,
)
SUBEVENT_NUMBERED_RE = re.compile(
    r"\b(vong|round|chang|stage|phase|tuan|week|ngay|day|buoi|dot)\s*[\[\(#]?\s*(\d+|i{1,3}|iv|v)\s*[\]\)]?\b",
    re.IGNORECASE,
)
SUBEVENT_NAMED_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("stage:so_loai", re.compile(r"\b(?:vong\s+so\s+loai|so\s+loai|so\s+khao)\b", re.I)),
    ("stage:vong_loai", re.compile(r"\bvong\s+loai\b", re.I)),
    ("stage:vong_bang", re.compile(r"\bvong\s+bang\b", re.I)),
    ("stage:tu_ket", re.compile(r"\b(?:vong\s+tu\s+ket|tu\s+ket|quarter\s*final)\b", re.I)),
    ("stage:ban_ket", re.compile(r"\b(?:vong\s+ban\s+ket|ban\s+ket|semi\s*final)\b", re.I)),
    ("stage:chung_ket", re.compile(r"\b(?:vong\s+chung\s+ket|chung\s+ket|chung\s+khao|grand\s+final|final\s+round)\b", re.I)),
    ("sub:minigame", re.compile(r"\bmini\s*[- ]?\s*game\b", re.I)),
    ("sub:side_event", re.compile(r"\b(?:side\s*event|sub\s*event|su\s+kien\s+dong\s+hanh|hoat\s+dong\s+dong\s+hanh)\b", re.I)),
    ("sub:kickoff", re.compile(r"\b(?:tien\s+su\s+kien|pre\s*[- ]?event|kick\s*[- ]?off|le\s+phat\s+dong|le\s+khai\s+mac)\b", re.I)),
    ("sub:closing", re.compile(r"\b(?:le\s+be\s+mac|le\s+trao\s+giai|le\s+tong\s+ket)\b", re.I)),
    ("sub:training", re.compile(r"\b(?:info\s*session|buoi\s+gioi\s+thieu|huong\s+dan\s+du\s+thi|training|tap\s+huan)\b", re.I)),
)
SUBEVENT_STRIP_RE = re.compile(
    r"\b(?:"
    r"(?:vong|round|chang|stage|phase|tuan|week|ngay|day|buoi|dot)\s*[\[\(#]?\s*(?:\d+|i{1,3}|iv|v)\s*[\]\)]?"
    r"|vong\s+so\s+loai|so\s+loai|so\s+khao|vong\s+loai|vong\s+bang|vong\s+tu\s+ket|tu\s+ket|quarter\s*final"
    r"|vong\s+ban\s+ket|ban\s+ket|semi\s*final|vong\s+chung\s+ket|chung\s+ket|chung\s+khao|grand\s+final|final\s+round"
    r"|mini\s*[- ]?\s*game|side\s*event|sub\s*event|su\s+kien\s+dong\s+hanh|hoat\s+dong\s+dong\s+hanh"
    r"|tien\s+su\s+kien|pre\s*[- ]?event|kick\s*[- ]?off|le\s+phat\s+dong|le\s+khai\s+mac|le\s+be\s+mac|le\s+trao\s+giai|le\s+tong\s+ket"
    r"|info\s*session|buoi\s+gioi\s+thieu|huong\s+dan\s+du\s+thi|training|tap\s+huan"
    r")\b",
    re.IGNORECASE,
)
CONTAINER_EVENT_RE = re.compile(
    r"\b(?:cuoc\s+thi|contest|competition|hackathon|game\s*jam|giai\s+dau|hoi\s+thao|chien\s+dich|ngay\s+hoi|tuan\s+le|chuoi)\b",
    re.IGNORECASE,
)
SUB_ACTIVITY_RE = re.compile(
    r"\b(?:workshop|talkshow|toa\s+dam|seminar|giao\s+luu|chuyen\s+de|trai\s+nghiem|mini\s*[- ]?\s*game)\b",
    re.IGNORECASE,
)
_NUMBERED_KIND_ALIASES: Dict[str, str] = {
    "round": "vong",
    "stage": "chang",
    "phase": "chang",
    "week": "tuan",
    "day": "ngay",
}
_GENERIC_TITLE_STOPWORDS: frozenset[str] = frozenset(
    {
        "cuoc", "thi", "hoi", "thao", "ngay", "workshop", "talkshow", "seminar",
        "toa", "dam", "chuong", "trinh", "su", "kien", "sinh", "vien", "nam",
        "clb", "doan", "khoa", "truong", "dai", "hoc", "hcmus",
    }
)


def _parse_episode_int(raw: str) -> Optional[int]:
    low = (raw or "").strip().lower()
    if low.isdigit():
        return int(low)
    return _ROMAN_TO_INT.get(low)


def _extract_series_episodes(title: str) -> Dict[str, set[int]]:
    ascii_t = normalize_vi_ascii(title or "")
    cleaned = CAMPUS_NUMBER_RE.sub(" ", ascii_t)
    episodes: Dict[str, set[int]] = {}
    for m in SERIES_EPISODE_RE.finditer(cleaned):
        num = _parse_episode_int(m.group(2))
        if num is None:
            continue
        raw_kind = m.group(1).lower()
        kind = _NUMBERED_KIND_ALIASES.get(raw_kind, raw_kind)
        episodes.setdefault(kind, set()).add(num)
    return episodes


def _extract_subevent_markers(title: str) -> Set[str]:
    """Extract canonical sub-event / stage / round markers from a title."""
    ascii_t = CAMPUS_NUMBER_RE.sub(" ", normalize_vi_ascii(title or ""))
    markers: Set[str] = set()
    for m in SUBEVENT_NUMBERED_RE.finditer(ascii_t):
        num = _parse_episode_int(m.group(2))
        if num is None:
            continue
        raw_kind = m.group(1).lower()
        kind = _NUMBERED_KIND_ALIASES.get(raw_kind, raw_kind)
        markers.add(f"{kind}:{num}")
    for tag, pat in SUBEVENT_NAMED_PATTERNS:
        if pat.search(ascii_t):
            markers.add(tag)
    return markers


def _canonical_title_for_match(title: str) -> str:
    ascii_t = normalize_vi_ascii(title or "")
    stripped = TITLE_TAG_STRIP_RE.sub(" ", ascii_t)
    cleaned = re.sub(r"[^a-z0-9\s]", " ", stripped)
    return re.sub(r"\s+", " ", cleaned).strip()


def _canonical_base_title_for_series(title: str) -> str:
    ascii_t = CAMPUS_NUMBER_RE.sub(" ", normalize_vi_ascii(title or ""))
    stripped = TITLE_TAG_STRIP_RE.sub(" ", ascii_t)
    stripped = SUBEVENT_STRIP_RE.sub(" ", stripped)
    cleaned = re.sub(r"[^a-z0-9\s]", " ", stripped)
    return re.sub(r"\s+", " ", cleaned).strip()


def compute_title_similarity(title_a: str, title_b: str) -> float:
    """Combine SequenceMatcher ratio and token containment for resilient Vietnamese title matching."""
    sub_a = _extract_subevent_markers(title_a)
    sub_b = _extract_subevent_markers(title_b)
    if sub_a != sub_b:
        return 0.0

    ep_a = _extract_series_episodes(title_a)
    ep_b = _extract_series_episodes(title_b)
    if bool(ep_a) != bool(ep_b):
        return 0.0
    shared_kinds = set(ep_a) & set(ep_b)
    if shared_kinds and any(ep_a[k] != ep_b[k] for k in shared_kinds):
        return 0.0

    ca = _canonical_title_for_match(title_a)
    cb = _canonical_title_for_match(title_b)
    if not ca or not cb:
        return 0.0
    if ca == cb:
        return 1.0

    seq_ratio = 0.5 * (
        difflib.SequenceMatcher(None, ca, cb).ratio()
        + difflib.SequenceMatcher(None, cb, ca).ratio()
    )
    tokens_a = {t for t in ca.split() if len(t) > 1}
    tokens_b = {t for t in cb.split() if len(t) > 1}
    if not tokens_a or not tokens_b:
        return seq_ratio

    union_sz = len(tokens_a | tokens_b)
    inter_sz = len(tokens_a & tokens_b)
    jaccard = inter_sz / union_sz if union_sz else 0.0

    # Also handle cases where a short cancellation notice embeds the full event title or vice versa
    min_sz = min(len(tokens_a), len(tokens_b))
    containment = (inter_sz / min_sz) if min_sz >= 3 else 0.0
    return max(seq_ratio, jaccard, containment * 0.92)


def format_provenance_source(item: RawIngestionItem, organizer: str = "") -> str:
    """Format `events.sources` consistently (compatible with `CRD` level inference)."""
    parts: List[str] = []
    channel_label = f"{item.source_type} ({item.source_name})" if item.source_name else item.source_type
    parts.append(channel_label)
    org = (organizer or "").strip()
    if org and org.lower() not in channel_label.lower():
        parts.append(f"organizer: {org}")
    return " | ".join(parts)


def merge_sources_strings(existing: str, incoming: str) -> str:
    tokens: List[str] = []
    seen_low: set[str] = set()
    for chunk in [existing, incoming]:
        for part in (chunk or "").split("|"):
            p = part.strip()
            if p and p.lower() not in seen_low:
                seen_low.add(p.lower())
                tokens.append(p)
    return " | ".join(tokens)


def _merge_unique_lists(existing: Sequence[str], incoming: Sequence[str]) -> List[str]:
    out: List[str] = []
    seen: set[str] = set()
    for item in list(existing or []) + list(incoming or []):
        s = str(item or "").strip()
        if s and s.lower() not in seen:
            seen.add(s.lower())
            out.append(s)
    return out


def _event_date_prefix(iso_str: Optional[str]) -> Optional[str]:
    if iso_str and len(iso_str) >= 10:
        return iso_str[:10]
    return None


def _parse_iso_date(iso_str: Optional[str]) -> Optional[date]:
    prefix = _event_date_prefix(iso_str)
    if not prefix:
        return None
    try:
        return date.fromisoformat(prefix)
    except ValueError:
        return None


def _date_span_days(start_iso: Optional[str], end_iso: Optional[str]) -> int:
    d_start = _parse_iso_date(start_iso)
    d_end = _parse_iso_date(end_iso)
    if d_start and d_end and d_end >= d_start:
        return (d_end - d_start).days
    return 0


def _compute_base_series_similarity(title_a: str, title_b: str) -> Tuple[float, int]:
    """Compute `(similarity_or_containment, distinctive_shared_tokens)` after stripping sub-event markers."""
    ba = _canonical_base_title_for_series(title_a)
    bb = _canonical_base_title_for_series(title_b)
    if not ba or not bb:
        return 0.0, 0
    tokens_a = {t for t in ba.split() if len(t) > 1}
    tokens_b = {t for t in bb.split() if len(t) > 1}
    if not tokens_a or not tokens_b:
        return 0.0, 0
    distinct_shared = {t for t in (tokens_a & tokens_b) if t not in _GENERIC_TITLE_STOPWORDS}
    if ba == bb:
        return 1.0, len(distinct_shared)
    seq_ratio = 0.5 * (
        difflib.SequenceMatcher(None, ba, bb).ratio()
        + difflib.SequenceMatcher(None, bb, ba).ratio()
    )
    inter_sz = len(tokens_a & tokens_b)
    union_sz = len(tokens_a | tokens_b)
    jaccard = inter_sz / union_sz if union_sz else 0.0
    min_sz = min(len(tokens_a), len(tokens_b))
    containment = (inter_sz / min_sz) if min_sz >= 2 else 0.0
    return max(seq_ratio, jaccard, containment * 0.95), len(distinct_shared)


def _is_container_parent_vs_subevent(parent_row: Mapping[str, Any], draft: ExtractedEventDraft) -> bool:
    """Return True when `parent_row` is a multi-day/container event and `draft` is a distinct sub-activity."""
    if draft.classification != "new_or_active_event":
        return False
    parent_title = str(parent_row.get("title") or "")
    parent_ascii = normalize_vi_ascii(parent_title)
    draft_ascii = normalize_vi_ascii(draft.title or "")

    parent_span = _date_span_days(parent_row.get("event_start_datetime"), parent_row.get("event_end_datetime"))
    draft_span = _date_span_days(draft.event_start_datetime, draft.event_end_datetime)

    is_parent_container = parent_span >= 2 or bool(CONTAINER_EVENT_RE.search(parent_ascii))
    if not is_parent_container:
        return False

    # Sub-event should be shorter than a multi-day parent or explicitly name a sub-activity (workshop/talkshow/etc.)
    has_extra_sub_activity = bool(SUB_ACTIVITY_RE.search(draft_ascii)) and not bool(SUB_ACTIVITY_RE.search(parent_ascii))
    if parent_span >= 2 and draft_span >= parent_span and not has_extra_sub_activity:
        return False

    p_tokens = {t for t in _canonical_title_for_match(parent_title).split() if len(t) > 1}
    d_tokens = {t for t in _canonical_title_for_match(draft.title).split() if len(t) > 1}
    extra_draft_tokens = d_tokens - p_tokens
    if not extra_draft_tokens:
        return False

    # Require either an explicit sub-activity keyword or >=2 extra tokens on a shorter sub-event within a multi-day span
    if has_extra_sub_activity or (parent_span >= 2 and draft_span < parent_span and len(extra_draft_tokens) >= 2):
        base_sim, distinct_shared = _compute_base_series_similarity(parent_title, draft.title)
        return base_sim >= 0.65 and distinct_shared >= 1
    return False


def _is_distinct_subevent(candidate_row: Mapping[str, Any], draft: ExtractedEventDraft) -> bool:
    """Return True when `candidate_row` and `draft` represent different sub-events or a parent vs sub-event."""
    row_title = str(candidate_row.get("title") or "")
    sub_row = _extract_subevent_markers(row_title)
    sub_draft = _extract_subevent_markers(draft.title)
    if sub_row != sub_draft:
        return True

    ep_row = _extract_series_episodes(row_title)
    ep_draft = _extract_series_episodes(draft.title)
    if bool(ep_row) != bool(ep_draft):
        return True
    shared_kinds = set(ep_row) & set(ep_draft)
    if shared_kinds and any(ep_row[k] != ep_draft[k] for k in shared_kinds):
        return True

    if _is_container_parent_vs_subevent(candidate_row, draft):
        return True
    return False


def _dates_compatible_for_series(parent_row: Mapping[str, Any], draft_start_iso: Optional[str], draft_sem: Optional[str]) -> bool:
    d_draft = _parse_iso_date(draft_start_iso)
    d_p_start = _parse_iso_date(parent_row.get("event_start_datetime"))
    d_p_end = _parse_iso_date(parent_row.get("event_end_datetime"))
    if d_draft and d_p_start:
        window_end = d_p_end if (d_p_end and d_p_end >= d_p_start) else d_p_start
        if (d_p_start.toordinal() - 7) <= d_draft.toordinal() <= (window_end.toordinal() + 7):
            return True
        return abs((d_draft - d_p_start).days) <= 45
    row_sem = str(parent_row.get("semester") or "").strip()
    if draft_sem and row_sem and draft_sem != row_sem:
        return False
    return True


def find_parent_event(
    db: DRLDatabaseManager,
    draft: ExtractedEventDraft,
    candidate_limit: int = 200,
) -> Optional[int]:
    """Find an overarching `parent_event_id` (root event) when `draft` is a sub-event/round of an ongoing event."""
    candidates = db.fetch_all(
        "SELECT * FROM events WHERE parent_event_id IS NULL AND COALESCE(is_cancelled, FALSE) = FALSE ORDER BY event_id DESC LIMIT ?;",
        (candidate_limit,),
        table="events",
    )
    if not candidates:
        return None

    draft_sub_markers = _extract_subevent_markers(draft.title)
    best_true_parent_id: Optional[int] = None
    best_true_score = 0.0
    best_sibling_root_id: Optional[int] = None
    best_sibling_score = 0.0

    for row in candidates:
        if not _dates_compatible_for_series(row, draft.event_start_datetime, draft.semester):
            continue
        row_title = str(row.get("title") or "")
        row_sub_markers = _extract_subevent_markers(row_title)
        base_sim, distinct_shared = _compute_base_series_similarity(row_title, draft.title)
        shared_reg_url = bool(
            draft.registration_url
            and row.get("registration_url")
            and draft.registration_url == row.get("registration_url")
        )

        # Priority 1: Candidate is an overarching parent without sub-event markers
        if not row_sub_markers:
            is_sub_of_row = (
                (bool(draft_sub_markers) and ((base_sim >= 0.68 and distinct_shared >= 1) or (shared_reg_url and base_sim >= 0.45)))
                or _is_container_parent_vs_subevent(row, draft)
            )
            if is_sub_of_row and base_sim > best_true_score:
                best_true_score = base_sim
                best_true_parent_id = int(row["event_id"])

        # Priority 2: Sibling sub-event arrived before the overarching parent post -> group under the earliest/root sibling
        elif draft_sub_markers and draft_sub_markers != row_sub_markers:
            if (base_sim >= 0.80 and distinct_shared >= 1) or (shared_reg_url and base_sim >= 0.55):
                if base_sim > best_sibling_score:
                    best_sibling_score = base_sim
                    best_sibling_root_id = int(row["event_id"])

    return best_true_parent_id if best_true_parent_id is not None else best_sibling_root_id


def _relink_orphan_subevents_to_parent(
    db: DRLDatabaseManager,
    new_parent_id: int,
    parent_draft: ExtractedEventDraft,
    candidate_limit: int = 200,
) -> None:
    """If sub-events arrived before their overarching parent, attach them to `new_parent_id`."""
    if _extract_subevent_markers(parent_draft.title):
        return
    parent_span = _date_span_days(parent_draft.event_start_datetime, parent_draft.event_end_datetime)
    is_container = parent_span >= 2 or bool(CONTAINER_EVENT_RE.search(normalize_vi_ascii(parent_draft.title or "")))
    if not is_container:
        return

    candidates = db.fetch_all(
        "SELECT * FROM events WHERE event_id != ? AND parent_event_id IS NULL ORDER BY event_id DESC LIMIT ?;",
        (new_parent_id, candidate_limit),
        table="events",
    )
    pseudo_parent_row: Dict[str, Any] = {
        "event_id": new_parent_id,
        "title": parent_draft.title,
        "event_start_datetime": parent_draft.event_start_datetime,
        "event_end_datetime": parent_draft.event_end_datetime,
        "registration_url": parent_draft.registration_url,
        "semester": parent_draft.semester,
    }
    for row in candidates:
        rid = int(row["event_id"])
        row_title = str(row.get("title") or "")
        row_sub = _extract_subevent_markers(row_title)
        row_as_draft = ExtractedEventDraft(
            source_id=str(rid),
            classification="new_or_active_event",
            title=row_title,
            event_start_datetime=row.get("event_start_datetime"),
            event_end_datetime=row.get("event_end_datetime"),
            registration_url=row.get("registration_url"),
            semester=row.get("semester"),
        )
        is_companion_sub = _is_container_parent_vs_subevent(pseudo_parent_row, row_as_draft)
        if not row_sub and not is_companion_sub:
            continue
        if not _dates_compatible_for_series(pseudo_parent_row, row.get("event_start_datetime"), row.get("semester")):
            continue
        base_sim, distinct_shared = _compute_base_series_similarity(parent_draft.title, row_title)
        if (base_sim >= 0.68 and distinct_shared >= 1) or is_companion_sub:
            db.update_records("events", {"parent_event_id": new_parent_id}, {"event_id": rid})
            db.update_records("events", {"parent_event_id": new_parent_id}, {"parent_event_id": rid})


def find_matching_event(
    db: DRLDatabaseManager,
    draft: ExtractedEventDraft,
    candidate_limit: int = 200,
) -> Optional[Dict[str, Any]]:
    """Find an existing row in `events` matching `draft` via URL or title+date anchors."""
    # 1. Exact post_url match
    if draft.post_url:
        exact_post = db.fetch_one(
            "SELECT * FROM events WHERE post_url = ? ORDER BY event_id DESC LIMIT 1;",
            (draft.post_url,),
            table="events",
        )
        if exact_post:
            return exact_post

    candidates = db.fetch_all(
        "SELECT * FROM events ORDER BY event_id DESC LIMIT ?;",
        (candidate_limit,),
        table="events",
    )
    if not candidates:
        return None

    # 2. Exact registration_url match (when title shows reasonable overlap or update/cancel, excluding distinct sub-events)
    if draft.registration_url:
        for row in candidates:
            if row.get("registration_url") and row["registration_url"] == draft.registration_url:
                if _is_distinct_subevent(row, draft):
                    continue
                sim = compute_title_similarity(draft.title, str(row.get("title") or ""))
                if sim >= 0.55 or draft.classification in ("event_update", "event_cancellation"):
                    return row

    # 3. Anchor similarity match (Title + Date/Lifecycle)
    draft_date = _event_date_prefix(draft.event_start_datetime)
    best_row: Optional[Dict[str, Any]] = None
    best_score = 0.0

    for row in candidates:
        if _is_distinct_subevent(row, draft):
            continue
        sim = compute_title_similarity(draft.title, str(row.get("title") or ""))
        row_date = _event_date_prefix(row.get("event_start_datetime"))

        if draft.classification in ("event_update", "event_cancellation"):
            # Rescheduled or cancelled events may announce a new date or omit the date
            if sim >= 0.72 and sim > best_score:
                best_score = sim
                best_row = row
        else:
            same_date = bool(draft_date and row_date and draft_date == row_date)
            missing_one_date = draft_date is None or row_date is None
            same_loc = bool(
                draft.location
                and row.get("location")
                and normalize_vi_ascii(draft.location) == normalize_vi_ascii(str(row.get("location")))
            )
            if sim >= 0.78 and (same_date or (missing_one_date and (same_loc or sim >= 0.88))):
                if sim > best_score:
                    best_score = sim
                    best_row = row

    return best_row


def _refresh_fanpage_event_count(db: DRLDatabaseManager, fanpage_id: Optional[int], delta: int) -> None:
    if fanpage_id is None or delta == 0:
        return
    fp = db.fetch_one(
        "SELECT fanpage_id, number_of_events FROM fanpages WHERE fanpage_id = ?;",
        (fanpage_id,),
        table="fanpages",
    )
    if fp is None:
        return
    new_count = max(0, int(fp.get("number_of_events") or 0) + delta)
    db.update_records("fanpages", {"number_of_events": new_count}, {"fanpage_id": fanpage_id})


def persist_extracted_draft(
    db: DRLDatabaseManager,
    draft: ExtractedEventDraft,
    item: RawIngestionItem,
) -> Tuple[PersistenceAction, Optional[int], List[str], int]:
    """Upsert or soft-cancel `draft` in `drl_database.db`.

    Returns `(action, event_id, changed_fields, notifications_created)`.
    """
    if not draft.is_actionable_event:
        return "ignored", None, [], 0

    draft.sources = format_provenance_source(item, draft.organizer)
    existing = find_matching_event(db, draft)

    # Case A: Cancellation without a previously tracked event -> ignore cleanly (do not create dead rows)
    if existing is None and draft.classification == "event_cancellation":
        return "ignored", None, [], 0

    # Case B: Brand-new event (or standalone update whose original post wasn't captured yet)
    if existing is None:
        if draft.parent_event_id is None:
            draft.parent_event_id = find_parent_event(db, draft)
        payload = draft.to_event_db_payload(is_cancelled=False)
        new_id = int(db.insert_record("events", payload, raise_on_error=True))
        if draft.parent_event_id is None:
            _relink_orphan_subevents_to_parent(db, new_id, draft)
        _refresh_fanpage_event_count(db, item.fanpage_id, delta=1)
        return "created", new_id, ["*"], 0

    event_id = int(existing["event_id"])
    merged_sources = merge_sources_strings(str(existing.get("sources") or ""), draft.sources)

    # Case C: Soft-cancellation of an existing event (`is_cancelled = 1`)
    if draft.classification == "event_cancellation":
        if bool(existing.get("is_cancelled", False)):
            if merged_sources != existing.get("sources"):
                db.update_records("events", {"sources": merged_sources}, {"event_id": event_id})
            return "duplicate", event_id, [], 0

        db.update_records(
            "events",
            {
                "is_cancelled": True,
                "sources": merged_sources,
                "updated_at": now_iso_utc7(),
            },
            {"event_id": event_id},
        )
        _refresh_fanpage_event_count(db, item.fanpage_id, delta=-1)
        return "cancelled", event_id, ["is_cancelled"], 0

    # Case D: Existing event -> check whether meaningful fields changed (`updated` vs `duplicate`)
    updates: Dict[str, Any] = {}
    changed_fields: List[str] = []

    scalar_candidates: Tuple[Tuple[str, Any], ...] = (
        ("reg_start_datetime", draft.reg_start_datetime),
        ("reg_end_datetime", draft.reg_end_datetime),
        ("event_start_datetime", draft.event_start_datetime),
        ("event_end_datetime", draft.event_end_datetime),
        ("location", draft.location),
        ("coordinate", draft.coordinate),
        ("fee", draft.fee),
        ("award", draft.award),
        ("registration_url", draft.registration_url),
    )

    is_explicit_update = draft.classification == "event_update"
    incoming_is_reminder = bool(
        re.search(
            r"\b(nhac\s+hen|nhac\s+lich|chi\s+con\s+\d+|24\s*gio\s*cuoi)\b",
            normalize_vi_ascii(draft.title or ""),
        )
    )
    # If an earlier teaser/venue-intro had no registration_url and this incoming post brings a real registration_url,
    # promote its canonical title & description so teaser wording never sticks on the record!
    is_primary_launch_upgrade = (
        not existing.get("registration_url")
        and bool(draft.registration_url)
        and not incoming_is_reminder
    )
    if is_primary_launch_upgrade:
        if draft.title and draft.title != existing.get("title"):
            updates["title"] = draft.title
            updates["category"] = None
        if draft.description and draft.description != existing.get("description"):
            updates["description"] = draft.description
            updates["category"] = None

    for col, new_val in scalar_candidates:
        if new_val in (None, ""):
            continue
        old_val = existing.get(col)
        # Fill missing fields on duplicates, or overwrite changed schedule/venue on explicit updates
        if old_val in (None, "") or (is_explicit_update and str(new_val) != str(old_val)):
            if str(new_val) != str(old_val):
                updates[col] = new_val
                changed_fields.append(col)

    # Clear stale event_end_datetime if event_start_datetime moved past the previous end time
    eff_es = updates.get("event_start_datetime", existing.get("event_start_datetime"))
    eff_ee = updates.get("event_end_datetime", existing.get("event_end_datetime"))
    eff_rs = updates.get("reg_start_datetime", existing.get("reg_start_datetime"))
    eff_re = updates.get("reg_end_datetime", existing.get("reg_end_datetime"))

    if eff_es and eff_ee and str(eff_ee) < str(eff_es):
        updates["event_end_datetime"] = None
        eff_ee = None
        if "event_end_datetime" not in changed_fields:
            changed_fields.append("event_end_datetime")

    if eff_re and eff_es and str(eff_re) > str(eff_es):
        if not (eff_ee and str(eff_re) <= str(eff_ee)):
            updates["reg_end_datetime"] = eff_es
            eff_re = eff_es
            if "reg_end_datetime" not in changed_fields:
                changed_fields.append("reg_end_datetime")

    if eff_rs and eff_re and str(eff_re) < str(eff_rs):
        updates["reg_start_datetime"] = None
        if "reg_start_datetime" not in changed_fields:
            changed_fields.append("reg_start_datetime")

    # Keep `semester` synchronized whenever schedule dates change or `semester` was missing
    effective_anchor_dt = (
        updates.get("event_start_datetime")
        or existing.get("event_start_datetime")
        or updates.get("reg_end_datetime")
        or existing.get("reg_end_datetime")
        or updates.get("reg_start_datetime")
        or existing.get("reg_start_datetime")
    )
    if effective_anchor_dt:
        inferred_sem = infer_semester_label(str(effective_anchor_dt))
        if inferred_sem and inferred_sem != (existing.get("semester") or ""):
            updates["semester"] = inferred_sem
            if any(k in updates for k in ("event_start_datetime", "reg_end_datetime", "reg_start_datetime")):
                if "semester" not in changed_fields:
                    changed_fields.append("semester")

    # Reactivate if a previously soft-cancelled event announces a rescheduled date!
    if is_explicit_update and bool(existing.get("is_cancelled", False)) and draft.event_start_datetime:
        updates["is_cancelled"] = False
        changed_fields.append("is_cancelled")
        _refresh_fanpage_event_count(db, item.fanpage_id, delta=1)

    for list_col, incoming_list in (
        ("keywords", draft.keywords),
        ("target_audience", draft.target_audience),
        ("eligible_schools", draft.eligible_schools),
        ("eligible_faculties", draft.eligible_faculties),
        ("topic", draft.topic),
        ("format", draft.format),
        ("images_url", draft.images_url),
    ):
        old_list = existing.get(list_col) or []
        merged_list = _merge_unique_lists(old_list, incoming_list)
        if merged_list != old_list and list_col in ("images_url", "topic", "format", "eligible_schools", "eligible_faculties"):
            updates[list_col] = merged_list
        elif not old_list and merged_list:
            updates[list_col] = merged_list

    if not existing.get("post_url") and draft.post_url:
        updates["post_url"] = draft.post_url

    if draft.is_mandatory and not bool(existing.get("is_mandatory", False)):
        updates["is_mandatory"] = True
        if "is_mandatory" not in changed_fields:
            changed_fields.append("is_mandatory")

    incoming_pen = min(0, int(draft.penalty_credit or 0))
    existing_pen = min(0, int(existing.get("penalty_credit") or 0))
    if incoming_pen < 0 and (existing_pen == 0 or (is_explicit_update and incoming_pen != existing_pen)):
        updates["penalty_credit"] = incoming_pen
        if "penalty_credit" not in changed_fields:
            changed_fields.append("penalty_credit")

    if merged_sources != (existing.get("sources") or ""):
        updates["sources"] = merged_sources

    if not changed_fields:
        # Pure cross-post duplicate (only provenance/images/tags enriched, no schedule/venue change)
        if updates:
            db.update_records("events", updates, {"event_id": event_id})
        return "duplicate", event_id, [], 0

    updates["updated_at"] = now_iso_utc7()
    db.update_records("events", updates, {"event_id": event_id})
    return "updated", event_id, changed_fields, 0
