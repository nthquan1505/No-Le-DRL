"""Unified repository helpers backed strictly by `drl_database.db` (`DRLDatabaseManager`).

All `webapp.db` and `rss_bot.db` connections have been retired in favor of the single
6-table `drl_database.db` / PostgreSQL backend defined in `SYSTEM_ARCHITECTURE.md`.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import re
import threading
from typing import Any, Dict, Iterator, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse
import uuid

from config import FEEDS_DIR, LOCAL_TIMEZONE
from .drl_db_manager import (
    DRLDatabaseManager,
    decode_json_list,
    get_drl_db,
    infer_event_semester,
    normalize_program,
)
from .models import (
    EmailMessage,
    EventRecord,
    EventSubscription,
    Fanpage,
    Post,
    PostAnalysis,
    User,
    UserSubscription,
    ensure_local_tz,
    local_now_iso,
)

_POST_CACHE_LOCK = threading.RLock()
_INBOX_LOG_LOCK = threading.RLock()
_POST_CACHE_PATH: Path = FEEDS_DIR / "_scraped_posts_cache.json"
_INBOX_LOG_PATH: Path = FEEDS_DIR / "inbox" / "messages.json"
_FANPAGE_SUBS_PATH: Path = FEEDS_DIR / "_fanpage_subscriptions.json"

_INVALID_FANPAGE_EXACT_NAMES = {
    "facebook",
    "log in",
    "login",
    "log into facebook",
    "log in to facebook",
    "log in or sign up",
    "sign up",
    "sign up for facebook",
    "đăng nhập",
    "đăng nhập facebook",
    "đăng nhập hoặc đăng ký",
    "đăng ký",
    "create new account",
    "watch",
    "notifications",
    "home",
    "unknown",
    "error",
    "page not found",
    "content not found",
    "security check",
    "security check required",
    "checkpoint",
    "just a moment",
    "just a moment...",
    "something went wrong",
    "you're temporarily blocked",
    "bạn tạm thời bị chặn",
    "this content isn't available right now",
    "confirm your identity",
    "meta",
}

_INVALID_FANPAGE_NAME_PATTERNS = re.compile(
    r"(?:"
    r"^log\s*in(?:to)?(?:\s+to)?\s+facebook\b"
    r"|^facebook\s*[-–|]"
    r"|^đăng\s*nhập\b"
    r"|tạm thời bị chặn"
    r"|temporarily blocked"
    r"|security check"
    r"|confirm your identity"
    r"|this content isn't available"
    r"|page isn't available"
    r")",
    re.IGNORECASE,
)


def clean_fanpage_name(raw_name: Optional[str]) -> Optional[str]:
    """Normalize a scraped fanpage title and reject generic Facebook/login/error placeholders."""
    if not raw_name or not isinstance(raw_name, str):
        return None
    text = re.sub(r"\s+", " ", raw_name).strip()
    text = re.sub(r"^\(\d+\)\s*", "", text).strip()
    text = re.sub(r"\s*[\|\-–]\s*Facebook.*$", "", text, flags=re.IGNORECASE).strip()
    if not text or not re.search(r"\w", text, flags=re.UNICODE):
        return None
    lowered = text.lower()
    if lowered in _INVALID_FANPAGE_EXACT_NAMES or _INVALID_FANPAGE_NAME_PATTERNS.search(text):
        return None
    return text


def is_valid_fanpage_name(name: Optional[str]) -> bool:
    """Return True if `name` is a genuine fanpage title rather than a Facebook placeholder."""
    return clean_fanpage_name(name) is not None


def init_db() -> DRLDatabaseManager:
    """Initialize and return the singleton `DRLDatabaseManager` (`drl_database.db`)."""
    return get_drl_db()


@contextmanager
def get_session() -> Iterator[DRLDatabaseManager]:
    yield get_drl_db()


@contextmanager
def get_webapp_session() -> Iterator[DRLDatabaseManager]:
    yield get_drl_db()


def normalize_fb_url(raw_url: str) -> Tuple[str, str]:
    """Normalize a Facebook fanpage URL or username into a canonical URL and file-safe slug."""
    raw_url = raw_url.strip()
    if not raw_url.startswith(("http://", "https://")):
        if "facebook.com" in raw_url or "fb.com" in raw_url:
            raw_url = "https://" + raw_url
        else:
            slug = re.sub(r"[^a-zA-Z0-9._-]", "", raw_url.strip("/"))
            if not slug:
                raise ValueError(f"Invalid Facebook Fanpage identifier: {raw_url}")
            return f"https://www.facebook.com/{slug}", slug

    parsed = urlparse(raw_url)
    path = parsed.path.strip("/")

    if path == "profile.php":
        qs = parse_qs(parsed.query)
        page_id = qs.get("id", ["unknown"])[0]
        canonical = f"https://www.facebook.com/profile.php?id={page_id}"
        slug = f"profile_{page_id}"
        return canonical, slug

    parts = [p for p in path.split("/") if p]
    if not parts:
        raise ValueError(f"Invalid Facebook Fanpage URL: {raw_url}")

    if parts[0] == "pages" and len(parts) >= 3:
        slug = f"{parts[1]}_{parts[2]}"
        canonical = f"https://www.facebook.com/pages/{parts[1]}/{parts[2]}"
    elif parts[0] == "people" and len(parts) >= 3:
        slug = f"{parts[1]}_{parts[2]}"
        canonical = f"https://www.facebook.com/people/{parts[1]}/{parts[2]}"
    else:
        slug = parts[0]
        canonical = f"https://www.facebook.com/{slug}"

    safe_slug = re.sub(r"[^a-zA-Z0-9._-]", "_", slug)
    return canonical, safe_slug


def _find_fanpage_row(db: DRLDatabaseManager, identifier: str) -> Optional[Dict[str, Any]]:
    ident = (identifier or "").strip()
    if not ident:
        return None
    if ident.isdigit():
        row = db.fetch_one(
            "SELECT * FROM fanpages WHERE fanpage_id = ?;",
            (int(ident),),
            table="fanpages",
        )
        if row:
            return row

    try:
        canonical_url, target_slug = normalize_fb_url(ident)
        row = db.fetch_one(
            "SELECT * FROM fanpages WHERE facebook_url = ?;",
            (canonical_url,),
            table="fanpages",
        )
        if row:
            return row
    except ValueError:
        target_slug = ident

    ident_low = ident.lower()
    slug_low = target_slug.lower()
    for row in db.fetch_all("SELECT * FROM fanpages ORDER BY fanpage_id ASC;", table="fanpages"):
        fp = Fanpage.from_db_row(row)
        if fp.slug.lower() in (ident_low, slug_low):
            return row
    return None


def add_fanpage(raw_url: str, name: Optional[str] = None) -> Tuple[Fanpage, bool]:
    """Add or resolve a fanpage in `drl_database.db` (`fanpages` table)."""
    db = init_db()
    canonical_url, slug = normalize_fb_url(raw_url)
    cleaned_name = clean_fanpage_name(name)

    existing = db.fetch_one(
        "SELECT * FROM fanpages WHERE facebook_url = ?;",
        (canonical_url,),
        table="fanpages",
    )
    if existing:
        fp = Fanpage.from_db_row(existing)
        new_name: Optional[str] = None
        if cleaned_name and (not is_valid_fanpage_name(fp.fanpage_name) or fp.fanpage_name == fp.slug):
            new_name = cleaned_name
        elif not is_valid_fanpage_name(fp.fanpage_name):
            new_name = fp.slug
        if new_name and new_name != fp.fanpage_name:
            db.update_records("fanpages", {"fanpage_name": new_name}, {"fanpage_id": fp.fanpage_id})
            fp.fanpage_name = new_name
        return fp, False

    display_name = cleaned_name or slug
    new_id = db.insert_record(
        "fanpages",
        {
            "fanpage_name": display_name,
            "facebook_url": canonical_url,
            "number_of_events": 0,
        },
        raise_on_error=True,
    )
    return (
        Fanpage(
            fanpage_id=int(new_id or 0),
            fanpage_name=display_name,
            facebook_url=canonical_url,
            number_of_events=0,
        ),
        True,
    )


def _load_post_cache() -> List[Dict[str, Any]]:
    with _POST_CACHE_LOCK:
        if not _POST_CACHE_PATH.is_file():
            return []
        try:
            data = json.loads(_POST_CACHE_PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except Exception:
            return []


def _save_post_cache(items: List[Dict[str, Any]]) -> None:
    with _POST_CACHE_LOCK:
        try:
            _POST_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
            _POST_CACHE_PATH.write_text(
                json.dumps(items[:1000], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass


def list_fanpages(active_only: bool = False) -> List[Tuple[Fanpage, int]]:
    """Return `(Fanpage, post_or_event_count)` from `drl_database.db`."""
    db = init_db()
    rows = db.fetch_all("SELECT * FROM fanpages ORDER BY fanpage_id ASC;", table="fanpages")
    if not rows:
        return []

    cached_posts = _load_post_cache()
    post_counts: Dict[int, int] = {}
    last_checked: Dict[int, Optional[datetime]] = {}
    for p in cached_posts:
        fpid = int(p.get("fanpage_id") or 0)
        if not fpid:
            continue
        post_counts[fpid] = post_counts.get(fpid, 0) + 1
        scr_iso = p.get("scraped_at")
        if scr_iso and fpid not in last_checked:
            last_checked[fpid] = ensure_local_tz(scr_iso)

    result: List[Tuple[Fanpage, int]] = []
    for r in rows:
        fp = Fanpage.from_db_row(r)
        fp.last_checked_at = last_checked.get(fp.fanpage_id)
        cnt = post_counts.get(fp.fanpage_id)
        if cnt is None:
            cnt = fp.number_of_events
        result.append((fp, int(cnt)))
    return result


def remove_fanpage(identifier: str) -> Optional[Fanpage]:
    """Remove a fanpage by ID, slug, or URL from `drl_database.db`."""
    db = init_db()
    row = _find_fanpage_row(db, identifier)
    if not row:
        return None
    fp = Fanpage.from_db_row(row)
    db.delete_records("fanpages", {"fanpage_id": fp.fanpage_id})
    cached = [p for p in _load_post_cache() if int(p.get("fanpage_id") or 0) != fp.fanpage_id]
    _save_post_cache(cached)
    return fp


def update_fanpage_metadata(fanpage_id: int, name: Optional[str] = None) -> Optional[str]:
    """Update `fanpage_name` in `drl_database.db` when valid."""
    db = init_db()
    row = db.fetch_one("SELECT * FROM fanpages WHERE fanpage_id = ?;", (int(fanpage_id),), table="fanpages")
    if not row:
        return None
    fp = Fanpage.from_db_row(row)
    cleaned_name = clean_fanpage_name(name)
    resolved = fp.fanpage_name
    if cleaned_name:
        resolved = cleaned_name
    elif not is_valid_fanpage_name(fp.fanpage_name):
        resolved = fp.slug
    if resolved != fp.fanpage_name:
        db.update_records("fanpages", {"fanpage_name": resolved}, {"fanpage_id": fp.fanpage_id})
    return resolved


def update_fanpage(
    fanpage_id: int,
    *,
    name: Optional[str] = None,
    url: Optional[str] = None,
) -> Optional[Fanpage]:
    """Edit a fanpage's `fanpage_name` and/or `facebook_url` in `drl_database.db`."""
    db = init_db()
    row = db.fetch_one("SELECT * FROM fanpages WHERE fanpage_id = ?;", (int(fanpage_id),), table="fanpages")
    if not row:
        return None
    fp = Fanpage.from_db_row(row)
    updates: Dict[str, Any] = {}

    if url is not None and url.strip():
        canonical_url, _ = normalize_fb_url(url)
        if canonical_url != fp.facebook_url:
            conflict = db.fetch_one(
                "SELECT fanpage_id FROM fanpages WHERE facebook_url = ? AND fanpage_id != ?;",
                (canonical_url, fp.fanpage_id),
                table="fanpages",
            )
            if conflict:
                raise ValueError(f"Another fanpage already uses URL '{canonical_url}'.")
            updates["facebook_url"] = canonical_url
            fp.facebook_url = canonical_url

    if name is not None:
        cleaned = clean_fanpage_name(name)
        new_name = cleaned or name.strip() or fp.slug
        if new_name != fp.fanpage_name:
            updates["fanpage_name"] = new_name
            fp.fanpage_name = new_name

    if updates:
        db.update_records("fanpages", updates, {"fanpage_id": fp.fanpage_id})
    return fp


