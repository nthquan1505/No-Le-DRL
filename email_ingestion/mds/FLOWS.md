# `email_ingestion` — Every Flow, Its Problem, and Its Solution

This document walks through each flow in the module in the order a run executes them. Each section has the same shape:

- **Problem** — what goes wrong without this flow.
- **Solution** — what the code does about it.
- **Where** — file and function.
- **If it fails** — what the user sees and what happens next.
- **Known gaps** — things the code does *not* yet handle (listed honestly, summarised in section 13).

A glossary of the terms used is at the end (section 14).

---

## 0. End-to-end picture

```mermaid
sequenceDiagram
    autonumber
    participant U as Student (CLI)
    participant R as run_ingestion.py
    participant S as scrape_server
    participant P as Provider (Gmail / Outlook)
    participant F as privacy_filter.py

    U->>R: python run_ingestion.py [--send]
    R->>S: GET /api/inbox/filter-config?client_version=N
    S-->>R: new rules, or "up_to_date"
    R->>P: authenticate()  (token cache, else sign-in)
    R->>P: search with server-side query
    P-->>R: candidate emails
    R->>F: 3-stage privacy gate (local)
    F-->>R: verified emails + content_hash
    R->>R: drop duplicates inside this run
    alt --send
        R->>S: POST /api/inbox/check  (hashes only)
        S-->>R: which hashes are already known
        R->>S: POST /api/inbox/batch  (only unseen emails)
        S-->>R: created / updated / duplicates / ignored
    else dry run
        R-->>U: print previews, send nothing
    end
```

Rule of thumb for the whole module: **narrow early, send late.** Each stage removes more emails, and an email's body only leaves the machine at step 13, after every filter has passed.

---

## 1. Configuration load and remote sync

**Problem.** The list of allowed senders and keywords lives in `filter_config.json` on each student's machine. When the team discovers a new club sender or keyword, every student would need a new file by hand. But blindly trusting whatever the server sends is also risky: a wrong server config such as `allowed_senders: ["*"]` would weaken the privacy gate on every machine.

**Solution.** Before anything else, `run_pipeline()` calls `sync_filter_config_from_server()`:

1. It derives `/api/inbox/filter-config` from `ingest_endpoint` and asks for the config, sending its current `version`.
2. If the server's version equals the client's, the server answers `up_to_date` and nothing changes.
3. Otherwise the client **merges** instead of overwriting:
   - sender wildcards and public webmail domains (`*`, `gmail.com`, `outlook.com`, and so on) are dropped from the server's list;
   - `excluded_keywords` = hard-coded `BASELINE_EXCLUDED_KEYWORDS` + server's list + the user's own `user_excluded_keywords`. A server can add exclusions but can never remove the baseline;
   - the user's `user_added_senders` / `user_added_keywords` are kept;
   - local-only fields (`client_id`, `ingest_api_key`, `ingest_endpoint`) are never touched.
4. The merged result is written back to `filter_config.json`.

**Where.** [`privacy_filter.py`](privacy_filter.py) → `sync_filter_config_from_server`, `load_filter_config`; server side: `GET /api/inbox/filter-config` and `PUT /api/admin/filter-config`.

**If it fails.** Server offline, slow (5 s timeout), returns an error, or rejects the token: the function prints a one-line notice (or stays silent on non-2xx) and **continues with the local file**. The run is never blocked by the server being down. `--no-config-sync` skips the step on purpose.

**Known gaps.**
- A non-2xx answer (for example `401` when the server requires `X-Ingest-Token` and the client has none) falls back silently, so a student could run on stale rules without noticing.
- Edits a student makes directly to the main `allowed_senders` / `keywords` lists are overwritten on the next sync. Only the `user_*` lists are protected. This is intended, but it should be documented to users.

---

## 2. Provider abstraction (one pipeline, many mailboxes)

**Problem.** Gmail and Outlook have different login methods, query languages and response shapes. Writing the whole pipeline twice means every future fix (a new gate, a new field) has to be made twice and the two copies drift apart.

