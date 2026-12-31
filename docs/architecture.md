# Architecture

## 1. Goals and constraints

GPT-Full-Exporter is a local-first, single-language (Python) package plus a thin CLI. The Phase 1 architecture is optimised for:

1. **Maximum honest coverage** of the public Share snapshot, including unknown/unavailable items.
2. **Strict separation** between raw bytes, normalized structure and readable derivatives.
3. **Security** around untrusted JSON/HTML/Markdown/archives, SSRF, cookies and logs.
4. **Independent verification** that reads only on-disk artifacts and never trusts downloader return values.
5. **A stable Core API** that a future Windows GUI, browser extension bridge or other provider can call without importing the CLI or depending on the console.

No module in the domain/selection/verification layer imports a GUI toolkit, CLI, or browser runtime. Provider and transport details live behind `HttpClient`, `share_provider` and the optional `browser_adapter`.

## 2. Module map

| Module (`src/gpt_full_exporter/`) | Responsibility | Depends on runtime/network? |
|---|---|---|
| `version.py` | Tool version and schema identifiers. | No |
| `models.py` | `Asset`, `GraphInfo`, status constants, timestamp helpers. | No |
| `errors.py` | Machine-readable error codes and exception hierarchy; exit codes. | No |
| `i18n.py` | English-only message catalog (`t(key, ...)`); no RTL/Persian localization in this release. | No |
| `config.py` | `ExportConfig`, format/proxy validation, credential-redacted `public_dict()`. | No (reads optional default proxy in helper only) |
| `events.py` | Versioned, thread-safe `EventEmitter` contract. | No |
| `url_policy.py` | Share URL parsing/canonicalization, redaction, outbound URL/SSRF policy. | DNS resolution for validation |
| `file_utils.py` | Filename sanitization, path safety, MIME/kind inference, magic-byte sniffing, kind checks. | No |
| `graph.py` | Graph validation/traversal, cycle safety, path/off-path/branches, message classification and counts. | No |
| `discovery.py` | Discovery of files, sandbox links, web media variants, inline data, links, logical media groups. | No |
| `normalize.py` | Lossless-oriented normalized conversation document. | No |
| `selection.py` | Asset include/exclude selection by type/category/id/name plus render-only `ViewSpec`/`resolve_view` for message/branch filtering. | No |
| `http_client.py` | Provider/external HTTP sessions, retries, `Retry-After`, safe redirects, cookie separation, file resolution. | Yes (`requests`, optional `PySocks`) |
| `browser_adapter.py` | Optional isolated Playwright guest context; same-origin public JSON fetch; minimal DOM fallback. | Yes (`playwright`, optional) |
| `share_provider.py` | Acquisition strategy: structured public API → HTML embedded JSON → browser fallback; page snapshot policy. | Yes via `HttpClient`/browser |
| `downloader.py` | Streaming download, Range resume, ETag/Last-Modified, SHA-256, content checks, atomic promote, state callbacks. | Yes via `HttpClient` |
| `storage.py` | `PathAllocator`: safe relative paths, collision handling, no overwrite, path containment. | Filesystem |
| `archive.py` | Checksums, deterministic archive file iteration, streaming ZIP creation (ZIP64-aware), safe ZIP extraction and verification. | Filesystem |
| `rendering.py` + `markdown_safe.py` | `conversation.visible.md`, `conversation.md`, `conversation.html`, `conversation.txt`; safe Markdown-to-HTML subset, offline CSS. | Filesystem |
| `pdf.py` | Optional local Playwright PDF rendering with network blocked and engine fallback. | Browser (optional) |
| `content_extract.py` | Opt-in safe extraction: ZIP, 7z (`py7zr`), RAR (`UnRAR`), TAR/TAR.GZ/TGZ/TAR.BZ2/TBZ2/TAR.XZ/TXZ, single GZ/BZ2/XZ (stdlib), PDF text (`pypdf`), DOCX, text, local OCR for images and rendered PDF pages (`Tesseract` + optional `pymupdf`), local audio/video transcription (`faster-whisper` + local ffmpeg decode), bounded recursive nested archives. | Filesystem, optional `pypdf`/`pymupdf`/`py7zr`/`faster-whisper`, optional local executables |
| `gui.py` | Phase 2 modern CustomTkinter dark dashboard + `GuiController` (headless-testable), English-only/LTR. Thin layer over Core API: scan, selection, events, pause/cancel/resume, verify. | Tk/CustomTkinter (optional) |
| `verification.py` | Independent folder/ZIP verification: checksums, manifest/report/raw/asset consistency, local links, HTML safety, ZIP. | Filesystem only |
| `reporting.py` | Coverage math, result status, machine `report.json` and human `report.md`, archive READMEs. | No (pure given facts) |
| `pipeline.py` | Orchestration: `scan_share`, `export_share`, `_finalize_export`, resume, batch; state persistence; archive finalisation. | Filesystem + injected transport |
| `cli.py` | Thin argparse CLI, JSON/human output, exit codes, UTF-8 console setup, interactive prompts. | Console/process |
| `tools/live_audit.py` | **Independent** live reference acquisition + differential audit. Does not import the exporter. | Yes (`requests`) |

