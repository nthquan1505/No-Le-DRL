# Extraction Pipeline Bugfix Report (`src/utility/extraction/`)

This report documents the four sequential bugfix passes applied across `prefilter.py`, `geocoder.py`, `heuristics.py` + `prompts.py`, and `deduplicator.py` in response to failures surfaced by `evaluation/regex_sanity/`, `evaluation/extraction_bench/`, and `evaluation/dedup_bench/`.

---

## Overall Verification (Before vs. After)

| Verification Suite | Before Fixes | After Fixes | Notes |
| :--- | :---: | :---: | :--- |
| **`tests/test_extraction.py`** (`unittest`) | 10/10 PASS | **10/10 PASS** (`0.014s`) | Existing lifecycle & unit contract preserved |
| **`eval_regex_sanity.py` Suites 1–4** (`1_prefilter`, `2_geocoder`, `3_heuristics`, `4_deduplicator`) | 23/38 PASS (15 FAIL) | **38/38 PASS (0 FAIL)** (`7.3 ms`) | `1_prefilter`: 13/13, `2_geocoder`: 12/12, `3_heuristics`: 10/10, `4_deduplicator`: 3/3 |
| **`eval_extraction_bench.py --smoke --mode heuristic`** | P=71.4%, F1=83.3%, FPR=66.7%, 4-Class=75.0% (6/8) | **P=100.0%, R=100.0%, F1=100.0%, FPR=0.0%, 4-Class=100.0% (8/8)** | `cs1_misgeocoded_to_cs2=0`, `false_AI_topic=0`, `reg_start_datetime=100.0%`, `reg_end_datetime=100.0%` (only `missing_vi_diacritics_in_desc=1` on English email `smoke_002` in offline heuristic mode) |
| **`eval_dedup_bench.py --smoke`** | 7/8 PASS (87.5%) | **8/8 PASS (100.0%)** (`5.7 ms`) | `seq_08_series_episode_12_no_collision` now creates distinct `event_id=3` |
| **`eval_regex_sanity.py` Suite 5** (`5_db_audit` on existing `drl_database.db`, 116 rows) | 1/7 PASS (6 FAIL) | 1/7 PASS (6 FAIL, unchanged read-only) | Expected: `drl_database.db` was **not** mutated or re-extracted; legacy rows retain historical anomalies until a fresh extraction run |

---

## 1. `src/utility/extraction/prefilter.py`

### Bug 1A — Honor-roll & congratulations posts bypassing pre-filter
- **What the bug was:** Congratulations / award announcement posts (e.g., *"Xin chúc mừng các bạn sinh viên xuất sắc đạt giải Nhất cuộc thi Olympic Tin học toàn quốc 2026"*) passed Stage 1 (`is_candidate=True`) because `cuộc thi` matched `STRONG_EVENT_SIGNAL_RE`, while `RECAP_OR_CONGRATS_RE` only matched narrow nouns (`thi sinh`, `doi thi`, `ca nhan`, `tap the`, `thanh cong`) and missed `đội tuyển`, `các bạn sinh viên`, and `xuất sắc đạt giải`.
- **Root cause:** `RECAP_OR_CONGRATS_RE` (line 94) lacked honor-roll phrases commonly posted after student competitions.
- **Chosen fix method:** Expanded `RECAP_OR_CONGRATS_RE` to include `(?:doi\s+tuyen|sinh\s+vien|hoc\s+sinh|nhung\s+guong\s+mat)` under `chuc mung (cac (ban)?)? ...` plus explicit prize-winner phrases (`xuat sac (?:dat|gianh) giai`, `dat giai (?:nhat|nhi|ba|khuyen khich|cao)`). Because this check sits behind `if m_recap and not has_active_cta:`, active open-registration contests that happen to mention past winners AND have a genuine registration CTA outside a footer still pass through.