**Solution.** [`MailProvider`](mail_provider.py) is an abstract base class (a class that defines required methods but can't be used itself). A provider must supply three things:

| Method | Job |
|---|---|
| `authenticate()` | return a ready connection or token |
| `build_query(...)` | turn generic rules into that provider's search syntax |
| `fetch_emails(...)` | return emails as plain dicts: `id, from, subject, date, text` |

The base class owns everything shared: `filter_privacy_and_keywords()` and the `ingest()` method, which runs `authenticate → build_query → fetch_emails → filter` in a fixed order. This pattern is called the **template method**: the base class fixes the order of steps, subclasses fill in the steps.

**Where.** [`mail_provider.py`](mail_provider.py), subclasses in [`gmail/gmail.py`](gmail/gmail.py) and [`outlook/outlook.py`](outlook/outlook.py).

**If it fails.** An exception in one provider is caught in `run_pipeline()` per provider (section 12), so a Gmail problem doesn't stop Outlook.

**Known gaps.** The module docstring lists a `normalize_email` step that doesn't exist as a separate method. Normalising happens inside each `fetch_emails`.

---

## 3. Gmail sign-in

**Problem.** The tool needs permission to read the student's mailbox, but it must not be able to send, delete or change anything, and the student shouldn't have to log in every run.

**Solution.** [`GmailProvider.authenticate`](gmail/gmail.py) uses Google OAuth 2.0 with the single scope `gmail.readonly` (read-only):

1. If `token.json` exists, load it.
2. If it's expired but has a refresh token, refresh it silently.
3. Otherwise open a browser consent screen using `credentials.json`; a small local web server (random free port) receives Google's reply. Save the new token to `token.json`.

**If it fails.** A missing `credentials.json` raises an error; `run_pipeline()` prints `[Error] Gmail ingestion failed: ...` and moves on.

**Known gaps.**
- `credentials.json` (app identity) and `token.json` (the student's access) are secrets and are in `.gitignore`. GitHub push protection already blocked one push that contained them; never commit them.
- Each student needs a `credentials.json`. Shipping one shared file to all students is a distribution decision for the team.

---

## 4. Outlook sign-in

**Problem.** HCMUS accounts are Microsoft 365 *school* accounts. Personal-account-only login (`/consumers`) rejects them, and a separate browser tab where the student types an 8-character code is easy to get wrong.

**Solution.** [`OutlookProvider.authenticate`](outlook/outlook.py) uses the Microsoft Authentication Library (`msal`) against the `/common` authority (accepts both personal and school accounts):

1. Look in `msal_token_cache.json`; if a valid account is there, get a token silently.
2. Otherwise start a **device code flow**: Microsoft returns a short code and a login URL. The script **copies the code to the clipboard** (`pbcopy` / `clip` / `xclip`) and **opens the login page**, so the student only pastes and signs in.
3. Save the token cache.

**If it fails.** The sign-in call waits until the student finishes or the code expires. If the clipboard tool is missing, the code is still printed. Any other error is reported and Outlook is skipped.

**Known gaps.**
- **Admin approval wall.** The app id used (`9e5f94bc-…`, Thunderbird's) and Microsoft Graph's `Mail.Read` may trigger *"Need admin approval"* on HCMUS accounts. That is school policy and no code change fixes it; the long-term fix is an app registered by the team and approved by HCMUS IT.
- The clipboard step was not verified on every OS.
- A device code is still a manual paste. Removing it entirely would need a different flow (interactive browser sign-in with PKCE, or a Chrome-extension sign-in).

---

## 5. Server-side query building (narrowing before download)

**Problem.** Downloading the whole inbox to look for a few event emails is slow, wasteful, and means private mail reaches the machine's memory for no reason.

**Solution.** `build_query()` turns the config into a search the provider runs on its own servers:

- **Gmail** (`build_gmail_query`): `(from:hcmus.edu.vn OR from:fit.hcmus.edu.vn ...) ("điểm rèn luyện" OR "workshop" ...) -"học phí" -"otp" ... newer_than:14d`. Sender, keyword, exclusion and time window are all applied by Google.
- **Outlook** (`build_graph_search_query`): collapses `allowed_senders` into minimal root domains (`_collapse_sender_domains`), then builds a Microsoft Graph `$search` KQL query combining `from:<domain>`, the first 12 `keywords`, up to 4 `NOT "<excluded>"` terms, and `received>=YYYY-MM-DD` (from `newer_than_days`). If Microsoft Graph rejects a compound `$search` with HTTP `400`, `fetch_emails()` automatically falls back once to the keyword-only `$search` clause.

**If it fails.** An empty config produces an empty query; Gmail/Outlook then return recent mail and the **local gate in section 7 still filters**.

**Known gaps.**
- Outlook KQL caps at 5 collapsed sender domains, 12 positive keywords, and 4 exclusion terms to stay within Graph query limits (the local gate in section 7 still enforces the full lists).
- Neither provider pages through results; only the first `max_results` emails are considered.

---

## 6. Fetching and normalising emails

**Problem.** Raw API responses are nested and differ per provider. Many club announcements are HTML-only with no plain-text part, or hide Google Form URLs and QR posters inside `<a href>` / `<img src>` tags that naive text extraction strips out.

**Solution.** Each `fetch_emails` returns the same flat shape `{id, from, subject, date, text, media_urls}`:

- **Gmail**: base64url-decodes message parts. In multipart messages, if `text/plain` has no URLs (`http`) while `text/html` contains `<a href>`, it uses the stripped HTML so registration links are preserved; otherwise it uses `text/plain` (falling back to `snippet`). `get_media_urls()` recursively extracts poster `<img src>` URLs from HTML parts.
- **Outlook**: reads `body.content`; if `contentType` is HTML, it runs `strip_html()` for `text` and `extract_html_media_urls()` for `media_urls`.
- **`strip_html()`** removes `<script>`/`<style>` blocks, rewrites `<a href="https://...">label</a>` to `label (https://...)` (without duplicating bare URLs), turns `<br>`, `</p>`, `</div>`, `</li>`, `</tr>` into newlines, deletes remaining tags, decodes entities such as `&nbsp;`, and collapses blank space.
- **`extract_html_media_urls()`** collects external `<img src="https://...">` URLs while filtering out 0/1px tracking pixels and `.gif`/`.svg`/`.ico`/emoji/icon assets.

**If it fails.** An email that can't be decoded yields empty text and will almost certainly fail the keyword stage, so it is dropped rather than crashing the run.

**Known gaps.**
- `strip_html` is a regex cleaner, not a full HTML parser. It handles typical announcement mail but can mis-handle unusual markup.
- The same email read through Gmail and through Outlook can produce slightly different text (different HTML handling), which affects the hash in section 8.
- Inline MIME `cid:` image attachments without public `https://` URLs are not uploaded.

---

## 7. The 3-stage privacy and keyword gate

**Problem.** Even mail from the university can be private (tuition receipts, personal grades, OTP codes). It must never leave the student's device. And mail unrelated to events is just noise for the server's LLM.

**Solution.** [`passes_privacy_and_keyword_gate`](../privacy_filter.py) checks each email in order and stops at the first failure:

| Stage | Rule | Rejection reason |
|---|---|---|
| 1. Sender | Parsed address must match an `allowed_senders` entry (a domain also matches its subdomains; an entry with `@` must match exactly) | `sender_not_allowed` |
| 2. Exclusion | NFC-normalized subject + body must contain **none** of `excluded_keywords` (word-boundary regex) | `excluded_private_keyword:<word>` |
| 3. Relevance | NFC-normalized subject + body must contain **at least one** of `keywords` (word-boundary regex) | `no_drl_keyword_match` |

[`find_matched_keywords`](../privacy_filter.py) normalizes both text and keywords to Unicode **NFC** (`_normalize_nfc`) and matches with Unicode word boundaries (`(?<!\w)...(?!\w)`), so decomposed (NFD) Vietnamese text matches reliably and short exclusions like `"otp"` do not false-trigger inside URLs (such as `iotplatform.com`). Order matters: the exclusion check runs *before* the relevance check, so an email that mentions both "workshop" and "học phí" is rejected.

**If it fails.** The email is dropped silently in `filter_privacy_and_keywords` (the reason is computed but not printed in the current runner).

**Known gaps.**
- Rejection reasons aren't logged, which makes tuning keywords harder.
- Privacy depends on the keyword lists being complete; it is a filter, not a guarantee. This matches the scope you set earlier.

---

## 8. Content hash (fingerprint for duplicates)

**Problem.** A faculty announcement goes to thousands of students. If each uploads it, the server would run the expensive LLM thousands of times for one event.

**Solution.** [`compute_content_hash`](../privacy_filter.py) normalizes `subject + body` to Unicode NFC and builds a **SHA-256** fingerprint from the lowercase sender address plus the **first 30 words**:

```
content_hash = SHA-256( sender | first 30 words )
```

Identical announcements from the same sender give the same hash on every student's machine, whatever footer or tracking link differs at the bottom. The server stores the hash in a unique, indexed column and rejects a repeat with one lookup, before any LLM call.

`format_for_server` also normalises the email date to ISO 8601 (see the glossary, section 14) so the server can read it.

**If it fails.** None; hashing is pure computation.

**Known gaps.**
- **Corrections can be lost.** If a follow-up email has the same sender and the same first 30 words but a changed time or room, it gets the *same* hash and the server treats it as a duplicate, so the update is never seen. The "full-fledged hash" discussion (include a digest of the whole body) is still an open decision; today's code uses only the 30-word prefix.
- A footer-only difference is handled well, but a difference *inside* the first 30 words (for example "Re:" in the subject, or a changed date in the title) produces a new hash, so near-duplicates still reach the server's second layer.
- `hash_source` (the plain text behind the hash) is kept locally for debugging and printed in previews, but isn't sent to the server.

---

## 9. De-duplication inside one run

**Problem.** A student with both Gmail and Outlook connected may receive the same announcement in both; sending it twice wastes a request.

**Solution.** `run_pipeline` keeps a dictionary keyed by `content_hash`; the first email with a given hash wins.

**Known gap.** Because the same email can hash differently through Gmail and Outlook (section 6), this only catches true text-identical copies.

---

## 10. Pre-flight hash check

**Problem.** Even after the client filters, most of the day's announcements have already been uploaded by other students. Sending all those bodies again wastes bandwidth and exposes email text for no benefit.

**Solution.** [`filter_unseen_by_server`](run_ingestion.py) first calls `POST /api/inbox/check` with **only the hashes**. The server answers with `known` and `unknown`. The client removes the known ones and uploads only the rest. Email bodies the server already has never leave the machine.

**If it fails.**
- Server returns `404` (older server without this route) → the client sends everything.
- Network error or timeout → it prints a notice and sends everything.

**Known gaps.** The server limits a check to 500 hashes; the client doesn't split larger lists (not an issue at `max_results = 20`).

---

## 11. Shipping to the server

**Problem.** The server expects its own JSON field names, and the batch endpoint has limits and optional authentication.

**Solution.** [`ship_to_server`](run_ingestion.py) maps each email with `to_server_schema`:

| Internal | Server field |
|---|---|
| `message_id` (provider id) | `message_id` |
| `content_hash` | `content_hash` |
| `from` | `sender` |
| `subject` | `subject` |
| `date` (ISO 8601) | `received_at` |
| `text` | `content` |
| `media_urls` | `media_urls` |
| config `client_id` | `client_id` |

It sends one `POST` to `/api/inbox/batch`, adds an `X-Ingest-Token` header when `ingest_api_key` is set, and prints the response (`created`, `updated`, `duplicates`, `ignored`).

**If it fails.** A connection error or non-2xx status is printed; the run ends without retrying.

**Known gaps.**
- `client_id` defaults to `"anonymous"`. A random per-install id (so the server can tell clients apart without learning who they are) was discussed but is not implemented.
- The server accepts at most 50 emails per batch request and rejects more with `400`; the client sends all unseen emails in one request, so raising `max_results` above 50 would fail.
- No retry or resend queue.
- Inline `cid:` attachments without public `https://` URLs are not extracted into `media_urls`.

---

## 12. CLI orchestration and error isolation

**Problem.** One broken provider, one offline server or one expired token shouldn't hide results from the others, and a student testing locally shouldn't accidentally upload anything.

**Solution.** [`run_pipeline`](run_ingestion.py) wraps each provider in its own `try/except`, so one failure is printed and the other provider still runs. Sending is **opt-in**:

```bash
python run_ingestion.py                    # dry run: pull, filter, hash, print; sends nothing
python run_ingestion.py --source gmail     # one provider
python run_ingestion.py --send             # also check + upload
python run_ingestion.py --no-config-sync   # skip the remote rule sync
python run_ingestion.py --send --server https://other-host/api/inbox/batch
```

Run from inside `email_ingestion/`, with the virtualenv's Python.

---

## 13. Summary of known gaps (decisions for the team)

| # | Gap | Impact | Status / Suggested next step |
|---|---|---|---|
| 1 | Outlook query ignored senders, exclusions, date window | Non-HCMUS mail was downloaded locally | **Resolved** (`build_graph_search_query` parity + HTTP 400 fallback) |
| 2 | 30-word prefix hash can swallow corrections | Updated events may be missed | Add a whole-body digest, or compare on the server |
| 3 | `client_id` always `anonymous` | Server can't distinguish clients | Generate a random install id |
| 4 | Admin-approval block on HCMUS Microsoft accounts | Outlook can't sign in | App registration approved by HCMUS IT |
| 5 | `media_urls` always empty | No poster/QR extraction from emails | **Resolved** for external `<img src="https://...">` URLs (`cid:` attachments still skipped) |
| 6 | Batch > 50 emails rejected by server | Fails if `max_results` is raised | Split into chunks of 50 |
| 7 | Silent fallback on config-sync errors | Stale rules unnoticed | Print the HTTP status |
| 8 | Substring keyword matching, no Unicode normalisation | Missed or false matches | **Resolved** (NFC normalization + word-boundary regex) |
| 9 | Rejection reasons not logged | Hard to tune keywords | Add a `--verbose` reason report |

---

## 14. Glossary

- **OAuth 2.0** — a standard way to let a program act on your account without your password. You approve a limited **scope** (here "read mail only") and the provider hands the program a **token**.
- **Token / refresh token** — an access token is a short-lived key; a refresh token is a longer-lived key used to get new access tokens without asking you to sign in again.
- **Device code flow** — a login method for programs that can't show a login page themselves: the provider gives a short code and a URL, you enter the code in a browser, and the program waits for the result.
- **Admin consent** — when an organisation's administrator must approve an app before any member can use it.
- **Template method** — a design pattern where a base class defines the fixed sequence of steps and subclasses supply the details of individual steps.
- **Server-side query** — a search the mail provider runs on its own computers, so only matches are sent to you.
- **SHA-256** — a function that turns any text into a fixed 64-character fingerprint. The same text always gives the same fingerprint; changing even one character gives a completely different one; and you can't recover the text from the fingerprint.
- **Hash collision / prefix hash** — two different emails producing the same fingerprint. A *prefix* hash only looks at the start of the text, so emails that begin identically collide.
- **ISO 8601** — an international way to write dates and times as text, largest unit first, e.g. `2026-11-10T20:28:00+07:00`.
- **RFC 2822** — the older email-header date format, e.g. `Tue, 10 Nov 2026 20:28:00 +0700`.
- **Idempotent** — safe to repeat: sending the same email twice has the same effect as sending it once. The hash check makes uploads idempotent.
- **Dry run** — running the pipeline without its final side effect (here, without uploading).
