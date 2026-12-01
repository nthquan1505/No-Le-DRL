r"""Optional Layer 3 Text Smoother with Token Masking, Guardrails & LRU Cache (P8 EXPLAIN v3.1).

Implements §5.4 of ``docs/p8_explain_design.md``:
- Default ``enabled = False`` -> 0 LLM calls at runtime; returns Layer 1 text untouched.
- Abstract ``TextSmootherProvider`` protocol (supports ``"local_small"`` or ``"api_small"``).
- Bidirectional token masking: entities/titles -> ``<T1>``, ``<T2>``, ...;
  numeric facts/dates/counts -> ``<N1>``, ``<N2>``, ...
- 4-rule post-generation guardrail:
  1. 100% token preservation (exact multiset match of ``<T*>`` / ``<N*>`` tokens).
  2. Zero digits ``0-9`` anywhere in output before token restoration.
  3. No new entities (no new DRL codes ``C1..C5`` / ``\d+\.\d+``, no new quoted strings,
     no new ALL-CAPS acronyms, no new proper-noun / capitalized phrases).
  4. Non-empty restored output with length ``<= max_length`` (default ``240``).
- Thread-safe LRU cache keyed by ``sha1(reason_codes + formatted_facts + template_version + model_id)``.
- Strict wall-clock ``timeout_ms`` enforcement and automatic fallback to Layer 1 on any
  violation, timeout, or provider error.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Protocol, Sequence, Set, Tuple, runtime_checkable

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_MS: int = 1500
DEFAULT_MAX_LENGTH: int = 240
DEFAULT_CACHE_MAX_ENTRIES: int = 512

ENTITY_FACT_KEYS: Tuple[str, ...] = (
    "similar_title",
    "criterion_name",
    "chip_label",
    "example_title",
    "group_id",
)

NUMERIC_FACT_KEYS: Tuple[str, ...] = (
    "points",
    "gap",
    "travel",
    "slack",
    "days",
    "deadline_date",
    "penalty_pts",
    "cap_left",
    "pct_a",
    "pct_b",
    "from_pct",
    "to_pct",
    "n",
)

_TOKEN_RE = re.compile(r"<[TN]\d+>")
_ANY_ANGLE_TOKEN_RE = re.compile(r"<[^>]*>")
_UNCLOSED_TOKEN_RE = re.compile(r"<[TN]")
_DIGIT_RE = re.compile(r"\d")
_DRL_GROUP_CODE_RE = re.compile(r"(?<!\w)C[1-5](?!\w)")
_DRL_ITEM_CODE_RE = re.compile(r"(?<!\w)\d+\.\d+(?!\w)")
_FALLBACK_NUMBER_RE = re.compile(r"\d{1,2}/\d{1,2}/\d{2,4}|\d+(?:\.\d+)?")
_QUOTED_SPAN_RE = re.compile(r'"([^"]+)"|“([^”]+)”|‘([^’]+)’')
_WORD_RE = re.compile(r"[^\W\d_]+(?:['’-][^\W\d_]+)*", re.UNICODE)
_SENTENCE_SPLIT_RE = re.compile(r'[.!?:;—–(\["“]+')


@runtime_checkable
class TextSmootherProvider(Protocol):
    """Abstract lightweight smoothing provider (local small model or small API)."""

    model_id: str

    def smooth(self, masked_text: str, *, timeout_ms: int) -> str:
        """Rewrite *masked_text* smoothly while preserving all ``<T*>`` / ``<N*>`` tokens."""
        ...


@dataclass(frozen=True)
class SmoothConfig:
    """Runtime configuration for Layer 3 ``explain.smooth`` (§6)."""

    enabled: bool = False
    provider: Optional[str] = None
    model_id: Optional[str] = None
    timeout_ms: int = DEFAULT_TIMEOUT_MS
    max_length: int = DEFAULT_MAX_LENGTH
    cache_max_entries: int = DEFAULT_CACHE_MAX_ENTRIES

    @classmethod
    def from_dict(cls, data: Optional[Mapping[str, Any]]) -> "SmoothConfig":
        if not isinstance(data, Mapping):
            return cls()
        return cls(
            enabled=bool(data.get("enabled", False)),
            provider=(str(data["provider"]) if data.get("provider") is not None else None),
            model_id=(str(data["model_id"]) if data.get("model_id") is not None else None),
            timeout_ms=max(1, int(data.get("timeout_ms", DEFAULT_TIMEOUT_MS))),
            max_length=max(1, int(data.get("max_length", DEFAULT_MAX_LENGTH))),
            cache_max_entries=max(0, int(data.get("cache_max_entries", DEFAULT_CACHE_MAX_ENTRIES))),
        )


@dataclass(frozen=True)
class SmoothResult:
    """Outcome of a Layer 3 smoothing attempt."""

    text: str
    smoothed: bool
    from_cache: bool = False
    rejection_reason: Optional[str] = None
    token_map: Dict[str, str] = field(default_factory=dict)


# -----------------------------------------------------------------------------
# Token Masking & Restoration (§5.4a)
# -----------------------------------------------------------------------------


def _overlaps(start: int, end: int, occupied: Sequence[Tuple[int, int]]) -> bool:
    for o_start, o_end in occupied:
        if start < o_end and o_start < end:
            return True
    return False


def _collect_fact_values(
    formatted_facts: Mapping[str, Any],
) -> Tuple[List[str], List[str]]:
    """Split *formatted_facts* into deduplicated entity values and numeric values."""
    entity_seen: Set[str] = set()
    numeric_seen: Set[str] = set()
    entities: List[str] = []
    numerics: List[str] = []

    for key, raw_val in formatted_facts.items():
        if raw_val is None:
            continue
        val = str(raw_val).strip()
        if not val:
            continue

        is_entity = key in ENTITY_FACT_KEYS or key.endswith(
            ("_title", "_label", "_name", "_id")
        )
        is_numeric = key in NUMERIC_FACT_KEYS or key.startswith("pct_")

        if is_entity and not is_numeric:
            if val not in entity_seen:
                entity_seen.add(val)
                entities.append(val)
        elif is_numeric:
            if val not in numeric_seen:
                numeric_seen.add(val)
                numerics.append(val)
        elif _DIGIT_RE.search(val):
            if val not in numeric_seen:
                numeric_seen.add(val)
                numerics.append(val)

    # Match longer values first so substrings don't clobber longer titles/dates.
    entities.sort(key=lambda s: (-len(s), s))
    numerics.sort(key=lambda s: (-len(s), s))
    return entities, numerics


def mask_text(
    rendered_text: str,
    formatted_facts: Mapping[str, Any],
) -> Tuple[str, Dict[str, str]]:
    """Mask entity and numeric facts in *rendered_text* with ``<T1>`` / ``<N1>`` tokens.

    Returns ``(masked_text, token_map)`` where ``token_map`` maps each token
    back to its exact original substring.
    """
    entities, numerics = _collect_fact_values(formatted_facts)

    # Each recorded span is (start, end, kind, original_value) where kind in {"T", "N"}.
    spans: List[Tuple[int, int, str, str]] = []
    occupied: List[Tuple[int, int]] = []

    # 1. Mask entity values first (e.g. similar_title, chip_label, criterion_name, group_id)
    for val in entities:
        escaped = re.escape(val)
        if len(val) <= 4 and val.isalnum():
            pattern = re.compile(rf"(?<!\w){escaped}(?!\w)")
        else:
            pattern = re.compile(escaped)
        for match in pattern.finditer(rendered_text):
            start, end = match.span()
            if not _overlaps(start, end, occupied):
                spans.append((start, end, "T", match.group(0)))
                occupied.append((start, end))

    # 2. Mask numeric fact values (boundary-safe so "3" never matches inside "30" or "3.5")
    for val in numerics:
        escaped = re.escape(val)
        if re.fullmatch(r"\d+", val):
            pattern = re.compile(rf"(?<![\d.]){escaped}(?!(?:\.\d)|\d)")
        else:
            pattern = re.compile(rf"(?<!\d){escaped}(?!\d)")
        for match in pattern.finditer(rendered_text):
            start, end = match.span()
            if not _overlaps(start, end, occupied):
                spans.append((start, end, "N", match.group(0)))
                occupied.append((start, end))

    # 3. Safety pass: mask any remaining bare dates or numbers in uncovered text
    for match in _FALLBACK_NUMBER_RE.finditer(rendered_text):
        start, end = match.span()
        if not _overlaps(start, end, occupied):
            spans.append((start, end, "N", match.group(0)))
            occupied.append((start, end))

    if not spans:
        return rendered_text, {}

    spans.sort(key=lambda item: item[0])

    t_idx = 0
    n_idx = 0
    token_map: Dict[str, str] = {}
    parts: List[str] = []
    cursor = 0

    for start, end, kind, orig_val in spans:
        parts.append(rendered_text[cursor:start])
        if kind == "T":
            t_idx += 1
            token = f"<T{t_idx}>"
        else:
            n_idx += 1
            token = f"<N{n_idx}>"
        token_map[token] = orig_val
        parts.append(token)
        cursor = end

    parts.append(rendered_text[cursor:])
    return "".join(parts), token_map


def restore_text(masked_text: str, token_map: Mapping[str, str]) -> str:
    """Restore ``<T*>`` and ``<N*>`` tokens in *masked_text* in a single pass."""
    if not token_map:
        return masked_text
    return _TOKEN_RE.sub(lambda m: token_map.get(m.group(0), m.group(0)), masked_text)


# -----------------------------------------------------------------------------
# Guardrail Helpers (§5.4a Step 4)
# -----------------------------------------------------------------------------


def _extract_quoted_non_token_phrases(text: str) -> List[str]:
    phrases: List[str] = []
    for match in _QUOTED_SPAN_RE.finditer(text):
        inner = next((g for g in match.groups() if g is not None), "")
        cleaned = _TOKEN_RE.sub("", inner).strip()
        if cleaned:
            phrases.append(cleaned)
    return phrases


def _is_capitalized_word(word: str) -> bool:
    return bool(word) and word[0].isupper()


def _is_all_caps_acronym(word: str) -> bool:
    letters = [ch for ch in word if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters)


def _extract_all_caps_acronyms(text: str) -> Set[str]:
    return {w for w in _WORD_RE.findall(text) if _is_all_caps_acronym(w)}


def _extract_consecutive_capitalized_phrases(text: str) -> List[str]:
    """Find contiguous runs of >= 2 capitalized words within each sentence segment."""
    phrases: List[str] = []
    for seg in _SENTENCE_SPLIT_RE.split(text):
        words = _WORD_RE.findall(seg)
        run: List[str] = []
        for word in words:
            if _is_capitalized_word(word):
                run.append(word)
            else:
                if len(run) >= 2:
                    phrases.append(" ".join(run))
                run = []
        if len(run) >= 2:
            phrases.append(" ".join(run))
    return phrases


def _extract_mid_sentence_capitalized_words(text: str) -> List[str]:
    """Find capitalized words appearing after the first word of a sentence segment."""
    found: List[str] = []
    for seg in _SENTENCE_SPLIT_RE.split(text):
        words = _WORD_RE.findall(seg)
        for word in words[1:]:
            if _is_capitalized_word(word):
                found.append(word)
    return found


def _has_new_entity(
    *,
    stripped_input: str,
    stripped_output: str,
    masked_output: str,
    original_text: str,
    token_map: Mapping[str, str],
) -> bool:
    """Rule 3 guardrail: detect hallucinated DRL codes, quotes, acronyms, or proper nouns."""
    # 3a. Hallucinated DRL group (C1..C5) or rubric item (\d+.\d+) codes outside tokens
    if _DRL_GROUP_CODE_RE.search(stripped_output) or _DRL_ITEM_CODE_RE.search(stripped_output):
        return True

    allowed_values = set(token_map.values())

    # 3b. New quoted strings not present in original text or token_map
    for phrase in _extract_quoted_non_token_phrases(masked_output):
        if phrase not in stripped_input and phrase not in original_text and phrase not in allowed_values:
            return True

    # 3c. New ALL-CAPS acronyms (>= 2 uppercase letters, e.g. HCMUS, CTF, AI)
    allowed_acronyms = _extract_all_caps_acronyms(stripped_input)
    for acr in _extract_all_caps_acronyms(stripped_output):
        if acr not in allowed_acronyms:
            return True

    # 3d. New consecutive capitalized phrases (>= 2 capitalized words, e.g. "Khoa Công Nghệ")
    for phrase in _extract_consecutive_capitalized_phrases(stripped_output):
        if phrase not in stripped_input:
            return True

    # 3e. New mid-sentence capitalized words (proper nouns like "Google", "Linh")
    allowed_cap_words = {w for w in _WORD_RE.findall(stripped_input) if _is_capitalized_word(w)}
    for word in _extract_mid_sentence_capitalized_words(stripped_output):
        if word not in allowed_cap_words:
            return True

    return False


def validate_smoothed_output(
    *,
    original_text: str,
    masked_input: str,
    masked_output: Any,
    token_map: Mapping[str, str],
    max_length: int = DEFAULT_MAX_LENGTH,
) -> Tuple[Optional[str], Optional[str]]:
    """Run the 4-rule post-generation guardrail (§5.4a).

    Returns ``(restored_text, None)`` when valid, or ``(None, rejection_reason)`` on failure.
    """
    if not isinstance(masked_output, str) or not masked_output.strip():
        return None, "empty_output"

    # Rule 1: 100% token preservation (exact multiset match; no unknown/malformed angle tokens)
    input_angle_tokens = _ANY_ANGLE_TOKEN_RE.findall(masked_input)
    output_angle_tokens = _ANY_ANGLE_TOKEN_RE.findall(masked_output)
    if Counter(output_angle_tokens) != Counter(input_angle_tokens):
        return None, "token_mismatch"

    output_tokens = _TOKEN_RE.findall(masked_output)
    input_tokens = _TOKEN_RE.findall(masked_input)
    if Counter(output_tokens) != Counter(input_tokens):
        return None, "token_mismatch"
    if any(tok not in token_map for tok in output_tokens):
        return None, "token_mismatch"

    stripped_input = _TOKEN_RE.sub(" ", masked_input)
    stripped_output = _TOKEN_RE.sub(" ", masked_output)
    if _UNCLOSED_TOKEN_RE.search(stripped_output):
        return None, "token_mismatch"

    # Rule 3a (DRL group/item codes checked before generic digit so "C4" reports new_entity)
    if _DRL_GROUP_CODE_RE.search(stripped_output) or _DRL_ITEM_CODE_RE.search(stripped_output):
        return None, "new_entity"

    # Rule 2: Zero digits 0-9 anywhere outside valid tokens before restore
    if _DIGIT_RE.search(stripped_output):
        return None, "unexpected_digit"

    # Rule 3 (full): No new quoted strings, acronyms, or capitalized entity phrases
    if _has_new_entity(
        stripped_input=stripped_input,
        stripped_output=stripped_output,
        masked_output=masked_output,
        original_text=original_text,
        token_map=token_map,
    ):
        return None, "new_entity"

    # Rule 4: Restore tokens and check non-empty & <= max_length
    restored = restore_text(masked_output, token_map).strip()
    if not restored:
        return None, "empty_output"
    if len(restored) > max_length:
        return None, "too_long"

    return restored, None


# -----------------------------------------------------------------------------
# Cache Key & Timeout Execution (§5.4a Step 5)
# -----------------------------------------------------------------------------


def build_cache_key(
    *,
    reason_codes: Sequence[str],
    formatted_facts: Mapping[str, Any],
    template_version: str,
    model_id: str,
) -> str:
    """Compute SHA-1 cache key from ``(reason_codes, formatted_facts, template_version, model_id)``."""
    payload = {
        "reason_codes": [str(c) for c in reason_codes],
        "facts": {str(k): str(v) for k, v in sorted(formatted_facts.items()) if v is not None},
        "template_version": str(template_version),
        "model_id": str(model_id),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha1(raw).hexdigest()


def _call_provider_with_timeout(
    provider: TextSmootherProvider,
    masked_text: str,
    timeout_ms: int,
) -> Tuple[Optional[str], Optional[str]]:
    """Invoke ``provider.smooth`` enforcing a hard wall-clock ``timeout_ms``."""
    box: Dict[str, Any] = {}
    done = threading.Event()

    def _run() -> None:
        try:
            box["value"] = provider.smooth(masked_text, timeout_ms=timeout_ms)
        except TimeoutError as exc:
            box["timeout"] = exc
        except Exception as exc:  # pragma: no cover - verified via unit tests
            box["error"] = exc
        finally:
            done.set()

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()

    if not done.wait(timeout=max(timeout_ms, 1) / 1000.0):
        return None, "timeout"
    if "timeout" in box:
        return None, "timeout"
    if "error" in box:
        logger.warning("ExplainSmoother provider error: %s", box["error"])
        return None, "provider_error"
    return box.get("value"), None


class ExplainSmoother:
    """Optional Layer 3 smoother for Tier 2 ``summary_text`` with masking, guardrails & LRU cache."""

    def __init__(
        self,
        config: Optional[SmoothConfig | Mapping[str, Any]] = None,
        provider: Optional[TextSmootherProvider] = None,
    ) -> None:
        if isinstance(config, SmoothConfig):
            self.config = config
        else:
            self.config = SmoothConfig.from_dict(config)
        self.provider = provider
        self._cache: "OrderedDict[str, str]" = OrderedDict()
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.config.enabled)

    @property
    def cache_size(self) -> int:
        with self._lock:
            return len(self._cache)

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def _cache_get(self, key: str) -> Optional[str]:
        if self.config.cache_max_entries <= 0:
            return None
        with self._lock:
            value = self._cache.get(key)
            if value is not None:
                self._cache.move_to_end(key)
            return value

    def _cache_put(self, key: str, value: str) -> None:
        if self.config.cache_max_entries <= 0:
            return
        with self._lock:
            self._cache[key] = value
            self._cache.move_to_end(key)
            while len(self._cache) > self.config.cache_max_entries:
                self._cache.popitem(last=False)

    def smooth_summary(
        self,
        rendered_text: str,
        *,
        facts: Mapping[str, Any],
        reason_codes: Sequence[str],
        template_version: str,
    ) -> SmoothResult:
        """Optionally smooth Layer 1 *rendered_text*, always falling back safely on any issue."""
        if not self.config.enabled:
            return SmoothResult(
                text=rendered_text,
                smoothed=False,
                from_cache=False,
                rejection_reason="disabled",
            )

        if self.provider is None:
            logger.warning("ExplainSmoother enabled but no provider configured; falling back to Layer 1.")
            return SmoothResult(
                text=rendered_text,
                smoothed=False,
                from_cache=False,
                rejection_reason="no_provider",
            )

        model_id = str(getattr(self.provider, "model_id", None) or self.config.model_id or "unknown")
        cache_key = build_cache_key(
            reason_codes=reason_codes,
            formatted_facts=facts,
            template_version=template_version,
            model_id=model_id,
        )

        cached = self._cache_get(cache_key)
        if cached is not None:
            return SmoothResult(
                text=cached,
                smoothed=True,
                from_cache=True,
                rejection_reason=None,
            )

        masked_input, token_map = mask_text(rendered_text, facts)

        masked_output, call_error = _call_provider_with_timeout(
            self.provider,
            masked_input,
            self.config.timeout_ms,
        )
        if call_error is not None:
            logger.warning(
                "ExplainSmoother fallback (%s) for model_id=%s",
                call_error,
                model_id,
            )
            return SmoothResult(
                text=rendered_text,
                smoothed=False,
                from_cache=False,
                rejection_reason=call_error,
                token_map=token_map,
            )

        restored, rejection_reason = validate_smoothed_output(
            original_text=rendered_text,
            masked_input=masked_input,
            masked_output=masked_output,
            token_map=token_map,
            max_length=self.config.max_length,
        )
        if rejection_reason is not None or restored is None:
            logger.warning(
                "ExplainSmoother guardrail rejected output (%s) for model_id=%s",
                rejection_reason,
                model_id,
            )
            return SmoothResult(
                text=rendered_text,
                smoothed=False,
                from_cache=False,
                rejection_reason=rejection_reason,
                token_map=token_map,
            )

        self._cache_put(cache_key, restored)
        return SmoothResult(
            text=restored,
            smoothed=True,
            from_cache=False,
            rejection_reason=None,
            token_map=token_map,
        )

    def smooth_text(
        self,
        rendered_text: str,
        *,
        facts: Mapping[str, Any],
        reason_codes: Sequence[str],
        template_version: str,
    ) -> str:
        """Convenience wrapper returning only the final text (smoothed or Layer 1 fallback)."""
        return self.smooth_summary(
            rendered_text,
            facts=facts,
            reason_codes=reason_codes,
            template_version=template_version,
        ).text