### Bug 1B — Accented footer not stripped & `has_reg_url` leaking from copy-pasted footers
- **What the bug was:** Companion / behind-the-scenes posts carrying a divider and copy-pasted `"THÔNG TIN CUỘC THI:"` footer (including a `https://forms.gle/...` link in the footer) bypassed `BEHIND_SCENES_OR_COMPANION_RE` (`is_candidate=True`).
- **Root cause (two compounding bugs):**
  1. `FOOTER_SPLIT_RE` used ASCII regex `thong tin cuoc thi`, which was run directly on `combined.lower().replace("đ", "d")` **before** removing Vietnamese diacritics — so accented `"THÔNG TIN CUỘC THI"` never matched and the footer was never stripped at all.
  2. `has_reg_url` was evaluated on `combined` (which included the footer) rather than on the footer-stripped text (`raw_without_footer`), allowing footer URLs to override behind-the-scenes disqualification.
- **Chosen fix method:** Added `_strip_copy_pasted_footer(text)` using `FOOTER_DIVIDER_RE` (`\n\s*[_\-=~*]{5,}\s*\n`) + `FOOTER_HEADING_ASCII_RE` checked on `normalize_vi_ascii(tail)` to reliably detect and slice off the divider + footer regardless of Vietnamese diacritics, and changed `has_reg_url` to inspect `raw_without_footer` instead of `combined`.

---

## 2. `src/utility/extraction/geocoder.py`

### Bug 2A — HCMUS Cơ sở 1 (`227 Nguyễn Văn Cừ`) mis-geocoded to Cơ sở 2 (`Linh Trung`)
- **What the bug was:** Any location containing `"Cơ sở 227 Nguyễn Văn Cừ"` (including `"Hội trường I, Cơ sở 227 Nguyễn Văn Cừ, Quận 5"`) resolved to `10.875809,106.799178` (CS2 Linh Trung, Thủ Đức) instead of `10.762622,106.682172` (CS1 District 5). In historical `drl_database.db`, 14 rows exhibited this mismatch.
- **Root cause:** `SCHOOL_CAMPUS_COORDINATES[0]` (CS2) precedes CS1 in tuple iteration order and matched `cơ sở\s*0?2` without a word/digit boundary, so `"cơ sở 2"` matched the leading `"2"` of street number `"227"`.
- **Chosen fix method:** Added a negative digit lookahead `(?![\d])` to every `cơ sở\s*0?2` pattern (`cơ sở\s*0?2(?![\d])`) across HCMUS CS2, HCMUT CS2, USSH CS2, and the shorthand check inside `EventGeocoder.resolve()`.

### Bug 2B — Online fanpage livestream venues resolving to physical campus coordinates
- **What the bug was:** Online events with `is_online=True` and `location="Fanpage Nhà Văn hóa Sinh viên TP. Hồ Chí Minh"` (or `"Trực tuyến trên Fanpage Khoa CNTT - HCMUS"`) matched campus/landmark numbers or names instead of returning `None`.
- **Root cause:** Line 210 only skipped `is_online` when `location` lacked words like `đại học`/`trường`; `"Fanpage Khoa..."` or landmark names did not explicitly bail out before physical campus rules ran.
- **Chosen fix method:** Added `ONLINE_FANPAGE_PREFIX_RE` (`^(?:fanpage\b|(?:online|trực\s*tuyến|livestream)\s+(?:qua|tại|trên)\b)`) in `EventGeocoder.resolve()` to return `(None, "skipped_online_mode")` when `is_online=True` unless a physical room/hall/campus address (`hội trường`, `giảng đường`, `phòng`, `227 nguyễn văn cừ`, `cơ sở`) is present (for hybrid events).

