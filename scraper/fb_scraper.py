import asyncio
import hashlib
import json
import os
import re
from collections import Counter
from datetime import datetime
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, unquote, urljoin, urlparse

from playwright.async_api import async_playwright, Browser, BrowserContext, Page, Response

from config import (
    LOCAL_TIMEZONE,
    PAGE_TIMEOUT_MS,
    SCRAPE_TIMEZONE,
    SCROLL_COUNT,
    SCROLL_DELAY_MS,
    USER_AGENT,
)
from database import clean_fanpage_name, is_valid_fanpage_name

# Keys in Facebook Relay/GraphQL JSON that represent comments, shares, adjacent media, or unrelated widgets
SKIP_JSON_KEYS = {
    "attached_story",
    "attached_comment",
    "feedback",
    "comments",
    "display_comments",
    "comment_rendering_instance",
    "comment_list_renderer",
    "comet_ufi_summary_and_actions_renderer",
    "related_videos",
    "lasso_blue_feed",
    "tahoe_sidepane_renderer",
    "prevMedia",
    "nextMedia",
    "default_mediaset",
    "suggested_pages",
    "sideFeed",
}


def _extract_page_slug(page_url: str) -> str:
    parsed = urlparse(page_url)
    parts = [p for p in parsed.path.strip("/").split("/") if p]
    if not parts:
        return ""
    if parts[0] == "profile.php":
        qs = parse_qs(parsed.query)
        return qs.get("id", [""])[0].lower()
    return parts[-1].lower()


def _extract_post_id_from_url(url: str) -> Optional[str]:
    """Extract a canonical post identifier from a Facebook post URL."""
    if not url:
        return None

    m = re.search(r"/(?:posts|permalink)/(?:[^/]+/)?(pfbid[A-Za-z0-9]+|\d+)", url)
    if m:
        return m.group(1)

    m = re.search(r"/(?:videos|reels?)/(?:[^/]+/)?(\d+)", url)
    if m:
        return m.group(1)

    m = re.search(r"/photos/(?:[^/]+/)?(\d+)", url)
    if m:
        return m.group(1)

    parsed = urlparse(url)
    qs = parse_qs(parsed.query)
    for key in ("story_fbid", "fbid"):
        if key in qs and qs[key]:
            return qs[key][0]

    m = re.search(r"(pfbid[A-Za-z0-9]{15,})", url)
    if m:
        return m.group(1)

    return None


def _clean_post_url(url: str, base_page_url: str) -> str:
    """Strip tracking query params from a Facebook post URL."""
    if not url:
        return base_page_url
    if url.startswith("/"):
        url = urljoin("https://www.facebook.com", url)

    parsed = urlparse(url)
    if "permalink.php" in parsed.path or "story.php" in parsed.path or "photo" in parsed.path:
        qs = parse_qs(parsed.query)
        keep = {}
        for k in ("story_fbid", "id", "fbid"):
            if k in qs:
                keep[k] = qs[k][0]
        if keep:
            query_str = "&".join(f"{k}={v}" for k, v in keep.items())
            return f"https://www.facebook.com{parsed.path}?{query_str}"
    return f"https://www.facebook.com{parsed.path}".rstrip("/")


def _find_first_key(obj: Any, target_key: str) -> Any:
    """Recursively find the first occurrence of target_key in a nested dict/list, ignoring SKIP_JSON_KEYS."""
    if isinstance(obj, dict):
        if target_key in obj and obj[target_key] is not None:
            return obj[target_key]
        for k, v in obj.items():
            if k in SKIP_JSON_KEYS:
                continue
            res = _find_first_key(v, target_key)
            if res is not None:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _find_first_key(item, target_key)
            if res is not None:
                return res
    return None


def _find_attached_story(obj: Any) -> Optional[Dict[str, Any]]:
    """Recursively find a non-null shared/attached_story dict inside a Story unit."""
    if isinstance(obj, dict):
        att = obj.get("attached_story")
        if isinstance(att, dict) and att:
            return att
        for k, v in obj.items():
            if k in ("feedback", "comments", "display_comments", "comment_rendering_instance"):
                continue
            res = _find_attached_story(v)
            if res is not None:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _find_attached_story(item)
            if res is not None:
                return res
    return None


def _is_true_post_permalink(url: Optional[str]) -> bool:
    """Return True if `url` is a canonical post permalink (not a single `/photo`, `/photos/`, or `/reel/` view)."""
    if not url or "facebook.com" not in url.lower():
        return False
    low = url.lower()
    if any(k in low for k in ("/photos/", "/photo.php", "/photo/", "/photo?", "/reel/", "/reels/", "/videos/")):
        return False
    return any(p in low for p in ("/posts/", "/permalink/", "permalink.php", "story.php")) and bool(
        _extract_post_id_from_url(url)
    )


def _find_true_post_permalink(obj: Any) -> Optional[str]:
    """Recursively find a canonical `/posts/` or `/permalink/` URL inside a Story node."""
    if isinstance(obj, dict):
        for k in ("wwwURL", "url", "permalink_url", "shareable_url"):
            val = obj.get(k)
            if isinstance(val, str) and _is_true_post_permalink(val):
                return val
        for k, v in obj.items():
            if k in SKIP_JSON_KEYS:
                continue
            res = _find_true_post_permalink(v)
            if res:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _find_true_post_permalink(item)
            if res:
                return res
    return None


def _find_post_permalink(obj: Any) -> Optional[str]:
    """Find a Facebook post permalink URL inside metadata/context_layout (preferring `/posts/` URLs first)."""
    true_post = _find_true_post_permalink(obj)
    if true_post:
        return true_post

    if isinstance(obj, dict):
        for k in ("wwwURL", "url", "permalink_url"):
            val = obj.get(k)
            if isinstance(val, str) and _extract_post_id_from_url(val):
                return val
        for k, v in obj.items():
            if k in SKIP_JSON_KEYS:
                continue
            res = _find_post_permalink(v)
            if res:
                return res
    elif isinstance(obj, list):
        for item in obj:
            res = _find_post_permalink(item)
            if res:
                return res
    return None


def _extract_story_message(node: Any) -> str:
    """Extract post message text from a Story or attached_story dict (excluding comments)."""
    if not isinstance(node, dict):
        return ""

    msg_obj = node.get("message")
    if isinstance(msg_obj, dict):
        if isinstance(msg_obj.get("text"), str) and msg_obj["text"].strip():
            return msg_obj["text"].strip()
        inner = _extract_story_message(msg_obj.get("story"))
        if inner:
            return inner
        t = _find_first_key(msg_obj, "text")
        if isinstance(t, str) and t.strip():
            return t.strip()

    comet = node.get("comet_sections")
    if isinstance(comet, dict):
        for key in ("message", "message_container", "content"):
            sub = comet.get(key)
            if isinstance(sub, dict):
                text = _extract_story_message(sub)
                if text:
                    return text
                if key in ("message", "message_container"):
                    t = _find_first_key(sub, "text")
                    if isinstance(t, str) and t.strip():
                        return t.strip()

    if isinstance(node.get("story"), dict):
        text = _extract_story_message(node["story"])
        if text:
            return text

    for k, v in node.items():
        if k in SKIP_JSON_KEYS or k in ("message", "comet_sections", "story"):
            continue
        if isinstance(v, (dict, list)):
            msg = _find_first_key(v, "message")
            if isinstance(msg, dict) and isinstance(msg.get("text"), str) and msg["text"].strip():
                return msg["text"].strip()

    return ""