def _attach_fanpages_to_posts(posts: List[Post]) -> List[Post]:
    if not posts:
        return posts
    db = init_db()
    fp_map = {
        int(r["fanpage_id"]): Fanpage.from_db_row(r)
        for r in db.fetch_all("SELECT * FROM fanpages;", table="fanpages")
    }
    for p in posts:
        p.fanpage = fp_map.get(p.fanpage_id)
    return posts


def save_posts(fanpage_id: int, scraped_items: List[Dict[str, Any]]) -> List[Post]:
    """Deduplicate newly scraped posts in lightweight JSON cache and return new `Post` DTOs."""
    if not scraped_items:
        return []

    cached = _load_post_cache()
    seen_ids = {str(p.get("post_id") or "") for p in cached if p.get("post_id")}
    now_dt = datetime.now(LOCAL_TIMEZONE)
    new_posts: List[Post] = []
    new_entries: List[Dict[str, Any]] = []

    for idx, item in enumerate(scraped_items, start=1):
        post_id = str(item.get("post_id") or "").strip()
        if not post_id or post_id in seen_ids:
            continue
        seen_ids.add(post_id)
        pub_raw = item.get("published_at")
        pub_dt = ensure_local_tz(pub_raw) if pub_raw else now_dt
        if pub_dt is None:
            pub_dt = now_dt
        media_urls = list(item.get("media_urls") or [])
        p_obj = Post(
            id=len(cached) + idx,
            post_id=post_id,
            fanpage_id=int(fanpage_id),
            post_url=str(item.get("post_url") or ""),
            content=str(item.get("content") or "").strip(),
            media_urls_json=json.dumps(media_urls, ensure_ascii=False),
            published_at=pub_dt,
            scraped_at=now_dt,
        )
        new_posts.append(p_obj)
        new_entries.append(
            {
                "id": p_obj.id,
                "post_id": p_obj.post_id,
                "fanpage_id": p_obj.fanpage_id,
                "post_url": p_obj.post_url,
                "content": p_obj.content,
                "media_urls": media_urls,
                "published_at": pub_dt.isoformat(),
                "scraped_at": now_dt.isoformat(),
            }
        )

    if new_entries:
        _save_post_cache(new_entries + cached)
    return _attach_fanpages_to_posts(new_posts)


