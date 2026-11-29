# `email_ingestion` — Design Review & Optimization Proposals

This document summarizes 7 concrete engineering improvements for the `email_ingestion` client module, covering HTML/QR data preservation, Unicode & word-boundary matching, content hashing, Microsoft Graph query parity, network latency, and per-user identification.

---

## 1. Preserve Hyperlinks (`<a href>`) & Poster Images (`<img src>`) in HTML Emails

* **Location:** [`privacy_filter.py` (`strip_html`)](../privacy_filter.py#L28-L38), [`run_ingestion.py` (`to_server_schema`)](../run_ingestion.py#L23-L34)
* **Problem:**
  1. `strip_html()` strips all HTML tags with `re.sub(r"<[^>]+>", " ", text)`. When a school email embeds a Google Form inside anchor text such as `<a href="https://forms.gle/xyz">Đăng ký tại đây</a>`, the URL is deleted and only `"Đăng ký tại đây"` reaches the server — preventing Gemini from extracting `registration_url`.
  2. `to_server_schema()` hardcodes `"media_urls": []`, so event poster images inside HTML emails are never forwarded to `scrape_server`'s OpenCV QR code scanner.
* **Options:**
  * *Option A — Send raw HTML to server:* Increases payload size and wastes LLM tokens on HTML boilerplate.
  * *Option B — Inline Link Preservation + Image URL Extraction (Recommended):*
    * Before stripping tags in `strip_html()`, rewrite `<a href="https://...">label</a>` to `label (https://...)` whenever the URL is not already present in `label`.
    * Extract `<img src="https://...">` URLs (excluding tiny 1x1 tracking pixels and `rsrc`/icon assets) into `media_urls` so `scrape_server` can decode poster QR codes.

---

## 2. Unicode NFC Normalization & Word-Boundary Keyword Matching

* **Location:** [`privacy_filter.py` (`find_matched_keywords`)](../privacy_filter.py#L71-L76)
* **Problem:**
  1. **Raw substring checks (`kw.lower() in lowered`):** Short exclusions like `"otp"` in `excluded_keywords` match inside unrelated words or URLs (e.g., `https://iotplatform.com`, `matplotlib`, `noteworthy`), causing valid event emails to be silently dropped with `excluded_private_keyword:otp`.
  2. **Unicode NFC vs. NFD mismatch:** macOS and some mail clients encode Vietnamese diacritics in **NFD** (decomposed: `e` + combining marks), whereas `filter_config.json` is stored in **NFC** (precomposed: `ệ`). In Python, `"điểm rèn luyện" in text` evaluates to `False` when one string is NFC and the other is NFD.
* **Options:**
  * *Option A — Strip all Vietnamese accents:* Ambiguous for short tokens.
  * *Option B — `unicodedata.normalize("NFC", ...)` + Word-Boundary Regex (Recommended):*
    * Normalize both `combined_text` and keyword lists to Unicode `NFC` before matching.
    * Match using Unicode-aware word boundaries (`r"(?<!\w)" + re.escape(kw) + r"(?!\w)"`) so `"otp"` only matches the standalone word `OTP`, never a substring inside a URL.

---

## 3. Strengthen `compute_content_hash()` Against Boilerplate Collisions

* **Location:** [`privacy_filter.py` (`compute_content_hash`)](../privacy_filter.py#L114-L126)
* **Problem:**
  * Currently hashes `sender_email + "|" + first_30_words(subject + body)`.
  * University departments (e.g., `ctsv@hcmus.edu.vn`) often open emails with identical 25–35 word administrative salutations. Two different events with similar openings can collide within the first 30 words, and forwarded prefixes (`Fwd: ---------- Forwarded message ---------`) can push the real event content past word 30.
* **Options:**
  * *Option A — Hash entire raw body:* Fragile if tracking footers or unsubscribe links differ across accounts.
  * *Option B — Strip Forward Headers + Wider Normalized Window + Sorted URLs (Recommended):*
    * Strip `Re:` / `Fwd:` / forward divider headers first, then hash `sender_domain + "|" + normalized_subject + "|" + first_150_words + "|" + sorted_urls_in_body`.

---

## 4. Bring Outlook Graph Query to Parity with Gmail

* **Location:** [`outlook/outlook.py` (`build_graph_search_query`, `OutlookProvider.build_query`)](../outlook/outlook.py#L37-L41)
* **Problem:**
  * Gmail compiles all 4 filter dimensions into `q`: `(from:...) ("kw1" OR "kw2") -"excl" newer_than:Nd`.
  * Outlook ignores `allowed_senders`, `excluded_keywords`, and `newer_than_days`, passing only `keywords[:12]` to `$search`. As a result, Outlook queries the entire multi-year mailbox across all senders; 20 old or non-school emails matching `"workshop"` or `"seminar"` can crowd out recent HCMUS emails inside `$top=20`.
* **Options:**
  * *Option A — Expand KQL `$search`:* Add `received>=YYYY-MM-DD` (from `newer_than_days`) and `from:hcmus.edu.vn` inside `$search`, staying within Graph's query length limits.
  * *Option B — Hybrid OData `$filter` + KQL (Recommended if KQL exceeds length limits):* Enforce `receivedDateTime ge <cutoff_iso>` and/or batch queries per allowed domain.

---

## 5. Eliminate Sequential `1 + N` Gmail HTTP Round-Trips

* **Location:** [`gmail/gmail.py` (`GmailProvider.fetch_emails`)](../gmail/gmail.py#L100-L118)
* **Problem:**
  * `messages().list()` returns up to 20 message IDs, followed by a sequential `for` loop firing 20 blocking `messages().get(format="full")` HTTP requests (~4–8 seconds per run), even when those same 20 IDs were already processed minutes earlier.
* **Options:**
  * *Option A — Gmail `BatchHttpRequest`:* Fetch all 20 messages in 1 HTTP round-trip using `connection.new_batch_http_request()`.
  * *Option B — Local Seen-ID Cache + Batch Request (Recommended):*
    * Maintain a lightweight local `.ingest_cache.json` mapping `provider_message_id -> content_hash`.
    * Skip `messages().get()` on message IDs already in the local cache (unless `--force` is passed) and batch-fetch only unseen IDs.

---

## 6. Auto-Generate Persistent `client_id` Instead of Sharing `"anonymous"`

* **Location:** [`filter_config.json`](../filter_config.json#L45), [`run_ingestion.py`](../run_ingestion.py#L174)
* **Problem:**
  * Every fresh checkout defaults to `"client_id": "anonymous"`, collapsing per-user feeds (`/feeds/emails/<client_id>/events.json` and `GET /api/inbox?client_id=...`) into one shared bucket.
* **Recommended Solution:**
  * On first run, if `client_id` is `"anonymous"` or empty, generate a stable pseudonymous ID (e.g., `client_<8-char-uuid>`) and persist it into the local `filter_config.json`.

---

## 7. Priority Matrix

| Priority | Improvement | Files Affected | Expected Impact |
| :---: | :--- | :--- | :--- |
| **P0** | Preserve `<a href>` links & extract `<img src>` in `strip_html()` | `privacy_filter.py`, `run_ingestion.py` | Prevents losing Google Form registration URLs & poster QR codes |
| **P0** | Unicode NFC normalization + word-boundary `\b` matching | `privacy_filter.py` | Fixes Vietnamese NFC/NFD misses & stops `"otp"` false-positive drops |
| **P1** | Add `newer_than_days` & sender filters to Outlook KQL | `outlook/outlook.py` | Stops old/external emails from filling Outlook's `$top=20` limit |
| **P1** | Improve `compute_content_hash()` (strip `Fwd:` + wider window + URLs) | `privacy_filter.py` | Prevents hash collisions on identical department intro headers |
| **P2** | Local `seen_message_ids` cache + Gmail batch HTTP request | `gmail/gmail.py`, `run_ingestion.py` | Cuts repeat-run Gmail fetch time from ~6s to <0.3s |
| **P2** | Auto-generate persistent `client_id` when `"anonymous"` | `privacy_filter.py` | Separates per-student feeds cleanly on the server |