Tests live in `tests/` (`helpers.py` local mock HTTP server + synthetic Share fixture, `test_unit.py`, `test_integration.py`, `test_cli.py`, `test_extras.py` for 7z/RAR/OCR/transcription, `test_gui.py` for the modern GUI). `examples/` contains a generated synthetic archive and runnable API scripts.

## 3. Pipeline

```text
Validate URL
  -> Acquire public snapshot (API -> HTML state -> optional browser)
  -> Validate raw mapping
  -> Traverse graph (path + off-path branches)
  -> Discover assets (file identities, web media variants, inline data, references)
  -> Apply selection (all by default)
  -> Plan safe paths / reserve names
  -> Resolve + stream download each selected asset (bounded concurrency)
  -> Validate size/type/bytes; compute SHA-256; atomic promote
  -> Render normalized JSON, visible/full Markdown, HTML, TXT, optional PDF
  -> Optional derived extraction
  -> Build manifest/report/links/sources-index + READMEs
  -> Write checksums (excluding .state/.work)
  -> Independent folder verification
  -> Build ZIP (same files, streaming, ZIP64-aware)
  -> Independent ZIP verification
  -> Persist final state + report
```

Actual entry points in `pipeline.py`:

- `scan_share(share_url, config, emitter=None, cancel_event=None) -> ScanOutcome` — acquisition + graph + discovery + normalized + links. Does not resolve or download assets. Returns an open `HttpClient` in `outcome.http`; callers must close it (`scan` CLI does so in `finally`).
- `scan_to_json(outcome) -> dict` ? inventory document for scanning/automation.
- `export_share(share_url, config, selection=None, interactive=False, emitter=None, cancel_event=None, emit=True, view=None, pause_event=None) -> dict` — full export. `view=ViewSpec(...)` filters rendered views only (raw/normalized/manifest stay complete). `pause_event` (set = paused) is used by the GUI for cooperative pause; `cancel_event` cancels safely. Raises `ExporterError` subclasses before an export directory exists (e.g. invalid URL, unreachable Share); returns a result dict after finalisation.
- `resume_export(state_or_dir, config_overrides=None, emitter=None, pause_event=None) -> dict` — restores verified files only if their on-disk SHA-256 matches state, re-parses the stored raw snapshot when its hash matches (otherwise re-acquires), restores the view selection, retries failed/partial/incomplete items, and optionally retries retryable `unavailable` items with `--retry-failed`. The state file's own `.state/state.json` location is authoritative if the archive was moved.
- `batch_export(input_path, config, selection=None, ..., view=None) -> dict` — independent per-URL exports with per-item error isolation and summary.
- `verify_archive(target, strict=False) -> dict` — offline independent verifier.
- `result_for_cli(result)` — strips large embedded documents from CLI JSON while keeping facts.

### Event contract

`EventEmitter` emits dictionaries with this shape (schema id `gpt-full-exporter.event.v1`):

```json
{
  "schemaVersion": "gpt-full-exporter.event.v1",
  "sequence": 12,
  "type": "download_progress",
  "runId": "…",
  "timestamp": 1790000000.0,
  "payload": {"assetId": "asset-0012", "bytesDownloaded": 65536, "totalBytes": 189459, "percent": 34.6}
}
```

Allowed event types are fixed in `events.EVENT_TYPES`: `scan_started`, `source_acquired`, `asset_discovered`, `asset_resolved`, `download_started`, `download_progress`, `asset_verified`, `asset_unavailable`, `asset_failed`, `asset_excluded`, `warning`, `error`, `render_completed`, `archive_created`, `verification_completed`, `batch_item_started`, `batch_item_completed`, `completed`, `cancelled`. Unknown types are rejected at emit time. Consumer callbacks that throw never break an export.

