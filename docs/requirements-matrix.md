# Requirements matrix (0.4.0 — Phase 1 + Phase 2 + completion pass)

Status vocabulary: **Verified**, **Implemented not fully tested**, **Partial**, **Not implemented**, **Blocked**.

| Requirement | Status | Evidence / path / limitation |
|---|---|---|
| Core extraction engine + CLI | Verified | `src/gpt_full_exporter/`, `cli.py`; 74 offline tests + live runs. |
| Language/tech choice with ADR | Verified | `docs/adr/0001-language-and-dependencies.md`; Python 3.10+, `requests`. |
| English-only UI/docs/CLI (no Persian/RTL) | **Verified (0.3.0)** | Removed `README.fa.md`, archive `README.fa.md`, `--locale` options, GUI toggle, Persian catalog, RTL auto-detection; HTML always `lang="en" dir="ltr"`; tests assert `--locale` rejected and single English GUI catalog; repo scanned for Persian UI strings/characters. Source message text in any language remains lossless. |
| Share URL validation/canonicalization/rejections | Verified | `url_policy.py`; `UrlPolicyTests`; live canonical public Shares. |
| Structured public acquisition | Verified | `http_client.fetch_share_raw`, `share_provider.acquire_share`; live exact raw bytes. |
| HTML embedded-state fallback | Verified (synthetic) | `test_html_embedded_state_fallback`, large embedded page test. |
| Browser fallback (browser_state) | Verified live | `--browser-fallback-only` with Edge + SOCKS5: `method=browser_state`, 115 nodes/11 assets. |
| DOM fallback | **Verified live (0.3.0)** | `--dom-fallback-only` with Edge + SOCKS5: `method=dom_fallback`, 43 nodes, 0 assets, warning `dom_fallback_used`; fixed `dom-node-0000` builder bug + unit test. Limited to visible text; no metadata/files. |
| Offline/import adapter (arbitrary external JSON) | Not implemented | Resume works from an archive's own raw snapshot/state only. |
| Graph: nodes, path, branches, malformed graph | Verified (branch via synthetic; live branches 0) | `graph.py`; branch/cycle/missing-parent tests; 0.1.0 live nodes 173/115/621/115/101 matched; 0.4.0 7-Share run 1,119 nodes matched against the independent reference. |
| Message/thought/tool/hidden/unknown preservation | Verified | `graph.py`/`normalize.py`; audit text checks; unknown-type fixture; thought bodies fixed. |
| Raw snapshot bytes/SHA-256/provenance | Verified | `raw/share-response.json`, `sources-index.json`, `manifest.raw`; verifier raw checks + tamper test. |
| Normalized JSON + schemas | Verified | `conversation.json`, `schemas/*.schema.json`, `docs/formats/schemas.md`; 0.3.0 additive fields; 0.4.0 schema unchanged. |
| File discovery + download (where source permits) | Verified | 0.1.0: 49 live file identities, 19 verified, 30 unavailable; 0.4.0: 52 identities, 17 verified (byte/SHA-256 matched), 35 unavailable-at-source; synthetic duplicates/zero-byte/unknown-ext tests. |
| Web media discovery/variants/download | Verified | 0.1.0: 313 live variants; 0.4.0: 68 live variants verified + byte/SHA-256 matched independently. |
| Inline data URL extraction | Verified (synthetic) | Fixture inline PNG. |
| Links registry (not crawled) | Verified | `links.json`; synthetic tests. |
| Sandbox reference-only handling | Verified | 2 live reference-only items in the 0.4.0 7-Share run (from unmatched sandbox links, other sandbox links matched file ids); synthetic tests. |
| Source error mapping (safety/internal/404/auth/429/5xx) | Verified | Error tests + live unavailable cases. |
| Streaming, bounded memory, Range resume, cancel, pause | Verified | Range/no-Range/cancel/pause tests; live files up to ~69 MB; **fixed concurrency path bug** in `PathAllocator.abs_path` with 8-thread regression test. |
| Retry/backoff/Retry-After | Verified | 429/503 tests. |
| Render-only message/branch selection | Verified | `ViewSpec`/`resolve_view`; include branch/exclude subtree/unknown warning/resume tests; raw/normalized/manifest remain complete. |
| ZIP/DOCX/PDF/text extraction | Verified | Live ZIP + 2 PDFs; tests; zip-slip/bomb blocked. |
| 7z extraction (`py7zr`) | Verified | Valid + bomb tests on Windows & WSL Linux. |
| RAR extraction (`UnRAR`) | Verified on Windows; skipped on WSL (tool absent) | WinRAR fixture extraction test; encrypted/unsafe blocked. |
| TAR/TAR.GZ/TGZ/TAR.BZ2/TBZ2/TAR.XZ/TXZ + GZ/BZ2/XZ | **Verified (0.3.0)** | `test_tar_gz_zip_nested_and_single_compressed_formats`; traversal/symlink/compression-bomb blocked tests; stdlib implementation. |
| Nested archive recursion (ZIP/7z/RAR/TAR/GZ/BZ2/XZ) | **Verified (0.3.0)** | Bounded recursive `_extract_nested_in_tree`; tests: ZIP-in-TAR.GZ and 7z-in-ZIP extracted to `<name>.extracted/`; shared budgets/depth. |
| Local OCR images (`--ocr`, Tesseract) | Verified live + synthetic | 4/4 live WebP OCR outputs; synthetic PNG tests Windows + WSL. |
| OCR of scanned PDF pages | **Verified (0.3.0)** | PyMuPDF page render + Tesseract `ocr.txt`; `test_pdf_scanned_page_ocr_when_available` reads "PDF OCR 456"; `ocrPages`/`ocrChars`/`ocrTruncated`; `GFE_PDF_OCR_MAX_PAGES` cap. Skipped on WSL when PyMuPDF absent. |
| Audio/video transcription (`--transcribe-media`) | Verified live + test | Cached faster-whisper `small` on TTS WAV (2 segments, en); optional Windows test; local ffmpeg decode with pure-WAV fallback. |
| Unsupported extraction types | Documented | Reported `skipped`; no silent drop. |
| Path/filename safety, collisions, no overwrite | Verified | Sanitizer/allocator tests (Unicode, Windows reserved, long, traversal, collisions). |
| Batch multi-link isolation | Verified | Test + live 5-link batch with unique dirs and verification. |
| Asset selection by type/category/id/name | Verified | Tests + live images-only selection (4 verified, 7 excluded, complete, exit 0). **0.4.0 `Other` option**: `--include-type other` / `--exclude-type other` and the always-present GUI **Other** category select unrecognized/other assets; zero-byte unknown-extension end-to-end export verified. |
| Interactive CLI | Implemented not fully tested | Non-TTY guard tested; TTY flow not automated. |
| Modern desktop GUI (Phase 2) | Verified live | CustomTkinter dark dashboard, English-only; controller + smoke tests; live UI scan/export (7 verified/4 unavailable) in 0.3.0; 0.4.0 adds the **Other** category filter and the signed portable GUI EXE launches and re-exports live Shares. |
| Pause / Resume / Cancel | Verified | `pause_event` hold test; cancel→resume; GUI live. |
| Proxy | **SOCKS5 only — Verified live**; HTTP/HTTPS deferred/rejected | CLI `IP:PORT`/`socks5://`/`socks5h://`, GUI IP/port fields; tests reject HTTP/HTTPS; credentials redacted. |
| Formats JSON/MD/HTML/TXT/ZIP/PDF | Verified | Live 5/5 formats ok; PDF read via pypdf; HTML safety/local links; ZIP audit. |
| Independent offline `verify` | Verified | Folder/ZIP + tamper tests (raw/asset/link), live verify. |
| Report/counts/coverage | Verified | Report JSON/MD; audit consistency; coverage tests. |
| Security: SSRF/redirect/TLS, cookie isolation, redaction, untrusted input, archive safety | Verified (residual DNS-rebinding documented) | Unit/integration tests; cookie/header test; archive bomb/slip tests; `docs/security-privacy.md`. |
| Local-first / no telemetry / local OCR/transcription | Verified | No telemetry; Tesseract/faster-whisper/PyMuPDF local; no cloud calls. |
| Structured events / Core API | Verified | `EventEmitter`; `scan_share/export_share/resume_export/batch_export`, `view`, `pause_event`; examples run. |
| Per-link independent live audit (Phase 1) | Verified 5/5 pass | `.private/audit-final/summary.md`, `.private/final-report/comparison.md`; 0 mismatches (0.1.0). |
| Independent manual reference comparison (0.4.0) | **Verified 7/7 pass** | `tools/manual_reference.py` (separate requests/discovery/downloads; no exporter import): 0 mismatches across 7 public Shares; 1,119 nodes, 373 visible messages, 17 verified files + 68 web-media variants byte/SHA-256 matched, 2 reference-only items, checksums and ZIP verified. Evidence in ignored `.private/manual-reference/`. |
| Linux test | Verified via WSL Kali | Offline suite passes on WSL (some optional WSL-only skips; 7z/TAR/OCR passed). macOS not tested (low priority). |
| Windows standalone build / portable ZIP | **Verified (0.4.0)** | `packaging/windows/build_windows.ps1 -Version 0.4.0` built and signed `gpt-full-exporter.exe` (76,737,544 B), `gpt-full-exporter-gui.exe` (76,716,720 B), `GPT-Full-Exporter-portable.zip` (152,556,974 B) and public cert under `.private/dist`; extracted-from-ZIP EXEs still `Valid`; CLI `--version` 0.4.0, `verify examples/synthetic-export` exit 0; GUI launched and terminated cleanly; portable EXE re-exported live Shares with 0 mismatches vs manual reference. |
| Code signing (portable EXEs) | **Verified (0.4.0)** | `packaging/windows/sign_portable.ps1` signs both EXEs with local self-signed Authenticode cert (`CN=GPT-Full-Exporter Local Code Signing`, SHA-256/RSA-3072, timestamped); `Get-AuthenticodeSignature` = `Valid` on this profile before and after ZIP extraction. Limitation: self-signed trust does not carry to other machines without importing `GPTFullExporter-CodeSigning.cer`; CA-issued cert supported via `-CertThumbprint`/`-CertSubject`. |
| Windows installer (Inno Setup) | **Not built in 0.4.0 (deferred per owner request)** | 0.4.0 ships the portable bundle only; `build_windows.ps1` no longer invokes Inno Setup. `installer.iss` is retained for a later phase. 0.3.0 built and silently tested an installer; that artifact was removed before the 0.4.0 re-test. |
| Dependency security audit | **Verified (0.3.0, re-run 0.4.0)** | `pip-audit -r requirements.lock`: initial 5 advisories in urllib3 2.7.0/certifi 2026.7.22; upgraded to 2.8.0 / 2026.10.18; 0.4.0 re-run: `No known vulnerabilities found`. |
| Dependency lock/inventory/license notices | Verified | `requirements.lock` updated (urllib3, certifi, pymupdf, etc.), `docs/dependency-inventory.md`, `THIRD_PARTY_NOTICES.md` (PyMuPDF AGPL/commercial flagged). |
| Sample synthetic archive | Verified | Regenerated English-only with 0.4.0; `verify_archive` ok. |
| Phase 3 Chrome/Firefox extensions | Not implemented (contract only) | `docs/phased-roadmap.md`. |
| License | Free to use | `pyproject.toml`, README, notices. |
