# GPT-Full-Exporter

Local-first archival exporter for **public ChatGPT Share** conversations. It discovers the full public snapshot, downloads every resolvable file and displayed web-media variant, preserves unknown and unavailable items, renders readable offline views, verifies the archive independently, and packages a portable ZIP.

> **Status:** Version 0.4.0 — Phase 1 core + Phase 2 modern desktop GUI, English-only UI/docs, code-signed portable Windows bundle. Verified on Windows 10 Pro (build 19045) with Python 3.14.7 and on Linux (WSL Kali) with Python 3.14.7. No browser extension, account login, telemetry, or cloud service is included.
>
> **Not affiliated with OpenAI.** ChatGPT and OpenAI are trademarks of their respective owner. This tool only processes public Share data that the service exposes to a normal guest, within the scope the owner is authorized to archive. It does not bypass access controls or recover deleted/private content.

## What it actually does

- Validates and canonicalizes public Share URLs (`https://chatgpt.com/share/<id>`, `/share/e/<id>`, `chat.openai.com`, `www.chatgpt.com`).
- Acquires the conversation via the public structured Share endpoint. Falls back to embedded JSON in the public HTML page, then to an optional isolated Playwright browser fallback (`browser_state` same-origin public JSON, then limited DOM text fallback). Both browser fallback and DOM fallback were verified live through Edge + SOCKS5 (`--browser-fallback-only`, `--dom-fallback-only`).
- Walks the complete conversation graph: all nodes, current path, off-path branches, hidden/intermediate/tool/thought/recap/unknown nodes. Counts are separated and never conflated with visible messages.
- Discovers assets independently of the downloader:
  - uploaded and generated files from `attachments`, `content_references`, `asset_pointer` parts (`file-service://`, `sediment://`), execution outputs, file-descriptor lists and sandbox links;
  - displayed web media variants from image widgets (`content_url` full-size and `thumbnail_url`), search-result thumbnails and nested content-reference images;
  - inline `data:` images;
  - ordinary links recorded in `links.json` (never crawled).
- Streams every asset to disk with a bounded buffer, SHA-256 while streaming, magic-byte/content-type validation, HTML-error-page detection, bounded retries with exponential backoff/jitter, `Retry-After`, HTTP Range resume with ETag/Last-Modified checks, and atomic promotion from `.work/*.part`.
- **`Other` option for unrecognized files/programs**: assets whose type/format cannot be recognized (`kind=unknown/other` or `category=other`) are downloaded and verified byte-for-byte. In the GUI choose the **Other** category filter (and click `Sel` to select/unselect them); on the CLI use `--include-type other` or `--exclude-type other`. Default selection remains all assets, so unknown files are never silently dropped.
- Preserves failures honestly: `verified`, `unavailable` (with reason code such as `source_safety_check_failed`, `source_internal_error`, `file_not_found`), `reference_only` (for example a `sandbox:` link with no exposed file id), `failed`, `partial`, `excluded_by_user`.
- Produces raw JSON snapshot, lossless-oriented normalized JSON, visible and full Markdown, safe offline HTML, TXT, verified ZIP, and optional PDF. Rendering can optionally be narrowed to selected messages/branches (`--include-node`/`--include-branch`, `--exclude-node`/`--exclude-branch`); raw JSON, `conversation.json`, manifest inventory and archived files always remain complete.
- Optional local derived extraction (`--extract-contents`) into `extracted/`: safe **ZIP, 7z, RAR, TAR, TAR.GZ/TGZ, TAR.BZ2/TBZ2, TAR.XZ/TXZ and single-file GZ/BZ2/XZ** archives (zip-slip, symlink, encryption, size/depth/ratio limits), bounded recursive extraction of nested archives, PDF text (`pypdf`), DOCX text, text files, **local OCR** for images and **PDF pages** via Tesseract (`--ocr`), and **local audio/video transcription** via a cached `faster-whisper` model (`--transcribe-media`). No cloud/OCR/AI API is used.
- Includes a modern dark-themed desktop GUI (`python -m gpt_full_exporter gui` / `gpt-full-exporter-gui`, optional `customtkinter`): multi-link scan, inventory table with search/filter/checkbox selection, formats/options/SOCKS5 proxy fields, live progress with pause/cancel/resume, verify and open-folder/report/ZIP.
- Runs offline unit/integration tests against a local mock Share server; the independent live verification tools (`tools/live_audit.py`, `tools/manual_reference.py`) are separate and do not import the exporter.