## 4. Acquisition adapters and capability table

| Adapter | Implementation | Status | Evidence |
|---|---|---|---|
| Share URL resolver | `url_policy.parse_share_url` | Verified | Unit tests for accepted forms, canonicalization, malformed/unsupported URLs, HTTP rejection. |
| Structured public data adapter | `HttpClient.fetch_share_raw` + `share_provider` | Verified live on 5 public Shares in this round | Audit reference and exporter both use the public `/backend-api/share/<id>` endpoint; raw bytes/hashes archived. |
| HTML/public state parser | `parse_html_share_state`; `<script type="application/json">` and safe `JSONDecoder.raw_decode` scan | Verified on synthetic fixtures | Integration test forces API 404 and embedded state in HTML; large embedded page kept. |
| Browser adapter | `browser_adapter.fetch_with_browser` (isolated Playwright context, guest cookies, same-origin public JSON; minimal DOM fallback) | **Verified live (0.2.0)** on a public Share through SOCKS5 + Edge (`method=browser_state`, 115 nodes/11 assets); `--browser-fallback-only` diagnostic mode | Live browser scan; forced-wiring unit test; browser closes its own context |
| DOM fallback | `_dom_to_minimal_conversation` + scrolling `<li data-message-role>` extraction | **Verified live (0.3.0)** via `--dom-fallback-only`: `method=dom_fallback`, 43 nodes (42 turns, image-only turns empty), 0 assets, `exactServerBytes=false`, warning `dom_fallback_used` | Live DOM scan; DOM builder unit test; limited to visible DOM text (no structured attachments/web media). |
| Asset resolve adapter (Share files) | `HttpClient.resolve_share_file` → `backend-anon/share/<sid>/file/<fid>` → short-lived signed URL | Verified live | 49 file identities with source ids across 5 Shares (plus 2 sandbox reference-only links); resolved bytes/hashes match independent audit where source allowed; source-blocked cases recorded. |
| External/web media adapter | clean cookie-less `HttpClient.open_external_stream` with SSRF/redirect checks | Verified live | 313 web-media variants (full/thumbnail/search thumbnails) downloaded and matched by independent audit; cookie-leak regression test. |
| Offline/import adapter | Not implemented in Phase 1 | Planned | Resume works from an export's own raw snapshot/state; there is no separate import-from-arbitrary-JSON CLI. |

### Fallback policy

`acquire_share` tries the structured public API first and records every attempt with method, timestamp, duration, HTTP status, error code, bytes and SHA-256. It always fetches the public page as a secondary snapshot (unless it fails), and parses embedded state if the API failed. Only if both fail and `browser_fallback` is enabled does it open an isolated Playwright context. If all methods fail, the error distinguishes permanent Share errors (expired/deleted, auth) from generic unavailability. A large app-shell HTML page without embedded state is omitted after hashing; this occurred for all live Shares tested (pages were 2.5–11.2 MB shells with no embedded state) and is recorded as `page_snapshot_omitted`.

### Endpoint/schema change strategy

- All source-specific knowledge is isolated in `share_provider.py`, `discovery.py`, `http_client.py` and `normalize.py`; domain models and selection/verification do not depend on endpoint paths.
- `discovery.py` walks structured metadata recursively in known containers (attachments, content references, search groups, image widgets, execution output) and records unknown structured content verbatim. New content types remain in raw JSON and normalized nodes; renderers emit an explicit placeholder for unknown content rather than dropping it.
- Parser and acquisition versions (`chatgpt-share-parser/1`, `chatgpt-share-acquisition/1`) plus attempt records are stored in archives. If the public API changes, add an adapter/parser version, keep unknown fields, extend tests with a fixture reproducing the new shape, and bump schema identifiers only on breaking format changes.
- The abstract provider boundary is `AcquiredShare` + normalized documents + `ShareRef`; a future provider adapter supplies the same structures.

## 5. Data and storage boundaries

- `export_dir` is the only write root. All asset/manifest/state paths are relative POSIX-style inside it and validated by `PathAllocator.abs_path` / `_is_within`.
- Raw JSON is written untouched; derived views are regenerated from raw/normalized data every run.
- `.work/` holds temporary `.part` files and resume metadata; `.state/` holds `state.json`. Both are excluded from checksums and ZIP by `archive.EXCLUDED_DIR_NAMES`.
- ZIP is built streaming after checksums/report/verification files exist. `verification.json` is embedded, then ZIP is verified by extracting to a temp directory and re-running the same offline verifier.
- Resume state stores only sanitized config (`config.public_dict()` redacts proxy credentials), asset outcomes and selection; proxy credentials must be supplied again on resume.