def _extract_attachment_card_text(node: Any) -> str:
    """Fallback text extraction for shared event/link cards that store title/description in attachments."""
    parts: List[str] = []
    for key in ("title_with_entities", "card_title", "description"):
        obj = _find_first_key(node, key)
        if isinstance(obj, dict) and isinstance(obj.get("text"), str):
            val = obj["text"].strip()
            if val and val not in parts:
                parts.append(val)
    return "\n".join(parts)


def _belongs_to_fanpage(actors: Any, permalink: Optional[str], page_slug: str) -> bool:
    """Verify that the Story node was authored/shared by the target fanpage and not a visitor."""
    if not page_slug:
        return True

    is_numeric_or_profile = page_slug.isdigit() or page_slug.startswith(("profile_", "people_"))

    if isinstance(actors, list) and actors:
        first_actor = actors[0]
        if isinstance(first_actor, dict):
            actor_url = (first_actor.get("url") or "").lower()
            if actor_url and "facebook.com/" in actor_url:
                actor_slug = _extract_page_slug(actor_url)
                if actor_slug and actor_slug != page_slug and not is_numeric_or_profile:
                    return False

    if isinstance(permalink, str) and "facebook.com/" in permalink:
        parsed = urlparse(permalink)
        parts = [p for p in parsed.path.strip("/").split("/") if p]
        if parts and parts[0].lower() == "people":
            if not is_numeric_or_profile and parts[-1].lower() != page_slug:
                return False
        if len(parts) >= 2 and parts[1].lower() in ("posts", "videos", "photos", "reel", "reels"):
            owner_slug = parts[0].lower()
            if owner_slug != page_slug and not is_numeric_or_profile:
                return False

    return True


def _collect_media_urls(
    node: Any,
    found: Set[str],
    actor_id: Optional[str] = None,
    allow_shared: bool = True,
) -> None:
    """
    Extract photo attachment URLs from a Story's attachments (including shared post attachments
    when `allow_shared=True`, while excluding comment images and unrelated sidebars).
    """
    if isinstance(node, dict):
        typename = node.get("__typename", "")
        if typename == "ExternalUrl" or (typename == "Story" and not allow_shared):
            return

        owner = node.get("owner")
        if (
            not allow_shared
            and isinstance(owner, dict)
            and actor_id
            and owner.get("id")
            and str(owner.get("id")) != str(actor_id)
        ):
            return

        for img_key in ("photo_image", "image"):
            sub = node.get(img_key)
            if isinstance(sub, dict):
                uri = sub.get("uri")
                if (
                    isinstance(uri, str)
                    and uri.startswith("http")
                    and "emoji" not in uri
                    and "rsrc.php" not in uri
                ):
                    found.add(uri)

        for k, v in node.items():
            if k in SKIP_JSON_KEYS and not (allow_shared and k == "attached_story"):
                continue
            _collect_media_urls(v, found, actor_id=actor_id, allow_shared=allow_shared)
    elif isinstance(node, list):
        for item in node:
            _collect_media_urls(item, found, actor_id=actor_id, allow_shared=allow_shared)


def _extract_comet_story_unit(
    data: Dict[str, Any],
    page_url: str,
    page_slug: str,
    collected: Dict[str, Dict],
) -> None:
    """
    Extract a single timeline post from a top-level Facebook Comet `Story` unit (containing `comet_sections`).
    Includes both original fanpage posts and posts shared by the fanpage (`attached_story`),
    while filtering out visitor posts and comments.
    """
    comet = data.get("comet_sections")
    if not isinstance(comet, dict):
        return

    content_section = comet.get("content") or {}
    content_story = content_section.get("story") if isinstance(content_section, dict) else {}
    if not isinstance(content_story, dict):
        content_story = {}

    context_layout = comet.get("context_layout") or {}
    attached_story = _find_attached_story(data)

    # 1. Extract canonical post_id (prefer outer fanpage story ID)
    post_id = str(
        content_story.get("post_id")
        or data.get("post_id")
        or _find_first_key(content_story, "post_id")
        or _find_first_key(context_layout, "post_id")
        or ""
    ).strip()

    # 2. Extract post permalink URL (strictly preferring canonical `/posts/` permalinks over `/photos/` or `/reel/`)
    true_permalink = (
        (content_story.get("wwwURL") if _is_true_post_permalink(content_story.get("wwwURL")) else None)
        or (content_story.get("url") if _is_true_post_permalink(content_story.get("url")) else None)
        or (data.get("wwwURL") if _is_true_post_permalink(data.get("wwwURL")) else None)
        or _find_true_post_permalink(context_layout)
        or _find_true_post_permalink(comet.get("timestamp"))
    )
    permalink = (
        true_permalink
        or content_story.get("wwwURL")
        or content_story.get("url")
        or data.get("wwwURL")
        or _find_post_permalink(context_layout)
        or _find_post_permalink(comet.get("timestamp"))
        or _find_first_key(context_layout, "url")
        or _find_first_key(comet.get("timestamp"), "url")
    )

    # 3. Extract author/actor info of the outer timeline unit and verify it belongs to this fanpage
    actors = content_story.get("actors") or data.get("actors") or _find_first_key(context_layout, "actors")
    if not _belongs_to_fanpage(actors, permalink, page_slug):
        return

    actor_id = None
    if isinstance(actors, list) and actors and isinstance(actors[0], dict):
        actor_id = actors[0].get("id")

    # 4. Extract outer fanpage message + shared post (`attached_story`) message if present
    outer_text = _extract_story_message(content_story) or _extract_story_message(data)
    shared_text = ""
    if isinstance(attached_story, dict):
        shared_text = _extract_story_message(attached_story)
        if not shared_text:
            shared_text = _extract_attachment_card_text(attached_story)

    if outer_text and shared_text and shared_text not in outer_text:
        message_text = f"{outer_text}\n\n{shared_text}"
    else:
        message_text = outer_text or shared_text

    if not message_text:
        message_text = _extract_attachment_card_text(content_story)

    # 5. Extract creation_time from context_layout / metadata (or fallback to attached_story)
    creation_time = (
        _find_first_key(context_layout, "creation_time")
        or _find_first_key(comet.get("timestamp"), "creation_time")
        or content_story.get("creation_time")
        or data.get("creation_time")
        or ( _find_first_key(attached_story, "creation_time") if isinstance(attached_story, dict) else None )
    )

    if not post_id and isinstance(permalink, str):
        post_id = _extract_post_id_from_url(permalink) or ""
    if not post_id and isinstance(attached_story, dict):
        post_id = str(
            attached_story.get("post_id")
            or _find_first_key(attached_story, "post_id")
            or _extract_post_id_from_url(str(_find_post_permalink(attached_story) or ""))
            or ""
        ).strip()

    # 6. Extract media URLs from both the outer post and any shared/attached post
    media_set: Set[str] = set()
    attachments = content_story.get("attachments") or data.get("attachments")
    if attachments:
        _collect_media_urls(attachments, media_set, actor_id=actor_id, allow_shared=True)
    if isinstance(attached_story, dict):
        _collect_media_urls(attached_story, media_set, actor_id=actor_id, allow_shared=True)

    if not post_id or (not message_text and not media_set):
        return

    if (
        not _is_true_post_permalink(permalink)
        and post_id.startswith("pfbid")
        and not _extract_post_id_from_url(page_url)
    ):
        clean_url = f"{page_url.rstrip('/')}/posts/{post_id}"
    else:
        clean_url = (
            _clean_post_url(permalink, page_url)
            if isinstance(permalink, str) and "facebook.com" in permalink and _extract_post_id_from_url(permalink)
            else (
                _clean_post_url(page_url, page_url)
                if _extract_post_id_from_url(page_url)
                else f"{page_url.rstrip('/')}/posts/{post_id}"
            )
        )

    # Final check that the resolved permalink is not pointing to another user/page
    if not _belongs_to_fanpage(actors, clean_url, page_slug):
        return

    published_dt = datetime.now(LOCAL_TIMEZONE)
    if isinstance(creation_time, (int, float)) and creation_time > 1000000000:
        published_dt = datetime.fromtimestamp(creation_time, tz=LOCAL_TIMEZONE)

    actor_name: Optional[str] = None
    actor_url: Optional[str] = None
    if isinstance(actors, list) and actors and isinstance(actors[0], dict):
        raw_name = actors[0].get("name")
        if isinstance(raw_name, str) and raw_name.strip():
            actor_name = raw_name.strip()
        raw_actor_url = actors[0].get("url") or actors[0].get("wwwURL")
        if isinstance(raw_actor_url, str) and "facebook.com" in raw_actor_url:
            actor_url = raw_actor_url.strip()

    existing = collected.get(post_id)
    if not existing or (len(message_text) > len(existing.get("content", ""))):
        collected[post_id] = {
            "post_id": post_id,
            "post_url": clean_url,
            "content": message_text.strip(),
            "media_urls": list(media_set),
            "published_at": published_dt,
            "author_name": actor_name or (existing.get("author_name") if existing else None),
            "author_url": actor_url or (existing.get("author_url") if existing else None),
        }