## Requirements

- Python **3.10+** (verified with CPython 3.14.7 on Windows 10 Pro build 19045 and WSL Kali Linux).
- Windows 10/11 and Linux (WSL verified); macOS is not tested and is low priority for now.
- Direct runtime dependency: `requests`.
- Optional extras (declared in `pyproject.toml`, pinned in `requirements.lock`):
  - `PySocks` (`socks` extra) for **SOCKS5 proxy only**: `--proxy 127.0.0.1:10808`, `socks5://IP:PORT` or `socks5h://IP:PORT`. HTTP/HTTPS proxy types are intentionally deferred.
  - `playwright` + a local Chromium-based browser (Microsoft Edge verified) for optional PDF and live-verified browser fallback acquisition.
  - `pypdf` for PDF text extraction with `--extract-contents`.
  - `py7zr` for 7z extraction; `UnRAR.exe` / `unrar` local executable for RAR extraction; Python stdlib handles TAR/TAR.GZ/TGZ/TAR.BZ2/TAR.XZ and single-file GZ/BZ2/XZ. `pymupdf` (`pdf-ocr` extra, AGPL/commercial license) renders PDF pages for local Tesseract OCR.
  - `faster-whisper` (`media` extra) for local audio/video transcription using a cached model; `Tesseract` executable for local image OCR.
  - `customtkinter` (`gui` extra) for the modern desktop GUI.
- No system proxy changes are made. Direct connection is the default.

## Installation (Windows PowerShell)

```powershell
cd path\to\GPT-Full-Exporter
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.lock      # exact versions used for verification
python -m pip install --no-deps -e .            # installs the gpt-full-exporter entry point
# Or install extras declaratively:
# python -m pip install -e ".[all]"
```

`gpt-full-exporter` is installed into the environment's `Scripts` directory. If that directory is not on `PATH`, use:

```powershell
python -m gpt_full_exporter --help
# or the full path:
& "$env:LOCALAPPDATA\Python\pythoncore-3.14-64\Scripts\gpt-full-exporter.exe" --help
```

Linux/macOS:

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
gpt-full-exporter --help
```

### Standalone Windows portable build (code-signed)

A reproducible build script bundles the CLI and modern GUI as standalone Windows executables and a portable ZIP. The portable bundle is the current shipping form; **no installer is built in 0.4.0** (owner request — `installer.iss` is kept only for a later phase):

```powershell
powershell -ExecutionPolicy Bypass -File packaging\windows\build_windows.ps1 -Version 0.4.0
```

Outputs under `.private\dist\` (Git-ignored):

- `gpt-full-exporter.exe` — standalone console CLI
- `gpt-full-exporter-gui.exe` — standalone windowed GUI
- `GPT-Full-Exporter-portable.zip` — portable bundle with both EXEs, `README.txt` and the public signing certificate
- `GPTFullExporter-CodeSigning.cer` — public certificate of the local code-signing identity

**Authenticode code signing:** both EXEs are signed during the build by `packaging\windows\sign_portable.ps1` using a local self-signed code-signing certificate (`CN=GPT-Full-Exporter Local Code Signing`, SHA-256, RSA-3072, timestamped) and verified with `Get-AuthenticodeSignature` (`Status=Valid`). The script installs the certificate into the current user's `Root` and `TrustedPublisher` stores on this machine and exports only the public `.cer`. On another machine, import `GPTFullExporter-CodeSigning.cer` into `Root` + `TrustedPublisher` to make the signature trusted, or rebuild with a CA-issued certificate via `-CertThumbprint <thumbprint>`/`-CertSubject <subject>` for universal trust. A self-signed signature proves integrity and publisher name but does not by itself remove SmartScreen warnings on machines that do not trust the certificate.

The lightweight standalone exes bundle the core, GUI, `requests`, `PySocks`, `pypdf`, `py7zr` and `customtkinter`. Optional Playwright/PDF rendering, faster-whisper transcription and PyMuPDF PDF OCR are **not** bundled in the standalone exe; use a Python install with extras for those (or install extras alongside).

Offline/unit tests need no network and no optional browser:

```powershell
python -m unittest discover -s tests -v
```

## Quick start

```powershell
# Inspect without downloading asset bodies
python -m gpt_full_exporter scan "https://chatgpt.com/share/<share-id>" --json

# Export with default formats (json, md, html, txt, zip)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports

# Full export including a locally rendered PDF
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --name my-archive --formats json,md,html,txt,zip,pdf

# Through a local SOCKS5 proxy (ONLY SOCKS5 is supported; credentials are never stored)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --proxy 127.0.0.1:10808 --timeout 60
# equivalent explicit forms: --proxy socks5h://127.0.0.1:10808  or --proxy socks5://127.0.0.1:10808

# Select only images, or exclude specific asset ids / source ids / names
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --include-type image
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --exclude-type web_media --exclude-id asset-0003,blocked.txt

# Download only unrecognized/Other files or programs (unknown kind/category)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" `
  --output .\exports --include-type other

# Batch: one Share URL per line; blank lines and # comments ignored; duplicates skipped
python -m gpt_full_exporter batch --input .\authorized-share-links.txt --output .\exports `
  --formats json,md,html,txt,zip,pdf --proxy socks5h://127.0.0.1:10808

# Resume an interrupted or partial export (verified files are reused after SHA-256 check)
python -m gpt_full_exporter resume .\exports\<archive>\.state\state.json --proxy socks5h://127.0.0.1:10808
python -m gpt_full_exporter resume .\exports\<archive> --retry-failed --proxy socks5h://127.0.0.1:10808

# Optional derived extraction (originals untouched)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports --extract-contents
# Add local OCR and/or local cached audio/video transcription
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports `
  --extract-contents --ocr --transcribe-media --whisper-model small

# Render-only message/branch filter (raw JSON, normalized JSON, manifest and files remain complete)
python -m gpt_full_exporter export "https://chatgpt.com/share/<share-id>" --output .\exports `
  --include-branch <node-id> --exclude-node <node-id>

# Diagnostic: force the isolated browser fallback (verified live with Edge + SOCKS5)
python -m gpt_full_exporter scan "https://chatgpt.com/share/<share-id>" --browser-fallback-only --json

# Launch the modern desktop GUI (English UI)
python -m gpt_full_exporter gui --output .\exports
# or after installation: gpt-full-exporter-gui

# Independent offline verification of folder or ZIP
python -m gpt_full_exporter verify .\exports\<archive>
python -m gpt_full_exporter verify .\exports\<archive>.zip --json
```

Other flags: `--interactive` (TTY only; choose types, excluded ids, formats and archive name), `--include-node/--include-message/--include-branch`, `--exclude-node/--exclude-message/--exclude-branch`, `--ocr`, `--transcribe-media`, `--whisper-model`, `--browser-fallback-only`, `--dom-fallback-only`, `--pdf-engine msedge|chrome|chromium`, `--strict-verify/--no-strict-verify`, `--concurrency 1..16`, `--retries 0..10`, `--request-delay`, `--connect-timeout`, `--no-browser-fallback`, `--json`, `--log-level`.

### Message / branch render selection

- `--include-node` (aliases `--include-message`, `--include-branch`) takes node ids (comma-separated/repeatable). Each valid id selects the path from the conversation root to that node; with multiple ids the union of those paths is rendered. An off-path branch node therefore becomes the visible conversation (with its ancestor context).
- `--exclude-node` (aliases `--exclude-message`, `--exclude-branch`) removes the given node and all its descendants from rendered views. Exclusion wins over inclusion.
- Selection is **render-only**: raw `share-response.json`, `conversation.json`, manifest inventory, links and archived files are never filtered. The manifest/report record `selection.view` (including `activeNodeIds`, `removedSubtreeNodeIds` and warnings for unknown ids). Unknown ids produce `view_node_not_found` warnings.

### SOCKS5 proxy

Only a SOCKS5 proxy is supported now. Supply `IP/host` and `port` (`--proxy 127.0.0.1:10808` is treated as `socks5h://127.0.0.1:10808`, i.e. DNS is resolved through the proxy; `socks5://` is also accepted). HTTP/HTTPS proxy types are rejected with a clear message and are planned for later. Proxy credentials, if included, stay in memory and are never persisted in state/reports/logs. In the GUI use the **SOCKS5 proxy** IP/host and Port fields.

`--json` writes machine-readable JSON to stdout and keeps progress/logs on stderr. The application UI, CLI messages, docs and archive READMEs are English-only; conversation text in any language is preserved verbatim as source data.

## Formats