## 6. Status transitions

Asset lifecycle (constant strings in `models.py`, also documented in `docs/formats/schemas.md`):

```text
discovered -> selected -> resolving/downloading -> verified
                                         |-> unavailable (source)
                                         |-> failed (retryable or not)
                                         |-> partial (kept .part for resume)
discovered/selected -> excluded_by_user (never downloaded)
discovered -> reference_only (no downloadable identity exposed)
verified -> restored only after on-disk shape + SHA-256 match on resume
```

`reporting.determine_result_status` is the single authority for result status and is re-checked from manifest data by the independent audit.

## 7. Extension points for Phase 2/3

- `EventEmitter` is already console-independent and drives CLI progress; a desktop GUI can subscribe to the same events.
- `ExportConfig` has test injection hooks (`api_base`, `allow_private_network`) kept out of CLI flags; a GUI can use the same core directly.
- `scan_to_json` output is the natural inventory model for a GUI table/filter view.
- `GuiController` + `ExporterApp` in `gui.py` already implement the Phase 2 dashboard over these APIs; `EventEmitter` drives live progress and `pause_event`/`cancel_event` drive Pause/Resume/Cancel.
- Future browser extensions cannot run Python directly; they should communicate with a local host/core process through a narrow JSON/IPC contract over the same scan/export/resume/verify operations. See [phased-roadmap.md](phased-roadmap.md).

## 8. Proxy transport (SOCKS5 only)

Phase 0.2 supports only SOCKS5 proxies (`IP:PORT`, `socks5://`, `socks5h://`); `--proxy 127.0.0.1:10808` normalizes to `socks5h://127.0.0.1:10808`. HTTP/HTTPS proxy schemes are rejected with a configuration error and deferred. Proxy credentials live in memory only and are redacted from state/report/logs. `PySocks` is the optional transport dependency; the browser adapter maps `socks5h://` to Chromium's `socks5://` proxy server setting (verified live with Edge).

## 9. Optional extraction pipeline

`extract_contents` runs only after download/verification and only with `--extract-contents` (or `--ocr`/`--transcribe-media`, which imply it). It writes all derivatives under `extracted/<assetId>/` and never modifies originals:

- ZIP: bounded streaming validation/extraction (zip-slip, symlink, encryption, file count/bytes/depth, compression ratio); DOCX text via `word/document.xml`.
- TAR/TAR.GZ/TGZ/TAR.BZ2/TBZ2/TAR.XZ/TXZ: Python `tarfile` preflight (regular files/dirs only; rejects symlink/hardlink/device/fifo, duplicate/traversal names, over-budget size, suspicious compression ratio) + streaming extraction. Single-file GZ/BZ2/XZ decompressed with size/ratio limits.
- Nested archives: after each outer extraction (ZIP/7z/RAR/TAR), `.zip/.7z/.rar/.tar*/.gz/.bz2/.xz` children are recursively extracted into sibling `<name>.extracted/` directories up to `max_extract_depth` (default 3), sharing the remaining file/byte budget; nested failures never invalidate the outer archive.
- 7z: `py7zr` listing preflight (same safety checks), extract to staging, sanitize-copy to final temp dir, atomic replace; optional skip when `py7zr` absent.
- RAR: local `UnRAR` (`lt -p-` parse + safe extract to staging, no password guessing), same dest sanitization/budget; optional external engine.
- PDF: `pypdf` text per page (`text.txt`). With `--ocr`, PyMuPDF renders pages (default max 200, `GFE_PDF_OCR_MAX_PAGES`) and local Tesseract writes `ocr.txt`; item reports `ocrPages`, `ocrChars`, `ocrTruncated`.
- Text: UTF-8 decode up to 20 MB.
- Images: `--ocr` invokes local Tesseract to `ocr.txt` (language from `GFE_TESSERACT_LANG`); no cloud OCR.
- Audio/video: `--transcribe-media` decodes to 16 kHz mono float32 via local ffmpeg (or pure `wave` fallback), transcribes with locally cached `faster-whisper` (`--whisper-model`), writes `transcript.txt` + `transcript.json`. No model download unless `GFE_WHISPER_ALLOW_DOWNLOAD=1`. No conversation data leaves the machine.