def _dict_to_post(d: Dict[str, Any]) -> Post:
    pub_dt = ensure_local_tz(d.get("published_at")) or datetime.now(LOCAL_TIMEZONE)
    scr_dt = ensure_local_tz(d.get("scraped_at")) or pub_dt
    return Post(
        id=int(d.get("id") or 0),
        post_id=str(d.get("post_id") or ""),
        fanpage_id=int(d.get("fanpage_id") or 0),
        post_url=str(d.get("post_url") or ""),
        content=str(d.get("content") or ""),
        media_urls_json=json.dumps(list(d.get("media_urls") or []), ensure_ascii=False),
        published_at=pub_dt,
        scraped_at=scr_dt,
    )


def get_posts_for_fanpage(fanpage_id: int, limit: int = 50) -> List[Post]:
    items = [p for p in _load_post_cache() if int(p.get("fanpage_id") or 0) == int(fanpage_id)][:limit]
    return _attach_fanpages_to_posts([_dict_to_post(p) for p in items])


def get_all_recent_posts(limit: int = 100) -> List[Post]:
    items = _load_post_cache()[:limit]
    return _attach_fanpages_to_posts([_dict_to_post(p) for p in items])


# --- User & Subscription Management (`drl_database.db`) ---


def get_or_create_user(client_id: str) -> User:
    db = init_db()
    clean_id = (client_id or "anonymous").strip() or "anonymous"
    row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (clean_id,), table="users")
    if row is None:
        row = db.fetch_one("SELECT * FROM users WHERE username = ?;", (clean_id,), table="users")
    if row is not None:
        return User.from_db_row(row)

    new_uid = uuid.uuid4().hex
    default_school = db.fetch_one("SELECT school_id FROM rubric ORDER BY school_id ASC LIMIT 1;", table="rubric")
    school_id = int(default_school["school_id"]) if default_school else None
    payload = {
        "user_id": new_uid,
        "username": clean_id,
        "password": "",
        "school_id": school_id,
        "start_year": 2025,
        "weights": [0.25, 0.25, 0.25, 0.25],
        "credits": [0, 0, 0, 0, 0],
        "preferred_topics": [],
        "preferred_formats": [],
    }
    db.insert_record("users", payload, raise_on_error=True)
    return User.from_db_row(payload)