### Bug 2C — Unconditional `", Thành phố Hồ Chí Minh"` suffix on out-of-province addresses
- **What the bug was:** Volunteering / field-trip venues outside HCMC (e.g., `"Trường THCS Phú Khánh, huyện Thạnh Phú, tỉnh Vĩnh Long"`, `"Biển Hồ Cốc, Xã Xuyên Mộc, Bà Rịa - Vũng Tàu"`) had `", Thành phố Hồ Chí Minh"` appended to the first geocoder query candidate.
- **Root cause:** `clean_address_candidates()` unconditionally formatted `f"{outside_paren}, Thành phố Hồ Chí Minh"` for every non-empty address.
- **Chosen fix method:** Added `OTHER_PROVINCE_RE` (matching `tỉnh <...>` and non-HCMC provinces/municipalities) and `ALREADY_HCMC_RE` inside `clean_address_candidates()`. If another province or explicit HCMC mention is already present, `outside_paren` is queued as-is without appending `", Thành phố Hồ Chí Minh"`.

---

## 3. `src/utility/extraction/heuristics.py` + `prompts.py`

### Bug 3A — Topic pollution (`"ai"` pronoun $\rightarrow$ `"AI"`, school name $\rightarrow$ `"khoa học"`, `"sinh viên"` $\rightarrow$ `"cộng đồng"`)
- **What the bug was:** Ordinary posts containing Vietnamese pronoun `"ai"` (*"Mọi người ai cũng có thể tham gia..."*) were tagged `topic=["AI"]` (13 rows in historical `drl_database.db`); every event at *"Trường ĐH Khoa học Tự nhiên"* received `"khoa học"`; and virtually every student post received `"cộng đồng"`.
- **Root cause:** `TOPIC_PATTERNS` ran `\b(?:ai|...)\b` with `re.I`, ran `\bkhoa học\b` without excluding `"Khoa học Tự nhiên"`, and listed `"sinh viên"` inside `"cộng đồng"`.
- **Chosen fix method:**
  - Changed `"AI"` pattern to `\bAI\b|(?i:\b(?:artificial intelligence|trí tuệ nhân tạo|machine learning|deep learning|llm|genai)\b)` so `"AI"` is case-sensitive while multi-word terms remain case-insensitive.
  - Changed `"khoa học"` pattern to `khoa\s+học(?!\s+tự\s+nhiên)` via negative lookahead.
  - Removed generic `"sinh viên"` from `"cộng đồng"` pattern (keeping `cộng đồng|clb|câu lạc bộ|ngày hội|giao lưu`).

### Bug 3B — Unclamped LLM topic/format vocabularies & schema omission
- **What the bug was:** Non-canonical tags from LLM output (e.g., `"văn hóa"`, `"ngoại khóa"`) passed straight through `infer_topics_and_formats()` into `drl_database.db` (6 rows in historical DB).
- **Root cause:** Neither `GEMINI_ITEM_SCHEMA` (`prompts.py`) nor `infer_topics_and_formats()` (`heuristics.py`) enforced `ALLOWED_TOPICS` / `ALLOWED_FORMATS`.
- **Chosen fix method:** Added `"enum": list(ALLOWED_TOPICS)` and `"enum": list(ALLOWED_FORMATS)` to `GEMINI_ITEM_SCHEMA` in `prompts.py` (server-side Gemini schema constraint) AND clamped/canonicalized all incoming `topic`/`format` strings via `_ALLOWED_TOPIC_MAP` and `_ALLOWED_FORMAT_MAP` inside `infer_topics_and_formats()` in `heuristics.py` (guarding Groq and offline modes as well).

### Bug 3C — Raw URLs leaking into `keywords`
- **What the bug was:** `extract_verbatim_keywords()` allowed full `http://`/`https://` URLs returned by the LLM (e.g., `https://forms.gle/...`) into `events.keywords` whenever that URL also appeared in the post body (19 rows in historical DB).
- **Root cause:** `extract_verbatim_keywords()` checked substring presence (`clean_kw.lower() in low_text`) without excluding URLs.
- **Chosen fix method:** Filtered out any `existing` keyword containing `http://`, `https://`, or matching `RAW_URL_RE`.

