# Provider: ChatGPT public Share

This document records the observed behavior and implementation contract for the Phase 1 provider. Endpoints are **not assumed to be official, guaranteed or stable**; they were verified against live public Shares on 2026-12-31.

## Supported inputs

`url_policy.parse_share_url` accepts only HTTPS links on `chatgpt.com`, `www.chatgpt.com` or `chat.openai.com`:

- `https://chatgpt.com/share/<share-id>`
- `https://chatgpt.com/share/e/<share-id>` (enterprise-style nested share path)
- equivalent `www.chatgpt.com` / `chat.openai.com` forms

Query strings and fragments are ignored. Credentials in URL, non-default ports, `http://`, `/c/...` private links, other hosts and malformed ids are rejected with machine-readable codes (`invalid_share_url`, `unsupported_url`). Canonical URL emitted in archives is `https://chatgpt.com/share/<share-id>`.

## Acquisition methods

All methods return an `AcquiredShare` with raw JSON, raw bytes/SHA-256, `rawExactServerBytes`, method, parser/acquisition versions, attempt records and warnings. `share_provider.acquire_share` tries:

1. **Structured public data (primary)**
   - `GET https://chatgpt.com/backend-api/share/<share-id>` with `Accept: application/json` and `Referer: <canonical share URL>`.
   - A normal guest browser-like session is used with a random `oai-did` cookie set as a `.chatgpt.com` domain cookie. No account cookies, tokens or Authorization headers are used.
   - Response bytes are archived exactly (`exactServerBytes=true`). Only `mapping` (non-empty dict) is required to consider the payload usable; unknown fields are retained.
   - HTTP 404/410 map to `share_expired_or_deleted`; 401/403 to `auth_required`; 429/5xx/408 are retried per configured retries/backoff/`Retry-After`.

2. **Public HTML page + embedded JSON state**
   - `GET https://chatgpt.com/share/<share-id>` (safe redirects only, bounded to 5). Every live page tested in this round was a 2.5–11.2 MB app shell with **no embedded conversation state**, so the primary API path was used.
   - `parse_html_share_state` safely parses `<script type="application/json">` blocks and, for script bodies mentioning `mapping`/`current_node`, uses `json.JSONDecoder.raw_decode` on a `{`/`[` candidate. Nothing is evaluated as JavaScript.
   - If the API failed and embedded state is found, it becomes the raw object and is re-serialized as compact UTF-8 JSON with `exactServerBytes=false`, method `html_embedded_state`. This path is covered by synthetic integration tests.
   - Page snapshot policy: page bytes are always hashed and recorded as an attempt. If the page is larger than 1,000,000 bytes, acquisition did not use DOM fallback, and no embedded state was found, `raw/page.html` is omitted with `page_snapshot_omitted` warning and `large_app_shell_without_conversation_state` attempt. Pages kept are small pages or pages that supplied embedded state.

3. **Optional browser fallback**
   - Only if both methods above failed and `browser_fallback` is enabled (default; disable with `--no-browser-fallback`).
   - Requires Playwright plus a local Chromium-based browser (`msedge`, `chrome`, or bundled Chromium). It launches a fresh headless context, navigates to the Share URL, waits 4 seconds, and first tries the same-origin public Share JSON fetch with the browser's guest cookies (`browser_state`). If that yields nothing, it extracts visible message text from a small set of DOM selectors into a minimal mapping (`dom_fallback`, `raw._gfe_dom_fallback=true`, warning `dom_fallback_used`, limited coverage).
   - **Live-verified in 0.2.0:** running `scan --browser-fallback-only --proxy 127.0.0.1:10808 --json` on a live Share opened the page in headless Edge through SOCKS5, fetched the same-origin public Share JSON in the guest context, and returned `method=browser_state`, 115 nodes and 11 assets (`warnings=[page_snapshot_omitted]`). `--browser-fallback-only` is a diagnostic mode that skips the structured API and HTML state to exercise this adapter; it is not needed for normal use because the structured API is tried first.
   - **DOM fallback live-verified in 0.3.0:** `scan --dom-fallback-only --proxy 127.0.0.1:10808 --json` skips the same-origin JSON fetch and uses only visible DOM text. The live share page renders conversation turns as `<li data-message-role="user|assistant">` inside the main `<ol>` and virtualizes lazy turns; the adapter scrolls until text length stabilizes, collects each `li[data-message-role]` innerText with its role, and builds a minimal mapping (`method=dom_fallback`, `rawExactServerBytes=false`, warning `dom_fallback_used`). Live result on the tested Share: 43 nodes (root + 42 turns; image-only user turns have empty text), 0 assets, 53,316 raw bytes. DOM fallback cannot recover structured metadata, attachments or web media; it is a last-resort text-only mode.

