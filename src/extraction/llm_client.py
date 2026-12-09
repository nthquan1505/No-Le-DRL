"""Option B Direct REST LLM Client (`src/extraction/llm_client.py`).

Uses Python's standard `urllib.request` with Gemini's server-side `responseSchema`
(`responseMimeType: "application/json"`) so zero external SDKs are required.

Features:
- Multi-key round-robin load balancing & `HTTP 429`/`403` cooldowns (`GeminiKeyPool`)
- Automatic model failover (`GEMINI_MODEL` -> `gemini-2.0-flash`)
- Secondary Groq OpenAI-compatible REST failover (`GROQ_API_KEY`)
- Guaranteed per-item deterministic fallback (`heuristic_extract_item`)
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple
import urllib.error
import urllib.request

from .contracts import ExtractedEventDraft, RawIngestionItem
from .heuristics import heuristic_extract_item, sanitize_and_enrich_draft
from .prompts import GEMINI_BATCH_RESPONSE_SCHEMA, SYSTEM_INSTRUCTION, build_batch_prompt

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"
GEMINI_V1BETA_BASE = "https://generativelanguage.googleapis.com/v1beta"
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

VERTEX_ENDPOINT_RE = re.compile(
    r"^projects/(?P<project>[^/]+)/locations/(?P<location>[^/]+)/endpoints/(?P<endpoint>[^/]+)$"
)
VERTEX_REP_LOCATIONS = frozenset({"us", "eu"})
_VERTEX_SCOPES = ("https://www.googleapis.com/auth/cloud-platform",)
_cached_vertex_creds: Any = None


def build_vertex_endpoint_url(endpoint_resource: str) -> Optional[Tuple[str, Optional[str]]]:
    """Resolve a Vertex AI endpoint resource name or URL into `(generateContent_url, project_id)`."""
    raw = (endpoint_resource or "").strip()
    if not raw:
        return None
    if raw.startswith(("http://", "https://")):
        url = raw if raw.endswith(":generateContent") else f"{raw}:generateContent"
        m = re.search(r"/projects/([^/]+)/locations/", raw)
        return url, (m.group(1) if m else None)
    m = VERTEX_ENDPOINT_RE.match(raw)
    if not m:
        return None
    project = m.group("project")
    location = m.group("location").lower()
    if location in VERTEX_REP_LOCATIONS:
        host = f"aiplatform.{location}.rep.googleapis.com"
    elif location == "global":
        host = "aiplatform.googleapis.com"
    else:
        host = f"{location}-aiplatform.googleapis.com"
    return f"https://{host}/v1/{raw}:generateContent", project


def _default_vertex_access_token() -> Optional[str]:
    """Obtain and cache an OAuth2 Bearer token via Google Application Default Credentials."""
    global _cached_vertex_creds
    try:
        import google.auth  # type: ignore[import-untyped]
        import google.auth.transport.requests  # type: ignore[import-untyped]
    except Exception:
        logger.warning("Vertex AI tuned endpoint configured, but `google-auth` is not installed.")
        return None

    try:
        if _cached_vertex_creds is None:
            _cached_vertex_creds, _ = google.auth.default(scopes=list(_VERTEX_SCOPES))
        if not _cached_vertex_creds.valid or not _cached_vertex_creds.token:
            _cached_vertex_creds.refresh(google.auth.transport.requests.Request())
        return str(_cached_vertex_creds.token or "").strip() or None
    except Exception as exc:
        logger.warning("Failed to obtain Vertex AI ADC access token: %s", exc)
        return None

DEFAULT_GEMINI_MODEL = "gemini-2.5-flash-lite"
FALLBACK_GEMINI_MODELS: Tuple[str, ...] = (
    "gemini-2.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.0-flash",
)
DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"
DEFAULT_CUSTOM_LLM_MODEL = "event-extractor"
DEFAULT_BATCH_SIZE = 5

HttpPostCallable = Callable[[str, Dict[str, str], Dict[str, Any], float], Tuple[int, Dict[str, str], str]]


def _open_url_with_optional_proxy(
    req: urllib.request.Request,
    timeout: float,
    proxy_url: str = "",
) -> Tuple[int, Dict[str, str], str]:
    try:
        if proxy_url:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            )
            ctx = opener.open(req, timeout=timeout)
        else:
            ctx = urllib.request.urlopen(req, timeout=timeout)
        with ctx as resp:
            status = int(resp.getcode() or 200)
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            body = resp.read().decode("utf-8", errors="replace")
            return status, resp_headers, body
    except urllib.error.HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in (exc.headers.items() if exc.headers else [])}
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        return int(exc.code), resp_headers, err_body


def _default_http_post(
    url: str,
    headers: Dict[str, str],
    payload: Dict[str, Any],
    timeout: float = 35.0,
) -> Tuple[int, Dict[str, str], str]:
    """Perform a standard-library HTTPS JSON POST and return `(status_code, headers, body_text)`."""
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json; charset=utf-8", **headers}
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    explicit_proxy = (
        os.environ.get("GEMINI_PROXY_URL")
        or os.environ.get("LLM_PROXY_URL")
        or ""
    ).strip()
    status, resp_headers, body = _open_url_with_optional_proxy(req, timeout, explicit_proxy)
    if (
        status == 400
        and not explicit_proxy
        and "location is not supported" in body.lower()
    ):
        fallback_proxy = os.environ.get("FB_PROXY_URL", "").strip()
        if fallback_proxy:
            req_retry = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
            return _open_url_with_optional_proxy(req_retry, timeout, fallback_proxy)
    return status, resp_headers, body


def _strip_json_fences(raw_text: str) -> str:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


class GeminiKeyPool:
    """Round-robin pool of API keys with per-(key, model) rate-limit cooldowns and global invalid-key cooldowns."""

    def __init__(
        self,
        keys: Optional[Sequence[str]] = None,
        clock: Callable[[], float] = time.monotonic,
        env_prefix: str = "GEMINI_API_KEY",
    ) -> None:
        self.keys: List[str] = []
        self._index: int = 0
        self._cooldown_until: Dict[str, float] = {}
        self._model_cooldown_until: Dict[Tuple[str, str], float] = {}
        self._clock = clock
        self._env_prefix = env_prefix
        if keys is not None:
            self.add_keys(keys)
        else:
            self.load_from_env()

    def add_keys(self, raw: Any) -> None:
        if isinstance(raw, (list, tuple, set)):
            for item in raw:
                self.add_keys(item)
        elif isinstance(raw, str) and raw.strip():
            for part in re.split(r"[,\s;]+", raw.strip()):
                clean = part.strip().strip("'\"")
                if clean and clean not in self.keys:
                    self.keys.append(clean)

    def load_from_env(self) -> None:
        prefix = self._env_prefix
        for idx in range(1, 11):
            self.add_keys(os.environ.get(f"{prefix}_{idx}"))
        self.add_keys(os.environ.get(f"{prefix}S"))
        self.add_keys(os.environ.get(prefix))

    @property
    def has_keys(self) -> bool:
        return len(self.keys) > 0

    def next_available_key(self, model: Optional[str] = None) -> Optional[str]:
        if not self.keys:
            return None
        now = self._clock()
        n = len(self.keys)
        for offset in range(n):
            idx = (self._index + offset) % n
            key = self.keys[idx]
            if self._cooldown_until.get(key, 0.0) > now:
                continue
            if model and self._model_cooldown_until.get((key, model), 0.0) > now:
                continue
            self._index = (idx + 1) % n
            return key
        return None

    def mark_rate_limited(
        self,
        key: str,
        retry_after_seconds: float = 60.0,
        model: Optional[str] = None,
    ) -> None:
        until = self._clock() + max(1.0, retry_after_seconds)
        if model:
            self._model_cooldown_until[(key, model)] = until
        else:
            self._cooldown_until[key] = until

    def mark_invalid(self, key: str, cooldown_seconds: float = 86400.0) -> None:
        self._cooldown_until[key] = self._clock() + max(60.0, cooldown_seconds)


class DirectLLMExtractor:
    """Batch-capable Direct REST extractor (Custom OpenAI -> Vertex Tuned -> Gemini -> Groq -> Heuristic)."""

    def __init__(
        self,
        key_pool: Optional[GeminiKeyPool] = None,
        gemini_model: Optional[str] = None,
        groq_api_key: Optional[str] = None,
        groq_key_pool: Optional[GeminiKeyPool] = None,
        groq_model: Optional[str] = None,
        custom_llm_url: Optional[str] = None,
        custom_llm_model: Optional[str] = None,
        vertex_tuned_endpoint: Optional[str] = None,
        vertex_token_provider: Optional[Callable[[], Optional[str]]] = None,
        batch_size: Optional[int] = None,
        timeout_seconds: float = 50.0,
        http_post: Optional[HttpPostCallable] = None,
    ) -> None:
        self.key_pool = key_pool if key_pool is not None else GeminiKeyPool()
        self.gemini_model = (
            gemini_model
            or os.environ.get("GEMINI_MODEL", "").strip()
            or DEFAULT_GEMINI_MODEL
        )
        if groq_key_pool is not None:
            self.groq_key_pool = groq_key_pool
        elif groq_api_key is not None:
            self.groq_key_pool = GeminiKeyPool(keys=[groq_api_key] if groq_api_key.strip() else [])
        else:
            self.groq_key_pool = GeminiKeyPool(env_prefix="GROQ_API_KEY")
        self.groq_api_key = self.groq_key_pool.keys[0] if self.groq_key_pool.keys else ""
        self.groq_model = (
            groq_model
            or os.environ.get("GROQ_MODEL", "").strip()
            or DEFAULT_GROQ_MODEL
        )
        self.custom_llm_url = (
            custom_llm_url
            if custom_llm_url is not None
            else os.environ.get("CUSTOM_LLM_URL", "").strip()
        )
        self.custom_llm_model = (
            custom_llm_model
            or os.environ.get("CUSTOM_LLM_MODEL", "").strip()
            or DEFAULT_CUSTOM_LLM_MODEL
        )
        if vertex_tuned_endpoint is not None:
            self.vertex_tuned_endpoint = vertex_tuned_endpoint.strip()
        else:
            env_vertex = os.environ.get("VERTEX_TUNED_ENDPOINT", "").strip()
            if not env_vertex:
                env_tuned = os.environ.get("GEMINI_TUNED_MODEL", "").strip()
                if VERTEX_ENDPOINT_RE.match(env_tuned):
                    env_vertex = env_tuned
            self.vertex_tuned_endpoint = env_vertex
        self._vertex_token_provider: Callable[[], Optional[str]] = (
            vertex_token_provider or _default_vertex_access_token
        )
        self._vertex_disabled: bool = False
        self._unavailable_models: set[str] = set()
        env_batch = os.environ.get("GEMINI_BATCH_SIZE", "").strip()
        self.batch_size = max(
            1,
            batch_size if batch_size is not None else (int(env_batch) if env_batch.isdigit() else DEFAULT_BATCH_SIZE),
        )
        self.timeout_seconds = timeout_seconds
        self._http_post: HttpPostCallable = http_post or _default_http_post

    def extract_batch(self, items: Sequence[RawIngestionItem]) -> List[ExtractedEventDraft]:
        """Extract `1..N` candidate items in chunks of `self.batch_size`."""
        if not items:
            return []
        all_drafts: List[ExtractedEventDraft] = []
        for start in range(0, len(items), self.batch_size):
            chunk = items[start : start + self.batch_size]
            all_drafts.extend(self._extract_chunk(chunk))
        return all_drafts

    def _extract_chunk(self, chunk: Sequence[RawIngestionItem]) -> List[ExtractedEventDraft]:
        user_prompt = build_batch_prompt(chunk)

        # 0. Optional Custom OpenAI-compatible tunnel/local endpoint (CUSTOM_LLM_URL)
        if self.custom_llm_url:
            custom_rows = self._try_custom_llm(user_prompt)
            if custom_rows is not None:
                return self._align_and_sanitize(chunk, custom_rows, method="groq")

        # 1. Optional Vertex AI Tuned Gemini Endpoint (VERTEX_TUNED_ENDPOINT)
        if self.vertex_tuned_endpoint and not self._vertex_disabled:
            vertex_rows = self._try_vertex(user_prompt)
            if vertex_rows is not None:
                return self._align_and_sanitize(chunk, vertex_rows, method="gemini")

        # 2. Primary: Direct Gemini REST API with server-side `responseSchema`
        parsed_rows = self._try_gemini(user_prompt)
        if parsed_rows is not None:
            return self._align_and_sanitize(chunk, parsed_rows, method="gemini")

        # 3. Secondary: Direct Groq OpenAI-compatible REST API
        groq_rows = self._try_groq(user_prompt)
        if groq_rows is not None:
            return self._align_and_sanitize(chunk, groq_rows, method="groq")

        # 4. Offline / All-cloud-down deterministic fallback
        return [heuristic_extract_item(item) for item in chunk]

    def _try_vertex(self, user_prompt: str) -> Optional[List[Dict[str, Any]]]:
        resolved = build_vertex_endpoint_url(self.vertex_tuned_endpoint)
        if not resolved:
            logger.warning("Invalid VERTEX_TUNED_ENDPOINT format: %s", self.vertex_tuned_endpoint)
            self._vertex_disabled = True
            return None

        url, project_id = resolved
        token = self._vertex_token_provider()
        if not token:
            return None

        headers: Dict[str, str] = {"Authorization": f"Bearer {token}"}
        if project_id:
            headers["x-goog-user-project"] = project_id

        payload: Dict[str, Any] = {
            "systemInstruction": {"role": "system", "parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_BATCH_RESPONSE_SCHEMA,
            },
        }

        try:
            status, _, body = self._http_post(url, headers, payload, self.timeout_seconds)
        except Exception as exc:
            logger.warning("Vertex AI network error on %s: %s", self.vertex_tuned_endpoint, exc)
            return None

        if status == 200:
            rows = self._parse_gemini_response(body)
            if rows is not None:
                return rows
            logger.warning("Vertex AI returned non-list JSON on %s", self.vertex_tuned_endpoint)
            return None

        if status == 404:
            logger.warning("Vertex AI endpoint not found (404): %s", self.vertex_tuned_endpoint)
            self._vertex_disabled = True
            return None

        logger.warning(
            "Vertex AI HTTP %s on %s: %s",
            status,
            self.vertex_tuned_endpoint,
            body[:200],
        )
        return None

    def _candidate_gemini_models(self) -> List[str]:
        models: List[str] = []
        tuned = os.environ.get("GEMINI_TUNED_MODEL", "").strip()
        if VERTEX_ENDPOINT_RE.match(tuned):
            tuned = ""
        for m in (tuned, self.gemini_model, *FALLBACK_GEMINI_MODELS):
            if m and m not in models and m not in self._unavailable_models:
                models.append(m)
        return models

    def _try_gemini(self, user_prompt: str) -> Optional[List[Dict[str, Any]]]:
        if not self.key_pool.has_keys:
            return None

        payload: Dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": GEMINI_BATCH_RESPONSE_SCHEMA,
            },
        }

        for model in self._candidate_gemini_models():
            # Try up to the number of configured keys per model
            max_attempts = max(1, len(self.key_pool.keys))
            for _ in range(max_attempts):
                key = self.key_pool.next_available_key(model=model)
                if not key:
                    break
                if model.startswith("tunedModels/"):
                    url = f"{GEMINI_V1BETA_BASE}/{model}:generateContent"
                else:
                    url = f"{GEMINI_API_BASE}/{model}:generateContent"
                headers = {"x-goog-api-key": key}
                try:
                    status, resp_headers, body = self._http_post(
                        url, headers, payload, self.timeout_seconds
                    )
                except Exception as exc:
                    logger.warning("Gemini network error on model=%s: %s", model, exc)
                    continue

                if status == 200:
                    rows = self._parse_gemini_response(body)
                    if rows is not None:
                        return rows
                    logger.warning("Gemini returned non-list JSON on model=%s", model)
                    break

                if status == 429:
                    retry_hdr = resp_headers.get("retry-after", "")
                    wait_s = float(retry_hdr) if retry_hdr.isdigit() else 60.0
                    self.key_pool.mark_rate_limited(key, wait_s, model=model)
                    continue

                if status in (401, 403):
                    self.key_pool.mark_invalid(key)
                    continue

                if status == 404:
                    # Model name unavailable; cache and move to next candidate model
                    self._unavailable_models.add(model)
                    break

                if status in (500, 502, 503, 504):
                    logger.warning("Gemini transient HTTP %s on model=%s: %s", status, model, body[:200])
                    continue

                logger.warning("Gemini HTTP %s on model=%s: %s", status, model, body[:200])
                break

        return None

    @staticmethod
    def _parse_gemini_response(body: str) -> Optional[List[Dict[str, Any]]]:
        try:
            envelope = json.loads(body)
            candidates = envelope.get("candidates") or []
            if not candidates:
                return None
            parts = ((candidates[0].get("content") or {}).get("parts")) or []
            if not parts:
                return None
            ordered_parts = [p for p in parts if isinstance(p, dict) and not p.get("thought")] + [
                p for p in reversed(parts) if isinstance(p, dict) and p.get("thought")
            ]
            for part in ordered_parts:
                raw_json = _strip_json_fences(str(part.get("text") or ""))
                if not raw_json:
                    continue
                try:
                    parsed = json.loads(raw_json)
                except Exception:
                    continue
                if isinstance(parsed, list):
                    return [x for x in parsed if isinstance(x, dict)]
                if isinstance(parsed, dict) and isinstance(parsed.get("items"), list):
                    return [x for x in parsed["items"] if isinstance(x, dict)]
        except Exception:
            return None
        return None

    def _try_openai_compatible(
        self,
        endpoint_url: str,
        model: str,
        user_prompt: str,
        api_key: Optional[str] = None,
    ) -> Tuple[int, Dict[str, str], Optional[List[Dict[str, Any]]]]:
        compat_prompt = (
            user_prompt
            + '\n\nTrả về JSON object dạng {"items": [ ... ]} chứa mảng kết quả cho từng `source_id`.'
        )
        payload: Dict[str, Any] = {
            "model": model,
            "temperature": 0.1,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM_INSTRUCTION},
                {"role": "user", "content": compat_prompt},
            ],
        }
        headers: Dict[str, str] = {"User-Agent": "No-Le-DRL-Extractor/2.0"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        status, resp_headers, body = self._http_post(endpoint_url, headers, payload, self.timeout_seconds)
        if status != 200:
            logger.warning("OpenAI-compat (%s) HTTP %s: %s", endpoint_url, status, body[:200])
            return status, resp_headers, None

        envelope = json.loads(body)
        content = (((envelope.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
        parsed = json.loads(_strip_json_fences(content))
        if isinstance(parsed, list):
            return 200, resp_headers, [x for x in parsed if isinstance(x, dict)]
        if isinstance(parsed, dict):
            for key in ("items", "events", "results", "data"):
                if isinstance(parsed.get(key), list):
                    return 200, resp_headers, [x for x in parsed[key] if isinstance(x, dict)]
        return 200, resp_headers, None

    def _try_custom_llm(self, user_prompt: str) -> Optional[List[Dict[str, Any]]]:
        if not self.custom_llm_url:
            return None
        custom_key = os.environ.get("CUSTOM_LLM_API_KEY", "").strip() or None
        try:
            _, _, rows = self._try_openai_compatible(
                self.custom_llm_url,
                self.custom_llm_model,
                user_prompt,
                api_key=custom_key,
            )
            return rows
        except Exception as exc:
            logger.warning("Custom LLM extraction failed (%s): %s", self.custom_llm_url, exc)
            return None

    def _try_groq(self, user_prompt: str) -> Optional[List[Dict[str, Any]]]:
        if not self.groq_key_pool.has_keys:
            return None

        max_attempts = max(1, len(self.groq_key_pool.keys))
        for _ in range(max_attempts):
            gkey = self.groq_key_pool.next_available_key(model=self.groq_model)
            if not gkey:
                break
            try:
                status, resp_headers, rows = self._try_openai_compatible(
                    GROQ_CHAT_URL,
                    self.groq_model,
                    user_prompt,
                    api_key=gkey,
                )
                if rows is not None:
                    return rows
                if status == 429:
                    retry_hdr = resp_headers.get("retry-after", "")
                    wait_s = float(retry_hdr) if retry_hdr.isdigit() else 60.0
                    self.groq_key_pool.mark_rate_limited(gkey, wait_s, model=self.groq_model)
                    continue
                if status in (401, 403):
                    self.groq_key_pool.mark_invalid(gkey)
                    continue
                if status in (500, 502, 503, 504):
                    continue
                break
            except Exception as exc:
                logger.warning("Groq extraction failed: %s", exc)
                continue
        return None

    @staticmethod
    def _align_and_sanitize(
        chunk: Sequence[RawIngestionItem],
        rows: Sequence[Mapping[str, Any]],
        method: str,
    ) -> List[ExtractedEventDraft]:
        by_id: Dict[str, Mapping[str, Any]] = {}
        for row in rows:
            sid = str(row.get("source_id") or "").strip()
            if sid and sid not in by_id:
                by_id[sid] = row

        drafts: List[ExtractedEventDraft] = []
        for idx, item in enumerate(chunk):
            matched = by_id.get(item.source_id)
            if matched is None and idx < len(rows) and len(rows) == len(chunk):
                matched = rows[idx]
            if matched is not None:
                drafts.append(
                    sanitize_and_enrich_draft(
                        matched,
                        item=item,
                        method="gemini" if method == "gemini" else "groq",
                    )
                )
            else:
                drafts.append(heuristic_extract_item(item))
        return drafts