### Bug 3D — Cross-item `registration_url` leakage across LLM batch items
- **What the bug was:** In multi-item Gemini/Groq batches, the LLM occasionally copied a `registration_url` from item $B$ onto item $A$ (especially when item $A$ had QR-only registration or no link in text). `sanitize_and_enrich_draft()` trusted the LLM's URL verbatim as long as it wasn't a placeholder like `"free"`.
- **Root cause:** No grounding check verified whether the LLM-returned `registration_url` existed in that item's own text, and `SYSTEM_INSTRUCTION` did not explicitly forbid cross-item field copying.
- **Chosen fix method:** Added `_is_url_grounded_in_text(reg_url, full_text)` (checking raw substring match as well as unwrapped `l.facebook.com/l.php?u=...` URLs present in `full_text`). Ungrounded LLM URLs are discarded and re-derived via `find_registration_url_in_text(full_text, self_post_url=item.post_url)` (and poster QR fallback downstream in `pipeline.py`). Also added an explicit `STRICT BATCH ISOLATION` rule in `SYSTEM_INSTRUCTION` (`prompts.py`).

### Bug 3E — Missing `reg_start`/`reg_end` fallbacks & inverted `reg_end > event_start`
- **What the bug was:**
  1. When posts omitted explicit registration open/close timestamps (`reg_start_datetime=None` / `reg_end_datetime=None`), `events.reg_start_datetime` stayed `NULL` (or `reg_end_datetime` stayed `NULL` even when `event_start_datetime` was known).
  2. Inverted dates where `reg_end_datetime > event_start_datetime` (without an `event_end_datetime >= reg_end_datetime` multi-day window) slipped into `drl_database.db` (13 rows in historical DB).
- **Root cause:** `sanitize_and_enrich_draft()` only checked `ev_end < ev_start` and `reg_end < reg_start`, never `reg_end > ev_start`, and had no default fallback for `reg_start` (`published_at`) or `reg_end` (`event_start_datetime`).
- **Chosen fix method:**
  - Enforced chronological sanity: if `reg_end > ev_start` and not bounded by an ongoing `ev_end >= reg_end`, cleared `reg_end = None` (to prevent corrupt deadline state).
  - For `cls == "new_or_active_event"` only (so `event_update`/`event_cancellation` posts never clobber existing registration dates with update timestamps): backfilled missing `reg_start` with `item.published_at_iso` and missing `raw_reg_end` with `ev_start` when available, then re-checked `reg_end < reg_start`.

---

## 4. `src/utility/extraction/deduplicator.py`

### Bug 4 — Series episode collision (`SỐ [10]` vs `SỐ [12]`) & asymmetric `SequenceMatcher`
- **What the bug was:** Distinct episodes of an ongoing series — e.g., `'SERIES "BẢN ĐỒ VĂN HÓA" - SỐ [10]: QUẢNG NINH'` vs `'SERIES "BẢN ĐỒ VĂN HÓA" - SỐ [12]: CÀ MAU'` — scored `0.806 >= 0.78` in `compute_title_similarity()`, causing `find_matching_event()` to collapse Episode 12 into Episode 10 as a `"duplicate"` instead of creating a new event. Additionally, `difflib.SequenceMatcher(None, ca, cb).ratio()` can be slightly order-asymmetric depending on longest-contiguous-block selection.
- **Root cause:** `_canonical_title_for_match()` stripped punctuation, leaving `"10"` vs `"12"` as minor edit distance surrounded by identical shared tokens (`series ban do van hoa so`), easily crossing the `0.78` merge threshold when dates were missing or identical.
- **Chosen fix method:**
  1. Added `_extract_series_episodes()` (matching `\b(so|tap|phan|ky|chang|tuan|episode|ep|part|round|vong)\s*[\[\(#]?\s*(\d+)\s*[\]\)]?\b` after stripping `co so \d+` campus numbers) and made `compute_title_similarity()` return `0.0` immediately when both titles share an episode marker keyword (e.g., `so`) with differing numbers (`{10}` vs `{12}`).
  2. Symmetrized `SequenceMatcher` by averaging forward and reverse ratios: `0.5 * (SequenceMatcher(None, ca, cb).ratio() + SequenceMatcher(None, cb, ca).ratio())`.