| Format | Artifact(s) | Notes |
|---|---|---|
| `json` | `conversation.json` | Normalized, lossless-oriented structure: all nodes, graph links, full raw message content, assets and counts. |
| `md` | `conversation.visible.md`, `conversation.md` | Visible main path vs. full archive view including hidden/tool/thought/off-path nodes and inventories. Local relative links replace resolved file references. |
| `html` | `conversation.html` | Self-contained offline viewer: inline CSS, no scripts, no iframes, no remote auto-load, escaped untrusted content, local media links. |
| `txt` | `conversation.txt` | UTF-8 readable plain text (not a replacement for raw/normalized data). |
| `zip` | sibling `<archive-name>.zip` | Built streaming, ZIP64-aware, excludes `.state/` and `.work/`, verified by reopening and comparing every entry. |
| `pdf` | `conversation.pdf` | Optional. Rendered from `conversation.html` with local Playwright + Edge/Chrome/Chromium, with network requests blocked. If unavailable it fails honestly without blocking the archive. |

The default formats are `json,md,html,txt,zip`; add `pdf` explicitly to request PDF. The default archive name is the sanitized conversation title (or Share ID); collisions get stable numeric suffixes and never overwrite existing output.

## Archive layout

```text
<archive-name>/
  README.md                       usage/privacy guide generated for this archive
  conversation.json               normalized structure
  conversation.visible.md         visible main path
  conversation.md                 extended view (all accessible nodes, branches, hidden/tool details, inventory)
  conversation.html               safe offline viewer
  conversation.txt                readable plain text
  conversation.pdf                optional
  manifest.json                   complete asset inventory + statuses + hashes + raw metadata
  links.json                      link/media/file references with node mapping
  report.json / report.md         machine/human completeness report, coverage, limitations
  verification.json               last independent verification result
  checksums.sha256                SHA-256 of all archive files (itself excluded)
  raw/share-response.json         exact public JSON response bytes (or documented derived JSON when raw was not available)
  raw/page.html                   kept only when useful and small enough; see notes below
  raw/sources-index.json          acquisition methods, attempts, timestamps, hashes, parser version
  files/uploaded|generated|other/ original files, untouched
  assets/external-media/images/   displayed web media variants (full/thumbnail/search_thumbnail)
  assets/inline/                  decoded data: URLs
  extracted/                      only with --extract-contents (derived copies)
  logs/export.log                 sanitized run log
  .state/state.json               resume state (excluded from checksums/ZIP)
```

### Raw vs normalized vs derived

- `raw/share-response.json` is the exact response body when `exactServerBytes=true` (method `structured_public_api`). If acquisition fell back to embedded HTML or browser state, the JSON is a documented re-serialization (`exactServerBytes=false`) and is clearly labeled.
- Public page HTML snapshots larger than 1 MB that contain only the multi-megabyte app shell and no embedded conversation state are **omitted** (`page_snapshot_omitted` warning; hash/bytes recorded in `raw/sources-index.json`). This is intentional to avoid bloat without evidentiary value. Small/meaningful pages and pages needed for embedded-state acquisition are kept.
- `files/` and `assets/` bytes are never converted, resized, truncated or re-encoded. Derived extraction output lives only under `extracted/`.
- The public Share API's JSON contains volatile fields (for example a synthetic root placeholder node id). Bytes are archived exactly as received for that request; a later request may differ slightly. The independent audit compares semantic content, raw file hash vs manifest, and asset bytes.

## Result status and exit codes

| Result status | Meaning |
|---|---|
| `complete_within_discovered_scope` | Every selected asset in the discovered public-share scope is verified. This does **not** claim completeness of private, deleted, redacted or hidden-by-source content. |
| `partial` | At least one selected asset is `unavailable`, `failed`, `partial` or `reference_only`, the export was cancelled, or all assets were excluded by selection. |
| `unavailable` | Reserved for acquisition-level unavailability when no archive can be built. |
| `failed` | Recoverable archive not produced; state/report are preserved when possible. |

CLI exit codes: `0` complete within discovered scope, `2` partial/unavailable/coverage limitation, `1` fatal error, `3` invalid input/arguments, `130` cancelled (state preserved).

Selection exclusions never count as verified. If all selected assets verify, the result is complete *within the selected scope* and `excluded_by_user_scope` is listed as a limitation. Result definitions are also embedded in `report.json`.

### Coverage formulas