def create_user(username: str, hashed_password: str, start_year: int) -> User:
    """Create a registered client user account in `drl_database.db` (`users` table)."""
    db = init_db()
    clean_username = username.strip()
    existing = db.fetch_one("SELECT * FROM users WHERE username = ?;", (clean_username,), table="users")
    if existing is not None:
        if not str(existing.get("password") or ""):
            db.update_records(
                "users",
                {"password": hashed_password, "start_year": int(start_year)},
                {"user_id": existing["user_id"]},
            )
            updated = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (existing["user_id"],), table="users")
            return User.from_db_row(updated or existing)
        raise ValueError(f"Username '{clean_username}' is already taken.")

    default_school = db.fetch_one("SELECT school_id FROM rubric ORDER BY school_id ASC LIMIT 1;", table="rubric")
    school_id = int(default_school["school_id"]) if default_school else None
    new_uid = uuid.uuid4().hex
    payload = {
        "user_id": new_uid,
        "username": clean_username,
        "password": hashed_password,
        "school_id": school_id,
        "start_year": int(start_year),
        "weights": [0.25, 0.25, 0.25, 0.25],
        "credits": [0, 0, 0, 0, 0],
        "preferred_topics": [],
        "preferred_formats": [],
    }
    db.insert_record("users", payload, raise_on_error=True)
    return User.from_db_row(payload)