def _walk_graphql_for_posts(
    data: Any,
    page_url: str,
    page_slug: str,
    collected: Dict[str, Dict],
) -> None:
    """
    Walk Facebook Relay / GraphQL JSON objects to find top-level timeline Story units.
    Once a top-level Story with `comet_sections` is processed, we do NOT recurse into it,
    preventing duplicate extractions, comment extractions, and shared inner story extractions.
    """
    if isinstance(data, dict):
        if isinstance(data.get("comet_sections"), dict) and (
            data.get("__typename") == "Story" or "content" in data["comet_sections"]
        ):
            _extract_comet_story_unit(data, page_url, page_slug, collected)
            return

        for k, v in data.items():
            if k in SKIP_JSON_KEYS:
                continue
            _walk_graphql_for_posts(v, page_url, page_slug, collected)

    elif isinstance(data, list):
        for item in data:
            _walk_graphql_for_posts(item, page_url, page_slug, collected)


_STEALTH_INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
"""


def _build_playwright_proxy(proxy_url_override: Optional[str] = None) -> Optional[Dict[str, str]]:
    """Build Playwright proxy dict from FB_PROXY_URL or override (e.g. http://user:pass@host:port or socks5://host:port)."""
    raw = (proxy_url_override or os.environ.get("FB_PROXY_URL", "")).strip()
    if not raw:
        return None
    if "://" not in raw:
        raw = f"http://{raw}"
    parsed = urlparse(raw)
    if not parsed.hostname:
        return None
    server = f"{parsed.scheme}://{parsed.hostname}"
    if parsed.port:
        server = f"{server}:{parsed.port}"
    proxy: Dict[str, str] = {"server": server}
    if parsed.username is not None:
        proxy["username"] = unquote(parsed.username)
    if parsed.password is not None:
        proxy["password"] = unquote(parsed.password)
    return proxy


async def _launch_browser(p: Any, proxy_url_override: Optional[str] = None) -> Browser:
    launch_kwargs: Dict[str, Any] = {
        "headless": True,
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--disable-notifications",
            "--no-sandbox",
        ],
    }
    proxy_cfg = _build_playwright_proxy(proxy_url_override=proxy_url_override)
    if proxy_cfg:
        has_auth = "yes" if proxy_cfg.get("username") else "no"
        print(f"[scraper] Playwright proxy enabled: {proxy_cfg.get('server')} (auth: {has_auth})")
        launch_kwargs["proxy"] = proxy_cfg
    return await p.chromium.launch(**launch_kwargs)


async def test_facebook_proxy(proxy_url: Optional[str] = None) -> Dict[str, Any]:
    """
    Test residential proxy connectivity:
    1. Checks public outbound IP via https://api.ipify.org
    2. Opens https://www.facebook.com to check accessibility
    Returns dict with test status, outbound IP, latency, and any error message.
    """
    import socket
    import time

    proxy_cfg = _build_playwright_proxy(proxy_url)
    if not proxy_cfg and not proxy_url:
        return {
            "success": False,
            "error": "No proxy configured. Please set FB_PROXY_URL in .env or provide a proxy URL.",
            "public_ip": None,
            "latency_ms": None,
        }

    start_time = time.time()
    if proxy_cfg and proxy_cfg.get("server"):
        parsed_srv = urlparse(proxy_cfg["server"])
        p_host = parsed_srv.hostname
        p_port = parsed_srv.port or (1080 if parsed_srv.scheme.startswith("socks") else 8080)
        if p_host:
            try:
                with socket.create_connection((p_host, p_port), timeout=3.5):
                    pass
            except OSError as sock_err:
                elapsed_ms = round((time.time() - start_time) * 1000, 1)
                return {
                    "success": False,
                    "proxy_server": proxy_cfg.get("server"),
                    "public_ip": None,
                    "latency_ms": elapsed_ms,
                    "error": (
                        f"Proxy server {p_host}:{p_port} is unreachable over TCP ({sock_err}). "
                        "Check: (1) Tailscale is running & connected on BOTH this machine and your phone, "
                        "(2) Every Proxy Settings -> HTTP Proxy -> Host is set to 0.0.0.0 (not 127.0.0.1 or Wi-Fi IP), "
                        "and (3) the HTTP/HTTPS port matches (Every Proxy defaults to 8080 unless changed to 8000)."
                    ),
                }
    try:
        async with async_playwright() as p:
            browser = await _launch_browser(p, proxy_url_override=proxy_url)
            try:
                context = await _new_stealth_context(browser)
                page = await context.new_page()

                # 1. Fetch public IP
                public_ip = "Unknown"
                try:
                    res = await page.goto("https://api.ipify.org?format=json", timeout=15000)
                    if res and res.status == 200:
                        body = json.loads(await res.text())
                        public_ip = body.get("ip", "Unknown")
                except Exception as ip_err:
                    public_ip = f"Failed to query IP: {ip_err}"

                # 2. Check Facebook accessibility
                fb_res = await page.goto("https://www.facebook.com", timeout=25000, wait_until="domcontentloaded")
                fb_status = fb_res.status if fb_res else None
                elapsed_ms = round((time.time() - start_time) * 1000, 1)

                return {
                    "success": True,
                    "proxy_server": proxy_cfg.get("server") if proxy_cfg else None,
                    "public_ip": public_ip,
                    "fb_status": fb_status,
                    "latency_ms": elapsed_ms,
                    "error": None,
                }
            finally:
                await browser.close()
    except Exception as exc:
        elapsed_ms = round((time.time() - start_time) * 1000, 1)
        return {
            "success": False,
            "proxy_server": proxy_cfg.get("server") if proxy_cfg else None,
            "public_ip": None,
            "latency_ms": elapsed_ms,
            "error": str(exc),
        }