- `assetCoverage = verified_selected_assets / selected_assets`
- `downloadableAssetCoverage = verified_selected_downloadable_assets / selected_downloadable_assets` (`reference_only` excluded from the denominator)
- `knownByteCoverage = sum(actual bytes of verified selected assets with a declared size) / sum(declared bytes of selected assets with a known size)`; `null` when no selected asset has a declared size. Web media often has no declared size at discovery and is excluded from both numerator and denominator.

The denominator is always the discovered public snapshot, never the private account's full history.

## Selection

- `--include-type` / `--exclude-type`: kind or category names, singular or plural, comma-separated and repeatable. Examples: `image`, `video`, `audio`, `document`, `archive`, `text`, `code`, `uploaded`, `generated`, `web_media`, `inline`, `file`, `media`, `web`, and **`other`** (unrecognized files/programs: `kind=unknown/other` or `category=other`, downloaded byte-for-byte).
- `--include-id` / `--exclude-id`: asset ids (`asset-0003`), source file ids, original names, or sandbox basenames; comma-separated and repeatable.
- Include filters are OR-ed; exclude filters win. Unknown id tokens produce `selection_id_not_found` warnings.
- Every excluded asset remains in `manifest.json` with `status=excluded_by_user` and is not downloaded. No hidden download of excluded originals occurs.

Render selection (messages/branches) is implemented via `--include-node` / `--exclude-node` aliases. It is render-only: the full graph and all assets stay in JSON/manifest. Asset selection controls actual file downloads; excluded assets are never downloaded. See [Known issues](docs/known-issues.md).

## Verification

`verify <folder-or-zip>` reads only files on disk and checks:

- required documents and declared outputs exist;
- SHA-256 of every file listed in `checksums.sha256`, completeness of that list;
- manifest schema version, raw snapshot size/SHA-256 against the manifest, normalized/raw hash consistency;
- every verified asset exists, its actual size and SHA-256 match, and source-declared size matches when present;
- non-verified assets have no unexpected file on disk;
- report counts agree with manifest; result status is valid;
- Markdown/HTML local links resolve inside the same archive (URL-decoded, path-escape checked);
- HTML contains no `<script>`, iframe/object/embed, event-handler attributes, `javascript:` URIs, remote auto-loaded resources or CSS `url(http...)`;
- for ZIP targets: archive integrity/CRC, safe extraction to a temporary directory, and re-running the same manifest/checksum/local-link/HTML checks on the extracted contents.

## Security and privacy summary

- Local-first: no telemetry, no cloud, no third-party conversions, no external AI/OCR/transcription services. OCR uses a local Tesseract executable; transcription uses a local/cached faster-whisper model and local ffmpeg decoding; 7z uses `py7zr`; RAR uses a local `UnRAR` executable.
- Only the provider host and public media hosts are contacted; **only SOCKS5** proxy is supported for routing (`IP:PORT`, `socks5://` or `socks5h://`). HTTP/HTTPS proxy types are deferred and rejected with a clear message.
- Scan, normalize, render, archive creation and verification never require a proxy; proxy configuration changes transport only and never modifies system settings.
- Only provider APIs and public media hosts are contacted. Provider requests carry a random guest `oai-did` cookie; external/CDN requests use a separate cookie-less session and never receive provider cookies or `Authorization`.
- Signed download URLs are used only for the requested resource, never written to logs/reports (redacted), and are re-resolved through the normal Share file endpoint if expired.
- SSRF policy blocks non-HTTPS outbound URLs, credentials in URLs, localhost, private/link-local/metadata IPs and hostnames resolving to non-public addresses; every redirect is re-validated. Limitation: DNS is resolved before connecting, so a determined DNS-rebinding attacker remains a residual risk; this is documented in [Security & privacy](docs/security-privacy.md).
- Untrusted input (conversation JSON, HTML, Markdown, filenames, archives) is escaped or sanitized; no `eval`, no script execution, no automatic opening/executing of downloaded files.
- Raw archives contain the conversation's own data; treat them as private. Use `.private/` or another ignored location; never commit real exports.

## Troubleshooting