def get_user_by_username(username: str) -> Optional[User]:
    db = init_db()
    row = db.fetch_one("SELECT * FROM users WHERE username = ?;", (username.strip(),), table="users")
    return User.from_db_row(row) if row else None


def get_user_by_id(user_id: str) -> Optional[User]:
    db = init_db()
    row = db.fetch_one("SELECT * FROM users WHERE user_id = ?;", (user_id.strip(),), table="users")
    return User.from_db_row(row) if row else None


def list_users() -> List[Dict[str, Any]]:
    """Return all users from `drl_database.db` with event subscription counts and total credits."""
    db = init_db()
    users = [User.from_db_row(r) for r in db.fetch_all("SELECT * FROM users ORDER BY username ASC;", table="users")]
    subs = db.fetch_all("SELECT * FROM event_subscription;", table="event_subscription")
    stats: Dict[str, Dict[str, int]] = {}
    for s in subs:
        uid = str(s.get("user_id") or "")
        entry = stats.setdefault(uid, {"event_count": 0, "sub_credit": 0})
        entry["event_count"] += 1
        entry["sub_credit"] += int(s.get("credit") or 0)

    result: List[Dict[str, Any]] = []
    for u in users:
        st = stats.get(u.user_id, {"event_count": 0, "sub_credit": 0})
        ledger_total = sum(int(x) for x in (u.credits or []))
        result.append(
            {
                **u.to_dict(),
                "has_password": bool(u.password),
                "subscribed_events_count": st["event_count"],
                "total_credit": max(ledger_total, st["sub_credit"]),
            }
        )
    return result


