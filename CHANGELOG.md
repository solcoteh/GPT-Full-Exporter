# Changelog

All notable changes to GPT-Full-Exporter are documented here. The project follows a pragmatic SemVer for the Phase 1 line; schema identifiers are versioned separately (`gpt-full-exporter.*.v1`).

## [0.3.0] — 2026-12-31 — English-only, deep extraction, live DOM fallback, Windows packaging

### Added

- **English-only product**: removed Persian/RTL localization (`README.fa.md`, archive `README.fa.md`, `--locale` option, GUI language toggle, Persian GUI catalog, RTL auto-detection). The offline HTML is always `lang="en" dir="ltr"`; source conversation text in any language is still preserved verbatim.
- **Archive extraction**: safe `TAR`, `TAR.GZ/TGZ`, `TAR.BZ2/TBZ2`, `TAR.XZ/TXZ` and single-file `GZ/BZ2/XZ` extraction using Python stdlib, with path-traversal/symlink/size/depth/ratio protections.
- **Nested archive recursion**: bounded recursive extraction of nested `.zip`, `.7z`, `.rar`, `.tar*`, `.gz`, `.bz2`, `.xz` archives up to `--max-extract-depth`, in any combination (e.g. 7z inside ZIP, ZIP inside TAR.GZ).
- **PDF page OCR**: local PyMuPDF rendering + Tesseract OCR (`--ocr`) writes `ocr.txt`, reporting `ocrPages`/`ocrChars`/`ocrTruncated`; `GFE_PDF_OCR_MAX_PAGES` cap (default 200).
- **Live DOM fallback verified**: `--dom-fallback-only` diagnostic mode; browser adapter now scrolls lazy/virtualized pages, reads `<li data-message-role>` turns, strips no data, and `_dom_to_minimal_conversation` bug (bad initial child id) fixed. Live run: `method=dom_fallback`, 43 nodes, 0 assets, warning `dom_fallback_used`.
- **Windows packaging**: `packaging/windows/build_windows.ps1`, PyInstaller entry points, Inno Setup `installer.iss`; builds standalone `gpt-full-exporter.exe`, `gpt-full-exporter-gui.exe`, portable ZIP and `GPT-Full-Exporter-Setup-0.3.0.exe` (with Inno Setup).
- **Dependency security**: installed `pip-audit`; upgraded `urllib3` 2.7.0→2.8.0 and `certifi` 2026.7.22→2026.10.18 fixing 5 advisories; `pip-audit -r requirements.lock` now reports no known vulnerabilities. Added `pymupdf` pin for optional PDF OCR.

### Fixed / changed

- `_dom_to_minimal_conversation` previously referenced `dom-node-0` instead of `dom-node-0000` and always raised `KeyError`, causing DOM fallback to report "no usable conversation data". Fixed and covered by unit test.
- `PathAllocator.abs_path` storage race fix from 0.2.0 retained.
- Version bumped to 0.3.0; schema IDs remain v1 (additive extraction fields only).
- Tests expanded to cover TAR/GZ/BZ2/XZ, tar traversal/symlink/bomb, nested 7z-in-ZIP, PDF OCR, DOM fallback builder, English-only CLI/GUI behavior.

## [0.2.0] — 2026-12-31 — Phase 2 GUI + local extraction and render selection

### Added

- **Modern desktop GUI** (`gpt_full_exporter/gui.py`, command `gpt-full-exporter gui` / `gpt-full-exporter-gui`) built with optional `customtkinter`: dark navy/violet/cyan dashboard, multi-link scan, inventory table with search/category filters and checkbox cells, formats/options/SOCKS5 fields, live progress/speed, cooperative pause/resume, cancel, resume-from-state, verify and open folder/report/ZIP. Live-verified with a real Share through the actual UI; screenshot/evidence kept privately.
- **Render-only message/branch selection**: `--include-node`/`--include-message`/`--include-branch` and `--exclude-node`/`--exclude-message`/`--exclude-branch`; `ViewSpec`/`resolve_view` in `selection.py`; unknown node warnings; `selection.view` recorded in manifest/report; raw JSON, normalized JSON, manifest inventory and files stay complete. Applied to MD/HTML/TXT/PDF.
- **Local OCR** for verified images via a local Tesseract executable (`--ocr`, `GFE_TESSERACT`, `GFE_TESSERACT_LANG`); writes `extracted/<assetId>/ocr.txt`; missing engine reports `ocr_engine_missing`.
- **Local audio/video transcription** via cached `faster-whisper` (`--transcribe-media`, `--whisper-model`), decoding with local ffmpeg/`imageio-ffmpeg` (or pure WAV fallback), writing `transcript.txt` + `transcript.json`; model is not downloaded implicitly unless `GFE_WHISPER_ALLOW_DOWNLOAD=1`; missing cache reports `whisper_model_not_cached`.
- **7z extraction** via `py7zr` and **RAR extraction** via local `UnRAR.exe`/`unrar` (`GFE_UNRAR`), with the same safe-archive preflight (path traversal, symlinks, encryption, duplicate entries, file/byte budgets, compression ratio) and staging-dir sanitization as ZIP.
- **SOCKS5-only proxy feature**: CLI `--proxy IP:PORT`, `socks5://IP:PORT` or `socks5h://IP:PORT`; GUI IP/host + port fields. HTTP/HTTPS proxy schemes are rejected with an explicit message and deferred. `socks5h` resolves DNS through the proxy.
- **Live-verified browser fallback**: `--browser-fallback-only` diagnostic mode skips API+HTML and forces the isolated Playwright context; live run returned `method=browser_state`, 115 nodes and 11 assets. Browser adapter + SOCKS5 proxy work together.
- **Linux verification via WSL Kali**: offline suite executed in WSL (see `docs/testing.md` for pass/skip details); 7z/OCR tests passed on Linux after installing optional local packages.
- Cooperative `pause_event` support in the downloader and `export_share`/`resume_export` for GUI pause/resume; `force_browser_fallback` config hook.
- New tests for view selection, pause/resume, forced browser fallback wiring, GUI controller + Tk/CustomTkinter smoke, 7z extraction/bomb, RAR extraction (skip when tools unavailable), OCR, transcription (when cached model/SAPI available), and SOCKS5-only validation.