| Symptom | Meaning / action |
|---|---|
| `source_safety_check_failed` | The Share endpoint refused a download URL for that file (source policy). It is recorded `unavailable`, never counted as success. Nothing to fix locally. |
| `source_internal_error` | Source returned an internal error while resolving the file. Marked retryable; later `resume --retry-failed` may retry it. |
| `file_not_found` / HTTP 404/410 | File is not exposed by the Share snapshot. Recorded, not downloaded. |
| `reference_only` / `sandbox_path_without_file_id` | The message shows a `sandbox:` link but the public snapshot exposes no file id or download identity. The link/status is preserved; the file is not claimed. |
| `page_snapshot_omitted` | Public page HTML was a multi-MB app shell without embedded state; omitted intentionally. |
| `pdf` failed with `pdf_engine_unavailable` | Playwright or a Chromium-based browser is missing. Install `.[pdf]` (Playwright) and Edge/Chrome, or omit `pdf`; other formats are unaffected. |
| `proxy` rejected | Only SOCKS5 is supported. Use `--proxy IP:PORT` (e.g. `127.0.0.1:10808`), `socks5://IP:PORT` or `socks5h://IP:PORT`; install `.[socks]` (`PySocks`). HTTP/HTTPS proxy types are planned for later. |
| GUI does not open / missing customtkinter | Install the GUI extra: `python -m pip install -e ".[gui]"` (or `pip install customtkinter`), then run `python -m gpt_full_exporter gui`. |
| OCR skipped (`ocr_engine_missing`) | Install local Tesseract (Windows default path `C:\Program Files\Tesseract-OCR\tesseract.exe` is auto-detected; or set `GFE_TESSERACT` / `--ocr` with Tesseract on PATH). Additional languages go in Tesseract `tessdata`; set `GFE_TESSERACT_LANG`. |
| Transcription skipped (`whisper_model_not_cached`) | The local faster-whisper model is not in the Hugging Face cache. Pre-download the chosen `--whisper-model` while online, or set `GFE_WHISPER_ALLOW_DOWNLOAD=1` for an explicit model download (no conversation data is uploaded; only the model is fetched). |
| 7z / RAR extraction skipped or blocked | 7z needs `py7zr` (`.[7z]`); RAR needs a local `UnRAR.exe`/`unrar` (WinRAR default path is auto-detected; or set `GFE_UNRAR`). TAR/GZ/BZ2/XZ use Python stdlib. Encrypted/unsafe/oversized archives are blocked and originals stay untouched. |
| PDF OCR skipped/partial | `--ocr` on PDFs needs `pymupdf` (`.[pdf-ocr]`, AGPL/commercial) plus local Tesseract. Pages beyond `GFE_PDF_OCR_MAX_PAGES` (default 200) are skipped and `ocrTruncated` is set. |
| Resume says state directory missing | State stores absolute paths for reference, but a moved archive can be resumed from its new `.state/state.json`; the state file's own folder is authoritative. |
| Antivirus/browser warns about `conversation.html` | The viewer is static and script-free, but downloaded files/links may be dangerous. Original uploaded HTML/EXE/etc. are archived only and never opened automatically. |
| Windows SmartScreen warns about the EXE | The portable EXEs are Authenticode-signed with a local self-signed certificate (`CN=GPT-Full-Exporter Local Code Signing`); this machine trusts it, other machines need `GPTFullExporter-CodeSigning.cer` imported into `Root`/`TrustedPublisher`, or rebuild with a CA-issued certificate. |

## Documentation

- [Architecture](docs/architecture.md)
- [ADR 0001 — language and dependencies](docs/adr/0001-language-and-dependencies.md)
- [Desktop GUI (Phase 2)](docs/gui.md)
- [Data formats, schemas and status model](docs/formats/schemas.md) (machine schemas in [`schemas/`](schemas/))
- [ChatGPT Share provider notes](docs/providers/chatgpt-share.md)
- [Testing and independent live audit](docs/testing.md)
- [Security and privacy](docs/security-privacy.md)
- [Known issues and limitations](docs/known-issues.md)
- [Windows portable build and code signing](packaging/windows/build_windows.ps1) / [signing script](packaging/windows/sign_portable.ps1)
- [Phase 2 / Phase 3 roadmap and Core API contract](docs/phased-roadmap.md)
- [Requirements matrix](docs/requirements-matrix.md)
- [Dependency and license inventory](docs/dependency-inventory.md) / [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
- [Changelog](CHANGELOG.md)
- Synthetic, publishable example archive: [`examples/synthetic-export/`](examples/synthetic-export/)
- Runnable API examples: [`examples/api_demo.py`](examples/api_demo.py), [`examples/offline_synthetic_demo.py`](examples/offline_synthetic_demo.py)

## License

GPT-Full-Exporter is **free to use**. No fee, paid tier, or commercial license is required. Third-party dependencies remain under their own licenses (see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)).