async def _new_stealth_context(browser: Browser) -> BrowserContext:
    tz_id = getattr(SCRAPE_TIMEZONE, "key", None) or (
        SCRAPE_TIMEZONE if isinstance(SCRAPE_TIMEZONE, str) else "Asia/Ho_Chi_Minh"
    )
    context = await browser.new_context(
        user_agent=USER_AGENT,
        viewport={"width": 1280, "height": 900},
        locale="en-US",
        timezone_id=tz_id,
        extra_http_headers={"Accept-Language": "en-US,en;q=0.9,vi;q=0.8"},
    )
    await context.add_init_script(_STEALTH_INIT_SCRIPT)
    return context


def _attach_graphql_listener(
    page: Page,
    get_page_url: Any,
    page_slug: str,
    collected_posts: Dict[str, Dict],
) -> None:
    async def handle_response(response: Response) -> None:
        if "/api/graphql" in response.url and response.status == 200:
            try:
                text = await response.text()
                base_url = get_page_url()
                for line in text.splitlines():
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                        _walk_graphql_for_posts(data, base_url, page_slug, collected_posts)
                    except json.JSONDecodeError:
                        continue
            except Exception:
                pass

    page.on("response", handle_response)


async def _parse_embedded_scripts(
    page: Page,
    page_url: str,
    page_slug: str,
    collected_posts: Dict[str, Dict],
) -> None:
    """Parse embedded <script type="application/json"> Relay payloads from initial HTML."""
    scripts_json = await page.evaluate(
        """() => {
            return Array.from(document.querySelectorAll('script[type="application/json"]'))
                .map(s => s.textContent)
                .filter(Boolean);
        }"""
    )
    for raw_script in scripts_json:
        try:
            data = json.loads(raw_script)
            _walk_graphql_for_posts(data, page_url, page_slug, collected_posts)
        except Exception:
            continue


async def _dismiss_login_popup(page: Page) -> None:
    """Close Facebook's unauthenticated login modal/banner and restore page scrollability."""
    try:
        has_dialog = await page.evaluate(
            "() => document.querySelectorAll('div[role=\"dialog\"]').length > 0"
        )
    except Exception:
        has_dialog = False

    if has_dialog:
        try:
            await page.keyboard.press("Escape")
        except Exception:
            pass

        close_selectors = [
            'div[role="dialog"] [aria-label="Close"]',
            'div[role="dialog"] [aria-label="Đóng"]',
            '[aria-label="Close"][role="button"]',
        ]
        for selector in close_selectors:
            try:
                btn = page.locator(selector).first
                if await btn.is_visible(timeout=250):
                    await btn.click(timeout=800)
                    await page.wait_for_timeout(200)
                    break
            except Exception:
                continue

    try:
        await page.evaluate(
            """() => {
                document.querySelectorAll('div[role="dialog"]').forEach(d => d.remove());
                document.documentElement.style.overflow = 'auto';
                if (document.body) {
                    document.body.style.overflow = 'auto';
                }
            }"""
        )
    except Exception:
        pass


async def _extract_page_metadata(page: Page) -> Dict[str, Any]:
    """Capture document title, URL, og:title, heading candidates, and block-wall signals."""
    try:
        return await page.evaluate(
            """() => {
                const ogTitleEl = document.querySelector('meta[property="og:title"], meta[name="og:title"]');
                const h1Texts = Array.from(document.querySelectorAll('h1'))
                    .map(el => (el.innerText || '').trim())
                    .filter(Boolean);
                return {
                    title: (document.title || '').trim(),
                    url: window.location.href || '',
                    og_title: ogTitleEl ? (ogTitleEl.getAttribute('content') || '').trim() : '',
                    h1_texts: h1Texts,
                    has_login_form: Boolean(
                        document.querySelector('form[action*="login"], input[name="pass"][type="password"]')
                    ),
                    article_count: document.querySelectorAll('div[role="article"]').length,
                };
            }"""
        )
    except Exception:
        return {
            "title": "",
            "url": page.url or "",
            "og_title": "",
            "h1_texts": [],
            "has_login_form": False,
            "article_count": 0,
        }


def _resolve_fanpage_title(
    collected_posts: Dict[str, Dict],
    meta: Dict[str, Any],
) -> Optional[str]:
    """Select the cleanest genuine fanpage name, rejecting Facebook/login/error titles."""
    author_counts = Counter(
        cleaned
        for post in collected_posts.values()
        if (cleaned := clean_fanpage_name(post.get("author_name"))) is not None
    )
    if author_counts:
        return author_counts.most_common(1)[0][0]

    candidates = [
        *(meta.get("h1_texts") or []),
        meta.get("og_title"),
        meta.get("title"),
    ]
    for raw in candidates:
        cleaned = clean_fanpage_name(raw)
        if cleaned:
            return cleaned
    return None


def _is_blocked_shell(meta: Dict[str, Any], collected_posts: Dict[str, Dict]) -> bool:
    """Return True when Facebook returned a login wall, checkpoint, or unhydrated shell with 0 posts."""
    if collected_posts:
        return False
    url_lower = (meta.get("url") or "").lower()
    if any(token in url_lower for token in ("/login", "/checkpoint", "/recover/")):
        return True
    if meta.get("article_count", 0) == 0:
        if meta.get("has_login_form") or clean_fanpage_name(meta.get("title")) is None:
            return True
    return False