### Fixed

- Concurrent downloads could rarely fail with `ValueError: Path escapes export root` on Windows/Python 3.14 because `PathAllocator.abs_path` called `Path.resolve()` while sibling threads were creating directories; the allocator now resolves the root once and uses pure lexical normalization + `commonpath` containment with no per-call filesystem resolution. Regression test `test_allocator_abs_path_is_concurrency_safe` plus repeated full-suite runs.
- Generic unexpected download errors now include the exception detail (redacted) in `reason`/`download.error` instead of only the exception class name.
- Mock HTTP server closes each connection after one request to avoid Windows loopback keep-alive races in tests.

### Changed

- Default version bumped to 0.2.0 (schema IDs remain v1; additive `selection.view` and extraction fields).
- Test-friendly HTTP mock now closes each connection after one request, removing rare Windows loopback keep-alive resets during the full suite.
- GUI replaced the initial plain Tkinter layout with the modern CustomTkinter dashboard; the first plain layout was only a scratch UI during development.

## [0.1.0] — 2026-12-31 — Phase 1

### Added

- Python package `gpt_full_exporter` and CLI `gpt-full-exporter` (`scan`, `export`, `batch`, `resume`, `verify`).
- Public ChatGPT Share acquisition: structured public API (primary), HTML embedded-JSON parser, optional isolated Playwright browser fallback + minimal DOM fallback.
- Graph-aware conversation normalization: all nodes, current path, off-path branches, hidden/preamble/tool/thought/recap/unknown message handling, cycle-safe traversal, separate counts.
- Dynamic asset discovery:
  - uploaded/generated files from attachments, content references, asset pointers, execution outputs, file lists and sandbox links;
  - web-media variants from image widgets (`content_url` + `thumbnail_url`), search-result thumbnails and nested content references;
  - inline `data:` images;
  - ordinary links registry (not crawled).
- Streaming downloader with bounded concurrency, Range resume (ETag/Last-Modified/Content-Range validation), atomic promotion, SHA-256 while streaming, magic-byte/kind validation, HTML-error-page detection, retry/backoff/jitter, `Retry-After`, disk-space preflight.
- Honest status model and reporting: `verified`, `unavailable` (with source reason), `reference_only`, `partial`, `failed`, `excluded_by_user`; JSON/Markdown reports with coverage formulas and result status definitions.
- Formats: raw JSON snapshot, normalized JSON, visible/full Markdown, safe offline HTML, TXT, verified ZIP (ZIP64-aware, streaming) and optional PDF via local Playwright/Edge/Chrome/Chromium.
- Optional `--extract-contents`: safe ZIP extraction, DOCX text, PDF text (`pypdf`), text-like files; zip-slip, symlink, encrypted-entry, depth/file/byte budgets and compression-bomb checks.
- Selection by type/category/id/name; batch with duplicate/invalid handling and per-item isolation; interactive TTY mode; resume with `--retry-failed`; portability when an archive folder is moved.
- Independent offline `verify` for folders and ZIPs: checksums, manifest/report/raw consistency, asset sizes/hashes, local links, HTML safety, ZIP integrity.
- English/Persian CLI messages and archive READMEs; English and Persian repository docs; JSON Schemas; synthetic example archive; runnable Core API examples.
- Offline test suite: 50 tests (20 unit, 23 integration with a real local mock HTTP server, 7 CLI contract tests).
- Independent live differential audit tool `tools/live_audit.py` that does not import the exporter.

### Fixed during live acceptance / review (highlights)

- Raw snapshot verification now reads `manifest.raw` (or `rawSnapshot`) and checks size/SHA-256 (regression test added).
- Resume uses the state file's own directory so a moved archive folder resumes correctly; state `exportDir` is updated.
- Large app-shell page HTML (>1 MB, no embedded state) is omitted with warning/attempt record instead of bloating archives; large pages carrying embedded state are kept.
- Source `internal_error` maps to retryable `source_internal_error`; `resume --retry-failed` retries it.
- Thought summaries *and* bodies are retained in full Markdown text; normalized nodes use `null` content for missing-message placeholder nodes.
- `knownByteCoverage` numerator only includes verified assets with a known declared size; formula text corrected.
- Document-kind assets reject HTML login/error pages served with HTTP 200.
- Page redirect loops/too many redirects raise a clear acquisition error with bounded requests.
- Verification/HTML local-link checks decode percent-encoded paths; audit handles sandbox status annotations in text canonicalization.
- Search/API volatile placeholder root ids documented as source non-determinism; raw bytes are archived per request and independently compared semantically.

### Known limitations (see docs/known-issues.md)

- Source may refuse files (`source_safety_check_failed`, `source_internal_error`, 404); these are recorded, not downloaded.
- Message/branch-level render selection and arbitrary offline import are not implemented.
- Browser/DOM fallback acquisition is implemented but not live-verified; live supplied Shares had no branches/unknown types, so those paths are synthetic-verified only.
- HTTP proxy was implemented/validated but live verification used SOCKS5h (superseded in 0.2.0: SOCKS5-only feature, HTTP/HTTPS deferred); Linux/macOS not tested in this round.
- OCR/audio transcription and non-ZIP archive extraction are not implemented.
- Product license set to **Free to use** (no fee or paid tier required). No commit/push/release was made as part of this work.
