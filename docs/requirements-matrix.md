# Requirements matrix (Phase 1 + 0.2.0 extensions)

Status vocabulary: **Verified** (implemented and tested, including live where applicable), **Implemented not fully tested**, **Partial**, **Not implemented**, **Blocked**.

| Requirement | Status | Evidence / path / limitation |
|---|---|---|
| Core extraction engine + CLI | Verified | `src/gpt_full_exporter/`, `cli.py`; offline suite + live exports. |
| Language/tech choice with ADR | Verified | `docs/adr/0001-language-and-dependencies.md`; Python 3.10+ with `requests`. |
| Share URL validation/canonicalization/rejections | Verified | `url_policy.py`; `UrlPolicyTests`; live accepts only canonical public Shares. |
| Structured public acquisition | Verified | `http_client.fetch_share_raw`, `share_provider.acquire_share`; all 5 Phase 1 live exports `structured_public_api`, exact raw bytes. |
| HTML embedded-state fallback | Verified (synthetic) | `parse_html_share_state`; `test_html_embedded_state_fallback`, large embedded page test. |
| Browser fallback | **Verified live (0.2.0)** | `--browser-fallback-only` with Edge + SOCKS5: `method=browser_state`, 115 nodes/11 assets, `.private/extra2/browser-fallback-scan.json`; forced path unit test. |
| DOM fallback | Implemented not fully tested | Limited visible-text DOM mapping; warning `dom_fallback_used`, snapshot `exactServerBytes=false`. |
| Offline/import adapter (arbitrary external JSON) | Not implemented | Resume works from an archive's own raw snapshot/state only. |
| Conversation graph: all nodes, path, branches | Verified (branch via synthetic; live branches 0) | `graph.py`; branch and malformed graph tests; live nodes 173/115/621/115/101 matched. |
| Visible messages vs structural/interim/tool/thought counts | Verified | `graph.py`; all 5 audit text checks passed (0 missing). |
| Exact text/Unicode/Markdown/tables/code preservation | Verified | `rendering.py`, `markdown_safe.py`; audit text checks; live Persian/English; GUI handles Persian. |
| Unknown content types preserved | Verified (synthetic; live unknown count 0) | `normalize.py`; `test_unknown_content_not_dropped_from_normalized`. |
| Raw snapshot with bytes/SHA-256/provenance | Verified | `raw/share-response.json`, `sources-index.json`, `manifest.raw`; verifier raw checks + tamper test. |
| Normalized JSON (versioned, traceable) | Verified | `conversation.json`; schemas in `schemas/`; schema doc. |
| File discovery from attachments/references/parts/execution/sandbox | Verified | `discovery.py`; 49 live file identities + 2 reference-only. |
| File downloads variety, duplicates, unknown ext, zero-byte | Verified where source permits | 19 live files verified (PDF/DOCX/HTML/MD/ZIP/WebP/MP4); 30 unavailable at source recorded; zero-byte/unknown ext synthetic test. |
| Web media discovery/variants/download | Verified | 313 live web-media variants verified and byte-matched; synthetic tests. |
| Inline `data:` extraction | Verified (synthetic) | fixture inline PNG hash/verification; not present in live supplied samples. |
| Ordinary links recorded, not crawled | Verified | `links.json`; synthetic assertions; live links. |
| Sandbox links handled as reference-only when no identity | Verified | 2 live reference-only recorded; synthetic tests. |
| Status honesty: discovery/reference/resolved/bytes/verified | Verified | Status model + manifest/report; audit consistency. |
| Source failures recorded (safety/internal/404/auth/429/5xx) | Verified | Error mapping; unit/integration; live safety/internal/404 cases. |
| Streaming download, bounded memory | Verified | Streaming chunks; live files up to ~69 MB; no multi-GB stress test. |
| Resume / Range / cancel / moved archive | Verified | Range 206, no-Range restart, cancel→resume, moved archive resume tests; live moved resume. |
| Retry-After / backoff / bounded retries | Verified | 429/503 tests; code. |
| Signed URL refresh path | Implemented, expiry not fault-injected live | `downloader` refreshes once on 401/403/404/410; tests cover status mapping. |
| Size/hash validation, HTML error detection, content sniffing | Verified | Tests size mismatch, HTML page for image/document, hash checks. |
| Disk-full preflight | Partial | Preflight exists; no real disk-full fault injection. |
| Message/branch selection for output | **Verified (0.2.0)** | `ViewSpec`/`resolve_view`; `--include-node/--include-branch`, `--exclude-node/--exclude-branch`; render-only tests (include branch, exclude subtree, unknown warning, resume preserves view); raw/normalized/manifest stay complete. |
| Optional extraction: ZIP/DOCX/PDF/text | Verified | Live extraction on sample (ZIP + 2 PDFs, images skipped without OCR); tests. |
| 7z extraction (`py7zr`) | **Verified** | Unit tests valid + compression-bomb blocked; Windows and WSL Linux (after pip install py7zr). |
| RAR extraction (`UnRAR`) | **Verified on Windows** | Unit test creates RAR with local WinRAR and extracts with UnRAR; skipped on WSL (no unrar installed). |
| Local OCR (`--ocr`, Tesseract) | **Verified live + synthetic** | 4/4 uploaded WebP OCR outputs in live extraction; synthetic PNG OCR test passes Windows + WSL (Tesseract installed). Persian OCR needs `fas` traineddata + `GFE_TESSERACT_LANG`. |
| Audio/video transcription (`--transcribe-media`) | **Verified live + test** | Local TTS WAV transcribed by cached faster-whisper small on Windows (2 segments, en); optional test; WSL test skipped if engine/model not installed. |
| Optional extraction excludes OCR/PDF-page OCR/TAR etc. | Documented | Unsupported types reported `skipped`; no silent drop. |
| Path/filename safety, collisions, no overwrite | Verified | Sanitizer/allocator tests; Windows/Persian paths. |
| Batch multi-link isolation | Verified | Test + live batch 5 links (same counts, unique dirs, all verify ok). |
| Asset selection by type/category/id/name | Verified | Tests + live images-only selection (4 verified, 7 excluded, complete, exit 0). |
| Interactive CLI | Implemented not fully tested | Non-TTY guard tested; TTY interactive flow not automated; view selection via flags. |
| Modern desktop GUI (Phase 2) | **Verified live (0.2.0)** | CustomTkinter dashboard `gui.py`; GUI tests (controller + smoke); live automation scanned and exported a Share through the UI (7 verified/4 unavailable), screenshot `.private/gui-run/gui-screenshot.png`; `docs/gui.md`. No installer/auto-update/RTL mirroring. |
| Pause / Resume / Cancel | **Verified** | `pause_event` cooperative hold test; GUI live scan/export; cancel→resume test. |
| Proxy | **SOCKS5 only — Verified live**; HTTP/HTTPS Not implemented (deferred) | CLI `IP:PORT`/`socks5://`/`socks5h://` live used in exports/OCR/GUI/browser fallback; GUI IP/port fields; tests reject HTTP/HTTPS; proxy credentials redacted; `docs/security-privacy.md`. |
| Formats JSON/MD/HTML/TXT/ZIP/PDF | Verified | 5 Phase 1 live archives all formats `ok`; PDF pages/text via pypdf; HTML safety/local links; ZIP audit. |
| Offline HTML safety | Verified | `markdown_safe.py`/`rendering.py`; tests; verifier + audit. |
| Independent offline `verify` | Verified | Folder/ZIP verification + tamper tests including raw snapshot; live 5/5 folder+ZIP exit 0. |
| Report completeness/counts/coverage/limitations | Verified | `report.json`/`report.md`; audit consistency; coverage test. |
| English + Persian docs/CLI/GUI/i18n | Verified | Bilingual READMEs, `i18n.py`, `--locale fa`, GUI toggle, `GUI_TEXT` key-parity test, live Persian content; deeper log lines English. |
| Security: SSRF/redirect/TLS, cookie isolation, redaction, untrusted input, archive safety | Verified with documented residual DNS-rebinding risk | `url_policy.py`, tests, cookie test, 7z/ZIP bomb tests; `docs/security-privacy.md`. |
| Local-first / no telemetry / no cloud conversion | Verified by inspection | No telemetry; OCR/transcription/7z/RAR local; network only provider/media. |
| Structured events with versioned schema | Verified | `events.py`; progress/scan/export/GUI uses callbacks; schema docs. |
| Core API without CLI | Verified | `pipeline.scan_share/export_share/resume_export/batch_export`, `verify_archive`; `examples/offline_synthetic_demo.py`; new `view`, `pause_event`. |
| Per-link independent live differential audit (Phase 1) | Verified (5/5 pass, 0 mismatches) | `tools/live_audit.py`; `.private/audit-final/summary.md`, `.private/final-report/comparison.md`; code 0.1.0 acceptance record. |
| Linux test | **Verified via WSL Kali (0.2.0)** | 69 tests: OK with 3 environment skips (no RAR tools, no cached Whisper/Windows SAPI, no customtkinter); 7z + OCR tests passed on Linux after installing optional py7zr/Tesseract. |
| macOS | Not tested (low priority per current instruction) | Portable Python code; not verified. |
| Phase 3 Chrome/Firefox extensions | Not implemented (contract only) | `docs/phased-roadmap.md`. |
| Dependency lock/inventory/license notices | Verified | `requirements.lock`, `docs/dependency-inventory.md`, `THIRD_PARTY_NOTICES.md`, `pyproject.toml`. |
| Sample synthetic archive | Verified | `examples/synthetic-export/` (regenerated with 0.2.0); `verify_archive` ok. |
| License | Free to use | `pyproject.toml`, READMEs, notices updated; no paid tier. |