async def _extract_dom_fallback_posts(
    page: Page,
    page_url: str,
    collected_posts: Dict[str, Dict],
) -> None:
    """Extract posts directly from top-level DOM role='article' nodes when GraphQL missed them."""
    try:
        dom_articles = await page.evaluate(
            """() => {
                const topArticles = Array.from(document.querySelectorAll('div[role="article"]'))
                    .filter(el => !el.parentElement || !el.parentElement.closest('div[role="article"]'));
                return topArticles.slice(0, 10).map(article => {
                    const msgEls = Array.from(
                        article.querySelectorAll('div[data-ad-preview="message"], div[data-ad-comet-preview="message"]')
                    );
                    const msgText = msgEls.length
                        ? msgEls.map(m => (m.innerText || '').trim()).filter(Boolean).join('\\n')
                        : Array.from(article.querySelectorAll('div[dir="auto"]'))
                              .map(d => (d.innerText || '').trim())
                              .filter(t => t.length > 20)
                              .slice(0, 4)
                              .join('\\n');
                    const linkEl = article.querySelector(
                        'a[href*="/posts/"], a[href*="permalink.php"], a[href*="story.php"], a[href*="/reel"], a[href*="/videos/"], a[href*="/photo"]'
                    );
                    const authorEl = article.querySelector('h2 a, h3 a, h4 a, strong a');
                    const imgs = Array.from(article.querySelectorAll('img[src]'))
                        .filter(img => {
                            const src = img.getAttribute('src') || '';
                            if (!src.includes('scontent') && !src.includes('fbcdn')) return false;
                            if (src.includes('emoji.php')) return false;
                            return (img.naturalWidth || img.width || 200) >= 120;
                        })
                        .map(img => img.getAttribute('src'));
                    return {
                        href: linkEl ? (linkEl.getAttribute('href') || '').trim() : '',
                        content: (msgText || '').trim(),
                        author_name: authorEl ? (authorEl.innerText || '').trim() : '',
                        author_url: authorEl ? (authorEl.getAttribute('href') || '').trim() : '',
                        media_urls: Array.from(new Set(imgs)).slice(0, 6),
                    };
                });
            }"""
        )
    except Exception:
        return

    now_local = datetime.now(LOCAL_TIMEZONE)
    for item in dom_articles or []:
        href = item.get("href") or ""
        post_id = _extract_post_id_from_url(href)
        content = (item.get("content") or "").strip()
        media_urls = item.get("media_urls") or []
        if not post_id or (len(content) < 10 and not media_urls):
            continue
        if post_id in collected_posts:
            continue
        collected_posts[post_id] = {
            "post_id": post_id,
            "post_url": _clean_post_url(href, page_url),
            "content": content,
            "media_urls": media_urls,
            "published_at": now_local,
            "author_name": clean_fanpage_name(item.get("author_name")),
            "author_url": item.get("author_url") or None,
        }


def _build_fanpage_candidate_urls(page_url: str) -> List[str]:
    """Return primary fanpage URL followed by /posts fallback URL when applicable."""
    candidates = [page_url]
    parsed = urlparse(page_url)
    path = parsed.path.strip("/")
    if path.lower() == "profile.php":
        if "sk=posts" not in parsed.query.lower():
            sep = "&" if parsed.query else "?"
            candidates.append(f"{page_url}{sep}sk=posts")
    elif not path.lower().endswith("/posts"):
        candidates.append(f"{page_url.rstrip('/')}/posts")
    return candidates