**0.4.0 public Share verification (7 links, all via public endpoints):** 52 file identities discovered; 17 downloaded and SHA-256/byte matched by an independent reference extractor, 35 unavailable at source (`source_safety_check_failed`, `source_internal_error`, `file_not_found`); 68 web-media variants (full/thumbnail) downloaded and matched; 2 sandbox reference-only items; 1,119 nodes and 373 visible messages matched with 0 mismatches. The public file endpoint refuses download URLs for many uploaded HTML/JSON/TXT/MD/code files by source policy; the exporter records those assets as `unavailable` and never fabricates coverage.

## Raw response non-determinism

The public Share JSON response contains volatile fields. In repeated requests for the same Share:

- the synthetic root placeholder node id (a node with no message) may be `client-created-root` or a random UUID; response lengths can differ by ~80 bytes;
- volatile identifiers may change the response SHA-256 even when conversation message nodes and contents are identical.

Therefore:

- The exporter archives the exact bytes of the request it made and stores that request's hash/size in `manifest.raw` and `rawSnapshot`.
- The graph handles any placeholder root id; normalization sets placeholder node content to `null`.
- The independent live audit compares raw-file hash against manifest/manifest self-consistency, and compares **semantic** message nodes (ids, roles, content objects) against a separately fetched reference, ignoring the volatile placeholder root. This policy is explicit in `tools/live_audit.py`.

## File resolution

Public file identities are discovered from structured references (see architecture doc). Resolution uses:

`GET https://chatgpt.com/backend-anon/share/<share-id>/file/<file-id>` with the same guest session and `Referer`.

Observed response shapes:

- Success: `{"status":"success","download_url":"https://...oaiusercontent.com/...","file_name":...,"mime_type":...,"file_size_bytes":...}`. The download URL is host-restricted to `oaiusercontent.com`, `openai.com`, the provider host or `chatgpt.com` before it is used, and streaming uses a separate cookie-less session.
- `{"status":"error","error_code":"safety_check_failed",...}` → `unavailable` / `source_safety_check_failed` (non-retryable). This was common for uploaded HTML/JSON/TXT/MD/code files in the live samples.
- `{"status":"error","error_code":"internal_error",...}` → `unavailable` / `source_internal_error` (retryable; `resume --retry-failed` retries it). Observed for two uploaded HTML files in one live sample and one in another.
- HTTP 404 for an uploaded image → `unavailable` / `file_not_found`.
- HTTP 401/403 → `unavailable` / `auth_required`.

Source errors are never silently treated as success and never cause deletion from inventory. Reference-only `sandbox:` links (a path matching no file identity with an exposed file id) remain `reference_only` with `sandbox_path_without_file_id`.

### Source behavior summary from the live acceptance round

Across the four supplied live Shares plus the Network+ regression Share:

- 49 file identities with source ids were discovered, plus 2 sandbox reference-only links.
- 19 file identities verified and matched independent reference bytes; 30 were unavailable at source (most `source_safety_check_failed`, a few `source_internal_error`, one `file_not_found`); 2 reference-only.
- 313 web-media variants (full images, thumbnails, search thumbnails) verified and matched independently.
- The regression Share had all 7 files (PDF, WebP images, DOCX, HTML, MP4) verified and 246 web-media variants.

Exact per-link counts and hashes belong to the private comparison report; the public repository does not contain real Share ids or private conversation content.

## Why some files cannot be archived

A public Share exposes only what the service publishes for guests. When the service refuses a download URL (`safety_check_failed` / `internal_error`) or returns 404, no client can obtain the original bytes through permitted public paths. The exporter records the exact asset identity, name, declared size/MIME, node references and reason; it does not fabricate bytes, use another Share's ids, guess URLs, or bypass access control.

## Transport and proxy

Only SOCKS5 proxy is supported in 0.2.0 (`IP:PORT`, `socks5://`, `socks5h://`); HTTP/HTTPS proxy types are rejected/deferred. A local SOCKS5 proxy was used for all live acceptance exports, the live browser fallback run, and the live GUI scan/export. The provider client sends a guest `oai-did` cookie; external media/signed-URL downloads use a separate session without it.

## Change strategy

- The provider implementation is isolated in `http_client.py` and `share_provider.py`; parsing/discovery assumptions are in `share_provider.py`/`discovery.py`.
- `PARSER_VERSION` and `ACQUISITION_VERSION` are stored in every archive; bump them when behavior changes.
- Unknown structured fields survive in `raw/share-response.json`; unknown content types survive in normalized nodes.
- New providers (authenticated private conversations in a future phase, or other services) implement the same acquisition + normalization boundary without changing verification, reporting, selection or rendering contracts.