def _load_fanpage_subs() -> Dict[str, List[int]]:
    if not _FANPAGE_SUBS_PATH.is_file():
        return {}
    try:
        data = json.loads(_FANPAGE_SUBS_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_fanpage_subs(mapping: Dict[str, List[int]]) -> None:
    try:
        _FANPAGE_SUBS_PATH.parent.mkdir(parents=True, exist_ok=True)
        _FANPAGE_SUBS_PATH.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def subscribe_user_to_fanpages(client_id: str, raw_urls: List[str]) -> Tuple[List[Fanpage], List[Fanpage]]:
    clean_client = client_id.strip()
    get_or_create_user(clean_client)
    subs_map = _load_fanpage_subs()
    cur_ids = list(subs_map.get(clean_client) or [])
    needs_scrape: List[Fanpage] = []
    for raw_url in raw_urls:
        fp, created = add_fanpage(raw_url)
        if created or fp.number_of_events == 0:
            needs_scrape.append(fp)
        if fp.fanpage_id not in cur_ids:
            cur_ids.append(fp.fanpage_id)
    subs_map[clean_client] = cur_ids
    _save_fanpage_subs(subs_map)
    return get_user_subscriptions(clean_client), needs_scrape


def unsubscribe_user_from_fanpage(client_id: str, identifier: str) -> Optional[Fanpage]:
    db = init_db()
    clean_client = client_id.strip()
    row = _find_fanpage_row(db, identifier)
    if not row:
        return None
    fp = Fanpage.from_db_row(row)
    subs_map = _load_fanpage_subs()
    cur_ids = [fid for fid in (subs_map.get(clean_client) or []) if int(fid) != fp.fanpage_id]
    subs_map[clean_client] = cur_ids
    _save_fanpage_subs(subs_map)
    return fp


def get_user_subscriptions(client_id: str) -> List[Fanpage]:
    db = init_db()
    subs_map = _load_fanpage_subs()
    ids = {int(x) for x in (subs_map.get(client_id.strip()) or [])}
    if not ids:
        return []
    return [
        Fanpage.from_db_row(r)
        for r in db.fetch_all("SELECT * FROM fanpages ORDER BY fanpage_id ASC;", table="fanpages")
        if int(r["fanpage_id"]) in ids
    ]


def get_posts_for_user(client_id: str, limit: int = 50) -> List[Post]:
    subs = get_user_subscriptions(client_id)
    fp_ids = {fp.fanpage_id for fp in subs}
    if not fp_ids:
        return []
    items = [p for p in _load_post_cache() if int(p.get("fanpage_id") or 0) in fp_ids][:limit]
    return _attach_fanpages_to_posts([_dict_to_post(p) for p in items])


def get_subscribers_for_fanpage(fanpage_id: int) -> List[str]:
    subs_map = _load_fanpage_subs()
    return [cid for cid, fids in subs_map.items() if int(fanpage_id) in [int(x) for x in fids]]


def append_inbox_message_log(msg: EmailMessage, *, log_path: Optional[Path] = None) -> None:
    """Persist email inbox extraction log to `feeds/inbox/messages.json` (no extra SQLite DB)."""
    target_path = log_path or _INBOX_LOG_PATH
    with _INBOX_LOG_LOCK:
        existing: List[Dict[str, Any]] = []
        if target_path.is_file():
            try:
                doc = json.loads(target_path.read_text(encoding="utf-8"))
                if isinstance(doc, dict) and isinstance(doc.get("messages"), list):
                    existing = doc["messages"]
            except Exception:
                existing = []
        entry = msg.to_dict()
        entry["id"] = len(existing) + 1
        filtered = [m for m in existing if m.get("message_id") != entry.get("message_id")]
        merged = [entry, *filtered][:200]
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(
                json.dumps(
                    {
                        "folder": "inbox",
                        "description": "Client email inbox entries and extraction outcomes",
                        "updated_at": local_now_iso(),
                        "count": len(merged),
                        "messages": merged,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass


def get_inbox_messages(
    client_id: Optional[str] = None,
    limit: int = 50,
    *,
    log_path: Optional[Path] = None,
) -> List[EmailMessage]:
    target_path = log_path or _INBOX_LOG_PATH
    with _INBOX_LOG_LOCK:
        if not target_path.is_file():
            return []
        try:
            doc = json.loads(target_path.read_text(encoding="utf-8"))
            raw_list = doc.get("messages") if isinstance(doc, dict) else []
        except Exception:
            raw_list = []
    out: List[EmailMessage] = []
    for m in raw_list or []:
        if client_id and str(m.get("client_id") or "") != client_id.strip():
            continue
        rec_dt = ensure_local_tz(m.get("received_at")) or datetime.now(LOCAL_TIMEZONE)
        ing_dt = ensure_local_tz(m.get("ingested_at")) or rec_dt
        out.append(
            EmailMessage(
                id=int(m.get("id") or 0),
                message_id=str(m.get("message_id") or ""),
                client_id=str(m.get("client_id") or "anonymous"),
                subject=str(m.get("subject") or ""),
                sender=m.get("sender"),
                content=str(m.get("content") or ""),
                media_urls_json=json.dumps(list(m.get("media_urls") or []), ensure_ascii=False),
                received_at=rec_dt,
                ingested_at=ing_dt,
                status=str(m.get("status") or "processed"),
                is_event=bool(m.get("is_event", False)),
                event_id=int(m["event_id"]) if m.get("event_id") is not None else None,
                changes_json=json.dumps(m.get("changes") or {}, ensure_ascii=False),
                analysis_json=json.dumps(m.get("event") or {}, ensure_ascii=False),
            )
        )
        if len(out) >= limit:
            break
    return out


def get_all_events(
    source_type: Optional[str] = None,
    client_id: Optional[str] = None,
    fanpage_id: Optional[int] = None,
    semester: Optional[str] = None,
    limit: int = 100,
) -> List[EventRecord]:
    """Query active events from `drl_database.db` (`events` table)."""
    db = init_db()
    sem_filter = (semester or "").strip()
    rows = db.fetch_all(
        "SELECT * FROM events WHERE is_cancelled = FALSE ORDER BY event_id DESC;",
        table="events",
    )
    if sem_filter and sem_filter.lower() != "all":
        sem_low = sem_filter.lower()
        rows = [
            r
            for r in rows
            if sem_low in str(infer_event_semester(r) or "").lower()
        ]
    fp_slug: Optional[str] = None
    fp_name: Optional[str] = None
    if fanpage_id is not None:
        fp_row = db.fetch_one("SELECT * FROM fanpages WHERE fanpage_id = ?;", (int(fanpage_id),), table="fanpages")
        if fp_row:
            fp_obj = Fanpage.from_db_row(fp_row)
            fp_slug = fp_obj.slug.lower()
            fp_name = (fp_obj.fanpage_name or "").lower()

    out: List[EventRecord] = []
    for r in rows:
        ev = EventRecord.from_db_row(r)
        src_low = (ev.sources or "").lower()
        if source_type:
            st = source_type.strip().lower()
            if st == "email" and "email" not in src_low:
                continue
            if st == "facebook" and "facebook" not in src_low and "email" in src_low:
                continue
        if client_id and client_id.strip().lower() not in src_low:
            continue
        if fanpage_id is not None:
            purl_low = (ev.post_url or "").lower()
            matched_fp = (
                (fp_slug and (fp_slug in src_low or fp_slug in purl_low))
                or (fp_name and fp_name in src_low)
            )
            if not matched_fp:
                continue
        out.append(ev)
        if len(out) >= limit:
            break
    return out


def get_event_by_id(event_id: int) -> Optional[EventRecord]:
    db = init_db()
    row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
    return EventRecord.from_db_row(row) if row else None


def delete_event_by_id(event_id: int) -> Optional[EventRecord]:
    """Hard-delete an extracted post/event by `event_id` and sync dependent tables/caches."""
    db = init_db()
    eid = int(event_id)
    row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (eid,), table="events")
    if not row:
        return None

    ev = EventRecord.from_db_row(row)
    db.delete_records("event_subscription", {"event_id": eid})
    db.update_records("notifications", {"event_id": None}, {"event_id": eid})
    db.delete_records("events", {"event_id": eid})

    if not ev.is_cancelled:
        src_low = (ev.sources or "").lower()
        purl_low = (ev.post_url or "").lower()
        for fp_row in db.fetch_all("SELECT * FROM fanpages;", table="fanpages"):
            fp_obj = Fanpage.from_db_row(fp_row)
            fp_slug = (fp_obj.slug or "").lower()
            fp_name = (fp_obj.fanpage_name or "").lower()
            matched = (
                (fp_slug and (fp_slug in src_low or fp_slug in purl_low))
                or (fp_name and fp_name in src_low)
            )
            if matched:
                cur_cnt = int(fp_row.get("number_of_events") or 0)
                if cur_cnt > 0:
                    db.update_records(
                        "fanpages",
                        {"number_of_events": max(0, cur_cnt - 1)},
                        {"fanpage_id": fp_obj.fanpage_id},
                    )

    if ev.post_url:
        target_url = ev.post_url.strip().rstrip("/")
        cached = _load_post_cache()
        filtered_cache = [
            p for p in cached if str(p.get("post_url") or "").strip().rstrip("/") != target_url
        ]
        if len(filtered_cache) != len(cached):
            _save_post_cache(filtered_cache)

    return ev


def subscribe_user_to_event(
    user_id: str,
    event_id: int,
    *,
    role: str = "participant",
    status: str = "interested",
    gain: Optional[float] = None,
    fit: Optional[float] = None,
    interested: Optional[float] = None,
    urgency: Optional[float] = None,
    credit: Optional[int] = None,
    other_awards: str = "",
    semester: Optional[str] = None,
) -> EventSubscription:
    db = init_db()
    ev_row = db.fetch_one("SELECT * FROM events WHERE event_id = ?;", (int(event_id),), table="events")
    u_row = db.fetch_one("SELECT program FROM users WHERE user_id = ?;", (str(user_id),), table="users")
    eff_sem = (
        str(semester).strip()
        if semester is not None and str(semester).strip()
        else infer_event_semester(ev_row, program=normalize_program((u_row or {}).get("program")))
    )
    payload = {
        "user_id": str(user_id),
        "event_id": int(event_id),
        "gain": gain,
        "fit": fit,
        "interested": interested,
        "urgency": urgency,
        "role": role,
        "status": status,
        "credit": credit,
        "other_awards": other_awards,
        "semester": eff_sem,
    }
    db.insert_record("event_subscription", payload, or_replace=True, raise_on_error=True)
    ev = EventRecord.from_db_row(ev_row) if ev_row else get_event_by_id(event_id)
    return EventSubscription.from_db_row(payload, event=ev)


def update_event_subscription(user_id: str, event_id: int, **updates: Any) -> Optional[EventSubscription]:
    db = init_db()
    allowed = {"gain", "fit", "interested", "urgency", "role", "status", "credit", "other_awards", "semester"}
    clean_updates = {k: v for k, v in updates.items() if k in allowed}
    if clean_updates:
        db.update_records("event_subscription", clean_updates, {"user_id": str(user_id), "event_id": int(event_id)})
    row = db.fetch_one(
        "SELECT * FROM event_subscription WHERE user_id = ? AND event_id = ?;",
        (str(user_id), int(event_id)),
        table="event_subscription",
    )
    if not row:
        return None
    return EventSubscription.from_db_row(row, event=get_event_by_id(event_id))


def unsubscribe_user_from_event(user_id: str, event_id: int) -> bool:
    db = init_db()
    deleted = db.delete_records("event_subscription", {"user_id": str(user_id), "event_id": int(event_id)})
    return deleted > 0


def get_user_event_subscriptions(user_id: str) -> List[EventSubscription]:
    db = init_db()
    rows = db.fetch_all(
        "SELECT * FROM event_subscription WHERE user_id = ? ORDER BY event_id DESC;",
        (str(user_id),),
        table="event_subscription",
    )
    return [EventSubscription.from_db_row(r, event=get_event_by_id(int(r["event_id"]))) for r in rows]


def list_all_event_subscriptions(limit: int = 200) -> List[Dict[str, Any]]:
    db = init_db()
    rows = db.fetch_all(
        "SELECT * FROM event_subscription ORDER BY event_id DESC LIMIT ?;",
        (int(limit),),
        table="event_subscription",
    )
    events_map = {
        int(e["event_id"]): EventRecord.from_db_row(e)
        for e in db.fetch_all("SELECT * FROM events;", table="events")
    }
    return [
        EventSubscription.from_db_row(r, event=events_map.get(int(r["event_id"]))).to_dict(include_event=True)
        for r in rows
    ]