async def scrape_fanpage(page_url: str, scroll_count: int = SCROLL_COUNT) -> Tuple[Optional[str], List[Dict]]:
    """
    Scrape a public Facebook fanpage without logging in.
    Extracts only the fanpage's own posts (excluding comments and shared media from other pages).
    Returns (cleaned_page_title, list_of_post_dicts).
    Raises RuntimeError when Facebook blocks access with a login/checkpoint wall and 0 posts.
    """
    collected_posts: Dict[str, Dict] = {}
    page_slug = _extract_page_slug(page_url)
    last_meta: Dict[str, Any] = {}
    resolved_title: Optional[str] = None
    candidate_urls = _build_fanpage_candidate_urls(page_url)

    async with async_playwright() as p:
        browser = await _launch_browser(p)
        try:
            for attempt_idx, target_url in enumerate(candidate_urls):
                context = await _new_stealth_context(browser)
                page = await context.new_page()
                _attach_graphql_listener(page, lambda u=target_url: u, page_slug, collected_posts)

                try:
                    await page.goto(target_url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
                    try:
                        await page.wait_for_selector('div[role="article"]', timeout=4500)
                        await page.wait_for_timeout(1000)
                    except Exception:
                        await page.wait_for_timeout(2500)

                    await _dismiss_login_popup(page)
                    await _parse_embedded_scripts(page, target_url, page_slug, collected_posts)

                    # Scroll down to trigger lazy loading of timeline posts
                    for _ in range(scroll_count):
                        await _dismiss_login_popup(page)
                        prev_y = await page.evaluate("() => window.scrollY")
                        await page.evaluate("window.scrollBy(0, window.innerHeight * 1.6)")
                        await page.wait_for_timeout(SCROLL_DELAY_MS)
                        new_y = await page.evaluate("() => window.scrollY")
                        if new_y == prev_y:
                            await _dismiss_login_popup(page)
                            await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
                            await page.wait_for_timeout(1200)

                    last_meta = await _extract_page_metadata(page)
                    if not collected_posts and last_meta.get("article_count", 0) > 0:
                        await _extract_dom_fallback_posts(page, target_url, collected_posts)

                    candidate_title = _resolve_fanpage_title(collected_posts, last_meta)
                    if candidate_title:
                        resolved_title = candidate_title

                    if collected_posts:
                        break
                    if attempt_idx == len(candidate_urls) - 1:
                        break
                finally:
                    await context.close()
        finally:
            await browser.close()

    if not collected_posts and _is_blocked_shell(last_meta, collected_posts):
        raise RuntimeError(
            f"Blocked by Facebook login/checkpoint wall (title={last_meta.get('title')!r}, url={last_meta.get('url')!r})"
        )

    posts_list = sorted(
        collected_posts.values(),
        key=lambda x: x.get("published_at", datetime.now(LOCAL_TIMEZONE)),
        reverse=True,
    )
    return resolved_title, posts_list


async def scrape_multiple_fanpages(
    fanpages: List[Any], delay_between_pages: float = 4.0
) -> Dict[int, Tuple[Optional[str], List[Dict], Optional[str]]]:
    """
    Scrape a list of Fanpage ORM objects sequentially with a polite delay.
    Returns dict mapping fanpage.id -> (page_title, posts_list, error_message).
    """
    results: Dict[int, Tuple[Optional[str], List[Dict], Optional[str]]] = {}
    for idx, fp in enumerate(fanpages):
        try:
            title, posts = await scrape_fanpage(fp.url)
            results[fp.id] = (title, posts, None)
        except Exception as exc:
            results[fp.id] = (None, [], str(exc))

        if idx < len(fanpages) - 1:
            await asyncio.sleep(delay_between_pages)

    return results


_POST_URL_RE = re.compile(
    r"(/posts/|/permalink/|/permalink\.php|/story\.php|/reels?/|/videos/|/photos/|/photo(?:\.php|\?|/)|/share/)",
    flags=re.IGNORECASE,
)


def is_facebook_post_url(url: str) -> bool:
    """Return True if the given URL looks like a Facebook post/reel/photo/share URL rather than a fanpage root."""
    if not url:
        return False
    s = url.strip()
    if "facebook.com" not in s.lower() and "fb.com" not in s.lower():
        return False
    return bool(_POST_URL_RE.search(s))


def _derive_fanpage_url_from_url(url: Optional[str]) -> Optional[str]:
    """Derive a canonical Facebook fanpage URL from a post permalink or actor URL."""
    if not url or "facebook.com" not in url.lower():
        return None

    parsed = urlparse(url)
    path = parsed.path.strip("/")
    if not path:
        return None

    parts = [p for p in path.split("/") if p]
    if not parts:
        return None

    first = parts[0].lower()
    if first == "profile.php":
        qs = parse_qs(parsed.query)
        pid = qs.get("id", [""])[0]
        return f"https://www.facebook.com/profile.php?id={pid}" if pid else None

    if first in ("permalink.php", "story.php"):
        qs = parse_qs(parsed.query)
        pid = qs.get("id", [""])[0]
        return f"https://www.facebook.com/profile.php?id={pid}" if pid else None

    if first in ("people", "pages") and len(parts) >= 3:
        return f"https://www.facebook.com/{parts[0]}/{parts[1]}/{parts[2]}"

    reserved = {
        "share", "reel", "reels", "watch", "photo", "photo.php", "photos",
        "videos", "events", "groups", "story.php", "permalink.php",
    }
    if first in reserved:
        return None

    return f"https://www.facebook.com/{parts[0]}"


def _extract_actor_or_owner_meta(node: Any) -> Tuple[Optional[str], Optional[str]]:
    """Extract `(author_name, author_url)` from a Story, Photo, or Video/Reel Relay node."""
    if not isinstance(node, dict):
        return None, None

    candidates: List[Dict[str, Any]] = []
    actors = node.get("actors")
    if isinstance(actors, list) and actors and isinstance(actors[0], dict):
        candidates.append(actors[0])
    for key in ("owner", "video_owner"):
        sub = node.get(key)
        if isinstance(sub, dict):
            candidates.append(sub)

    sfv = node.get("short_form_video_context")
    if isinstance(sfv, dict):
        vid = sfv.get("video")
        if isinstance(vid, dict) and isinstance(vid.get("owner"), dict):
            candidates.append(vid["owner"])
        if isinstance(sfv.get("video_owner"), dict):
            candidates.append(sfv["video_owner"])

    name: Optional[str] = None
    url: Optional[str] = None
    fallback_id: Optional[str] = None
    for cand in candidates:
        if not name:
            raw_n = cand.get("name")
            if isinstance(raw_n, str) and raw_n.strip():
                name = raw_n.strip()
        if not url:
            raw_u = cand.get("url") or cand.get("wwwURL")
            if isinstance(raw_u, str) and "facebook.com" in raw_u:
                url = raw_u.strip()
        if not fallback_id:
            raw_id = cand.get("id")
            if raw_id is not None and str(raw_id).isdigit():
                fallback_id = str(raw_id)

    if not url and fallback_id:
        url = f"https://www.facebook.com/profile.php?id={fallback_id}"
    return name, url


def _merge_media_or_reel_candidate(
    collected: Dict[str, Dict[str, Any]],
    *,
    post_id: str,
    post_url: str,
    content: str,
    media_urls: Set[str],
    creation_time: Any,
    author_name: Optional[str],
    author_url: Optional[str],
) -> None:
    """Merge extracted Photo/Reel/Video fields across split Relay payload chunks for the same `post_id`."""
    if not post_id:
        return
    existing = collected.get(post_id)
    prev_content = (existing.get("content") or "").strip() if existing else ""
    new_content = (content or "").strip()
    best_content = new_content if len(new_content) >= len(prev_content) else prev_content

    merged_media = list(existing.get("media_urls") or []) if existing else []
    for u in media_urls:
        if u not in merged_media:
            merged_media.append(u)

    if not best_content and not merged_media and existing is None:
        return

    published_dt = existing.get("published_at") if existing else None
    if isinstance(creation_time, (int, float)) and creation_time > 1000000000:
        published_dt = datetime.fromtimestamp(creation_time, tz=LOCAL_TIMEZONE)
    elif published_dt is None:
        published_dt = datetime.now(LOCAL_TIMEZONE)

    existing_url = existing.get("post_url") if existing else None
    best_url = (
        post_url
        if _is_true_post_permalink(post_url) or not existing_url
        else (existing_url if _is_true_post_permalink(existing_url) else post_url)
    )

    collected[post_id] = {
        "post_id": post_id,
        "post_url": best_url,
        "content": best_content,
        "media_urls": merged_media,
        "published_at": published_dt,
        "author_name": author_name or (existing.get("author_name") if existing else None),
        "author_url": author_url or (existing.get("author_url") if existing else None),
    }


def _extract_media_or_reel_nodes(
    data: Any,
    target_url: str,
    expected_ids: Set[str],
    collected: Dict[str, Dict[str, Any]],
) -> None:
    """Extract full untruncated caption text, media, timestamps, and author metadata from
    Facebook `/photos/`, `/photo.php`, `/reel/`, `/reels/`, and `/videos/` Relay JSON payloads.
    """
    if isinstance(data, dict):
        node_id = str(data.get("id") or "").strip()
        is_photo_node = bool(
            data.get("__typename") == "Photo"
            or data.get("__isMedia") == "Photo"
            or (
                node_id.isdigit()
                and ("__isMedia" in data or "message_preferred_body" in data)
                and any(k in data for k in ("message", "message_preferred_body", "creation_story", "container_story", "image"))
            )
        )
        is_video_wrapper = isinstance(data.get("video"), dict) and str(data["video"].get("id") or "").isdigit()
        is_video_node = data.get("__typename") == "Video" and node_id.isdigit()

        if is_video_wrapper:
            vnode = data["video"]
            vid = str(vnode.get("id") or "").strip()
            if not expected_ids or vid in expected_ids:
                cs = vnode.get("creation_story") if isinstance(vnode.get("creation_story"), dict) else {}
                msg_text = (
                    _extract_story_message(cs)
                    or _extract_story_message(vnode)
                    or (
                        vnode["savable_description"]["text"].strip()
                        if isinstance(vnode.get("savable_description"), dict)
                        and isinstance(vnode["savable_description"].get("text"), str)
                        else ""
                    )
                )
                ctime = (
                    cs.get("creation_time")
                    or vnode.get("publish_time")
                    or vnode.get("created_time")
                    or _find_first_key(cs, "creation_time")
                )
                a_name, a_url = _extract_actor_or_owner_meta(cs)
                if not a_name or not a_url:
                    v_name, v_url = _extract_actor_or_owner_meta(vnode)
                    a_name = a_name or v_name
                    a_url = a_url or v_url

                media_set: Set[str] = set()
                _collect_media_urls(vnode, media_set, allow_shared=True)
                fft = vnode.get("first_frame_thumbnail")
                if isinstance(fft, str) and fft.startswith("http"):
                    media_set.add(fft)

                true_post_u = _find_true_post_permalink(cs)
                clean_u = _clean_post_url(true_post_u, target_url) if true_post_u else _clean_post_url(target_url, target_url)
                _merge_media_or_reel_candidate(
                    collected,
                    post_id=vid,
                    post_url=clean_u,
                    content=msg_text,
                    media_urls=media_set,
                    creation_time=ctime,
                    author_name=a_name,
                    author_url=a_url,
                )

        elif is_photo_node or is_video_node:
            if not expected_ids or node_id in expected_ids:
                cs = data.get("creation_story") if isinstance(data.get("creation_story"), dict) else {}
                cts = data.get("container_story") if isinstance(data.get("container_story"), dict) else {}
                mpb = data.get("message_preferred_body")
                msg_text = (
                    (mpb.get("text").strip() if isinstance(mpb, dict) and isinstance(mpb.get("text"), str) and mpb.get("text").strip() else "")
                    or _extract_story_message(data)
                    or _extract_story_message(cs)
                    or _extract_story_message(cts)
                )
                ctime = (
                    data.get("created_time")
                    or data.get("publish_time")
                    or cs.get("creation_time")
                    or cts.get("creation_time")
                    or _find_first_key(cs, "creation_time")
                )
                a_name, a_url = _extract_actor_or_owner_meta(cs)
                if not a_name or not a_url:
                    c_name, c_url = _extract_actor_or_owner_meta(cts)
                    a_name = a_name or c_name
                    a_url = a_url or c_url
                if not a_name or not a_url:
                    d_name, d_url = _extract_actor_or_owner_meta(data)
                    a_name = a_name or d_name
                    a_url = a_url or d_url

                media_set = set()
                _collect_media_urls(data, media_set, allow_shared=True)
                fft = data.get("first_frame_thumbnail")
                if isinstance(fft, str) and fft.startswith("http"):
                    media_set.add(fft)

                true_post_u = _find_true_post_permalink(cts) or _find_true_post_permalink(cs)
                clean_u = _clean_post_url(true_post_u, target_url) if true_post_u else _clean_post_url(target_url, target_url)
                _merge_media_or_reel_candidate(
                    collected,
                    post_id=node_id,
                    post_url=clean_u,
                    content=msg_text,
                    media_urls=media_set,
                    creation_time=ctime,
                    author_name=a_name,
                    author_url=a_url,
                )

        for k, v in data.items():
            if k in SKIP_JSON_KEYS:
                continue
            _extract_media_or_reel_nodes(v, target_url, expected_ids, collected)

    elif isinstance(data, list):
        for item in data:
            _extract_media_or_reel_nodes(item, target_url, expected_ids, collected)


def _find_parent_or_shared_urls(
    obj: Any,
    parent_post_urls: List[str],
    shared_post_urls: List[str],
    expected_ids: Optional[Set[str]] = None,
) -> None:
    """Walk Relay/GraphQL JSON to extract:
      - `parent_post_urls`: `container_story` / `creation_story` `/posts/` permalinks for the target photo/reel/video
      - `shared_post_urls`: `attached_story` permalinks when viewing a group share or user repost
    """
    if isinstance(obj, dict):
        node_id = str(obj.get("id") or "").strip()
        is_media_entity = bool(
            "__isMedia" in obj or obj.get("__typename") in ("Photo", "Video")
        )
        if is_media_entity and expected_ids and node_id.isdigit() and node_id not in expected_ids:
            return

        for container_key in ("container_story", "creation_story"):
            cs = obj.get(container_key)
            if isinstance(cs, dict) and cs:
                cand = (
                    (cs.get("wwwURL") if _is_true_post_permalink(cs.get("wwwURL")) else None)
                    or (cs.get("url") if _is_true_post_permalink(cs.get("url")) else None)
                    or (cs.get("permalink_url") if _is_true_post_permalink(cs.get("permalink_url")) else None)
                    or _find_true_post_permalink(cs.get("comet_sections"))
                )
                if isinstance(cand, str) and _is_true_post_permalink(cand):
                    cleaned = _clean_post_url(cand, cand)
                    if cleaned not in parent_post_urls:
                        parent_post_urls.append(cleaned)

        att = obj.get("attached_story")
        if isinstance(att, dict) and att:
            cand = (
                att.get("wwwURL")
                or att.get("url")
                or att.get("permalink_url")
                or _find_post_permalink(att)
            )
            if isinstance(cand, str) and is_facebook_post_url(cand):
                cleaned = _clean_post_url(cand, cand)
                if cleaned not in shared_post_urls:
                    shared_post_urls.append(cleaned)

        for k, v in obj.items():
            if k in SKIP_JSON_KEYS and k != "attached_story":
                continue
            _find_parent_or_shared_urls(v, parent_post_urls, shared_post_urls, expected_ids=expected_ids)
    elif isinstance(obj, list):
        for item in obj:
            _find_parent_or_shared_urls(item, parent_post_urls, shared_post_urls, expected_ids=expected_ids)


async def scrape_single_post(
    post_url: str,
    *,
    unwrap_shares_and_photos: bool = True,
    _visited: Optional[Set[str]] = None,
    _depth: int = 0,
) -> Dict[str, Any]:
    """
    Scrape a single public Facebook post/photo/reel/video URL without logging in.
    Automatically:
      - Unwraps `/photos/...`, `photo.php?fbid=...`, `/reel/...`, `/reels/...`, `/videos/...` -> parent `/posts/...` URL when one exists
      - Extracts full untruncated raw caption text directly from Photo & Reel/Video Relay nodes when no `/posts/...` parent exists
      - Unwraps group/profile share posts (`attached_story`) -> original shared fanpage post URL
    Returns dict with post_id, post_url, content, media_urls, published_at, fanpage_url, fanpage_name.
    """
    target_url = post_url.strip()
    if not target_url.startswith(("http://", "https://")):
        target_url = "https://" + target_url

    visited = set(_visited or set())
    visited.add(_clean_post_url(target_url, target_url))

    seed_ids: Set[str] = set()
    initial_pid = _extract_post_id_from_url(target_url)
    if initial_pid:
        seed_ids.add(initial_pid)

    collected_posts: Dict[str, Dict] = {}
    parent_post_urls: List[str] = []
    shared_post_urls: List[str] = []
    final_url = target_url
    page_title: Optional[str] = None
    dom_fallback: Dict[str, Any] = {}

    async with async_playwright() as p:
        browser = await _launch_browser(p)
        context = await _new_stealth_context(browser)
        page = await context.new_page()

        async def _on_gql_response(response: Response) -> None:
            if "/api/graphql" in response.url and response.status == 200:
                try:
                    text = await response.text()
                    for line in text.splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            data = json.loads(line)
                            _walk_graphql_for_posts(data, final_url, "", collected_posts)
                            _extract_media_or_reel_nodes(data, final_url, seed_ids, collected_posts)
                            _find_parent_or_shared_urls(
                                data, parent_post_urls, shared_post_urls, expected_ids=seed_ids
                            )
                        except json.JSONDecodeError:
                            continue
                except Exception:
                    pass

        page.on("response", _on_gql_response)

        try:
            await page.goto(target_url, wait_until="domcontentloaded", timeout=PAGE_TIMEOUT_MS)
            await page.wait_for_timeout(2500)
            final_url = page.url or target_url
            final_pid = _extract_post_id_from_url(final_url)
            if final_pid:
                seed_ids.add(final_pid)
            visited.add(_clean_post_url(final_url, target_url))

            await _dismiss_login_popup(page)

            for eval_attempt in range(2):
                try:
                    raw_title = await page.title()
                    page_title = clean_fanpage_name(raw_title)

                    scripts_json = await page.evaluate(
                        """() => Array.from(document.querySelectorAll('script[type="application/json"]'))
                                  .map(s => s.textContent).filter(Boolean)"""
                    )
                    for raw_script in scripts_json:
                        try:
                            data = json.loads(raw_script)
                            _walk_graphql_for_posts(data, final_url, "", collected_posts)
                            _extract_media_or_reel_nodes(data, final_url, seed_ids, collected_posts)
                            _find_parent_or_shared_urls(
                                data, parent_post_urls, shared_post_urls, expected_ids=seed_ids
                            )
                        except Exception:
                            continue

                    if not collected_posts and eval_attempt == 0:
                        await page.evaluate("window.scrollBy(0, 600)")
                        await page.wait_for_timeout(1800)

                    dom_fallback = await page.evaluate(
                        """() => {
                            const meta = (prop) => {
                                const el = document.querySelector(`meta[property="${prop}"], meta[name="${prop}"]`);
                                return el ? (el.getAttribute('content') || '').trim() : '';
                            };
                            const hrefLow = (window.location.href || '').toLowerCase();
                            const isMediaOrReelView = ['/photos/', '/photo.php', '/photo/', '/photo?', '/reel/', '/reels/', '/videos/']
                                .some(tok => hrefLow.includes(tok));
                            const msgEl = document.querySelector('div[data-ad-preview="message"], div[data-ad-comet-preview="message"]');
                            // On photo/reel views, div[role="article"] is a user comment rather than the post body!
                            const articleEl = isMediaOrReelView ? null : document.querySelector('div[role="article"]');
                            const authorLink = (articleEl || document).querySelector(
                                'h2 a[href*="facebook.com"], h3 a[href*="facebook.com"], strong a[href*="facebook.com"]'
                            );
                            const canonicalEl = document.querySelector('link[rel="canonical"]');
                            const h1Texts = Array.from(document.querySelectorAll('h1'))
                                .map(el => (el.innerText || '').trim())
                                .filter(Boolean);
                            return {
                                og_title: meta('og:title'),
                                og_description: meta('og:description'),
                                meta_description: meta('description'),
                                og_image: meta('og:image'),
                                canonical: canonicalEl ? (canonicalEl.getAttribute('href') || '').trim() : '',
                                msg_text: msgEl ? (msgEl.innerText || '').trim() : '',
                                article_text: articleEl ? (articleEl.innerText || '').trim() : '',
                                author_href: authorLink ? (authorLink.getAttribute('href') || '').trim() : '',
                                author_text: authorLink ? (authorLink.innerText || '').trim() : '',
                                h1_texts: h1Texts,
                            };
                        }"""
                    )
                    break
                except Exception:
                    if eval_attempt == 0:
                        await page.wait_for_timeout(1800)
                        final_url = page.url or final_url
        finally:
            await context.close()
            await browser.close()

    expected_ids = {
        pid for pid in (
            *seed_ids,
            _extract_post_id_from_url(dom_fallback.get("canonical", "")),
        ) if pid
    }

    chosen: Optional[Dict[str, Any]] = None
    if collected_posts:
        matching_with_text = [
            collected_posts[pid]
            for pid in expected_ids
            if pid in collected_posts and (collected_posts[pid].get("content") or "").strip()
        ]
        if matching_with_text:
            chosen = max(matching_with_text, key=lambda x: len(x.get("content", "")))
        if chosen is None:
            non_empty_posts = [v for v in collected_posts.values() if (v.get("content") or "").strip()]
            if non_empty_posts:
                chosen = max(non_empty_posts, key=lambda x: len(x.get("content", "")))
            else:
                for pid in expected_ids:
                    if pid in collected_posts:
                        chosen = collected_posts[pid]
                        break

    og_or_meta_desc = dom_fallback.get("og_description") or ""
    meta_desc = dom_fallback.get("meta_description") or ""
    if len(meta_desc) > len(og_or_meta_desc):
        og_or_meta_desc = meta_desc

    fallback_text = (
        dom_fallback.get("msg_text")
        or og_or_meta_desc
        or dom_fallback.get("article_text")
        or ""
    ).strip()
    fallback_media = [dom_fallback["og_image"]] if dom_fallback.get("og_image") else []

    if chosen is None:
        canon_or_final = dom_fallback.get("canonical") or final_url
        pid = next(iter(expected_ids), None) or hashlib.sha256(canon_or_final.encode("utf-8")).hexdigest()[:16]
        chosen = {
            "post_id": pid,
            "post_url": _clean_post_url(canon_or_final, target_url),
            "content": fallback_text,
            "media_urls": fallback_media,
            "published_at": datetime.now(LOCAL_TIMEZONE),
            "author_name": dom_fallback.get("author_text") or None,
            "author_url": dom_fallback.get("author_href") or None,
        }
    else:
        if len(fallback_text) > len((chosen.get("content") or "").strip()):
            chosen["content"] = fallback_text
        if not chosen.get("media_urls") and fallback_media:
            chosen["media_urls"] = fallback_media

    if unwrap_shares_and_photos and _depth < 2:
        is_media_or_reel_view = any(
            k in u.lower()
            for u in (target_url, final_url, chosen.get("post_url") or "")
            for k in ("/photos/", "/photo.php", "/photo/", "/photo?", "/reel/", "/reels/", "/videos/")
        )
        is_group_view = "/groups/" in target_url.lower() or "/groups/" in final_url.lower()
        outer_len = len((chosen.get("content") or "").strip())

        hop_target: Optional[str] = None
        if is_media_or_reel_view or outer_len < 80:
            for pu in parent_post_urls:
                if pu not in visited and _extract_post_id_from_url(pu) not in expected_ids:
                    hop_target = pu
                    break

        if hop_target is None and shared_post_urls and (is_group_view or outer_len < 320):
            for su in shared_post_urls:
                if su not in visited and _extract_post_id_from_url(su) not in expected_ids:
                    hop_target = su
                    break

        if hop_target:
            try:
                unwrapped = await scrape_single_post(
                    hop_target,
                    unwrap_shares_and_photos=True,
                    _visited=visited,
                    _depth=_depth + 1,
                )
                if unwrapped and ((unwrapped.get("content") or "").strip() or unwrapped.get("media_urls")):
                    if len((chosen.get("content") or "").strip()) > len((unwrapped.get("content") or "").strip()):
                        unwrapped["content"] = chosen["content"]
                    if not unwrapped.get("media_urls") and chosen.get("media_urls"):
                        unwrapped["media_urls"] = chosen["media_urls"]
                    unwrapped["unwrapped_from"] = target_url
                    return unwrapped
            except Exception:
                pass

    fanpage_url = (
        _derive_fanpage_url_from_url(chosen.get("author_url"))
        or _derive_fanpage_url_from_url(chosen.get("post_url"))
        or _derive_fanpage_url_from_url(dom_fallback.get("author_href"))
        or _derive_fanpage_url_from_url(dom_fallback.get("canonical"))
        or _derive_fanpage_url_from_url(final_url)
    )
    fanpage_name: Optional[str] = None
    og_title_candidate = dom_fallback.get("og_title") or ""
    if "|" in og_title_candidate:
        og_title_candidate = og_title_candidate.split("|")[0].strip()
    for raw_name in (
        chosen.get("author_name"),
        dom_fallback.get("author_text"),
        *(dom_fallback.get("h1_texts") or []),
        og_title_candidate,
        page_title,
    ):
        cleaned = clean_fanpage_name(raw_name)
        if cleaned:
            fanpage_name = cleaned
            break

    chosen["fanpage_url"] = fanpage_url
    chosen["fanpage_name"] = fanpage_name
    return chosen
