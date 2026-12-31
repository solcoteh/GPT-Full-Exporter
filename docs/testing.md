# Testing and independent live audit

## Test suites

| Suite | Location | Kind | Network needed | Tests |
|---|---|---|---|---|
| Unit | `tests/test_unit.py` | Pure functions, no sockets; forced browser/DOM fallback wiring with mock | No | 24 |
| Integration | `tests/test_integration.py` | Real local HTTP mock server + synthetic Share fixture | No (localhost only) | 27 |
| CLI contract | `tests/test_cli.py` | In-process `cli.main`, offline export from mock | No | 7 |
| Extras | `tests/test_extras.py` | 7z, RAR (if tools), ZIP/TAR/GZ/BZ2/XZ + nested archives, image/PDF OCR (if Tesseract/PyMuPDF), transcription (if cached model + SAPI) | No | 11 |
| GUI | `tests/test_gui.py` | Controller logic + CustomTkinter smoke | No | 5 |
| Independent live audit | `tools/live_audit.py` | Separate reference acquisition + differential comparison | Yes | 5 links |
| Live acceptance | private scripts/evidence | Real CLI/GUI/browser/OCR/extraction/resume/Linux WSL | Yes / WSL | See below |

### Offline suite — Windows

```powershell
python -m unittest discover -s tests -v
```

Result: **74 tests, OK (0 failed, 0 skipped)** on Windows 10 Pro build 19045, CPython 3.14.7 (~55 s), after the final 0.3.0 changes.

### Offline suite — Linux (WSL Kali)

```powershell
wsl -d kali-linux --cd "/mnt/c/Users/solcoteh/Documents/Default Project/Del/GPT-Full-Exporter" -- env PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Result: **74 tests, OK (skipped=4)** on WSL Kali Linux, Python 3.14.7 (~30 s). Skips (environment-specific optional tools, not failures):
- RAR extraction: no `UnRAR`/WinRAR installed in WSL.
- Whisper transcription test: Windows-only TTS fixture + cached model not present in WSL.
- CustomTkinter GUI smoke: `customtkinter` not installed in WSL (controller tests still run).
- PDF-page OCR test: PyMuPDF/Pillow not installed in WSL.

`py7zr` was installed in WSL during verification; 7z tests (valid + bomb block), TAR/GZ/BZ2/XZ + nested-archive tests and the image Tesseract OCR test passed on Linux. RAR/transcription/PDF-OCR/GUI smoke are the 4 environment skips.

## Fixture design

`tests/helpers.py` starts a real threaded local HTTP server on `127.0.0.1` (one request per connection) and installs a synthetic Share (`11111111-2222-3333-4444-555555555555`) with deterministic bytes. No real conversation, file id, cookie, token or private URL is present. Covers:

- Graph: root placeholder, user/assistant turns, thoughts, reasoning_recap, hidden message, thinking preamble, tool execution output image, unknown content type (`mystery_card`), context metadata, off-path branch (`alt1`), English text, Markdown code/table.
- Uploaded files: PDF, WebP image, two different files with the same name `doc.pdf`, blocked file (`safety_check_failed`), missing file (HTTP 404), Windows-reserved `CON.txt`, weird characters `weird:name?.txt`.
- Generated files: real DOCX (ZIP + `word/document.xml`), execution-output image, sandbox link mapped to generated DOCX by unique name.
- Unmatched sandbox references: `missing.zip`, `other.bin` (`reference_only`).
- Web media: image-widget full + thumbnail, search-result thumbnail, nested content-reference thumbnail, duplicate dedup; plain external/citation links recorded only.
- Inline data URL (1×1 PNG).
- Mutable behaviors: dropped connections, no-Range server, HTML error pages, wrong lengths, declared sizes, status-once 429/5xx, per-file 401/403/410/500, redirect loops, browser-fallback forcing.
- Extras fixtures: 7z/valid + compression bomb, RAR valid (Windows WinRAR fixture), OCR PNG with text, WAV/speech transcription (Windows SAPI), unsafe zip-slip, optional extraction index.

Test config injects `api_base` and `allow_private_network=True`; CLI never exposes these test-only hooks.

## What the offline tests cover (0.3.0 total 74)

- URL parsing/canonicalization/rejections; redaction; SSRF blocks (localhost/loopback/private/link-local/metadata/IPv6); HTTP rejection.
- Malformed graph: null node, missing parent, cycle, branches; cycle-safe preservation.
- Discovery: attachments, references, parts, widgets, search thumbnails, execution output, inline data, sandbox, duplicate names, zero-byte/unknown extension, missing name/MIME/size.
- Filename sanitization (Windows reserved, traversal, Unicode, long, collisions/case-insensitive allocator, path containment).
- Asset selection: include/exclude types/ids, unknown id warning, excluded assets never requested, all-excluded.
- Render selection (`ViewSpec`/resolve): include branch path, exclude subtree, unknown node warning, include-only invalid yields no visible messages, raw/normalized/manifest remain complete, resume preserves view.
- Markdown/HTML safety: script/event-handler/javascript-URI escaping, no remote image autoload, local images, code/tables.
- Config/validation: SOCKS5-only proxy accepted forms (`host:port` shorthand, `socks5://`, `socks5h://`), HTTP/HTTPS/socks4 and bad ports rejected, proxy credential redaction; i18n key/placeholder parity.
- Export end-to-end: raw bytes, page snapshot rules, normalized unknown content, file/web/inline verification, manifest/report counts, known-byte coverage math, cookie isolation (provider cookie absent on CDN/media), no `SECRET_*` tokens.
- Downloader: Range resume after drop, no-Range restart, 429/503 retry, 401/403/410/500 mapping, PDF size mismatch, HTML page instead of image/document, internal_error retryable, resume retries failed + `--retry-failed` retryable unavailable, moved archive resume.
- Pause: `pause_event` holds export until cleared, then completes verified; cancel→resume.
- HTML embedded-state fallback; large embedded page kept; large app-shell omitted; bounded page redirect loop.
- Batch comments/duplicate/invalid/two Shares; unique dirs; verification.
- Tamper detection: asset bytes, broken local Markdown link, raw snapshot size/hash, checksums.
- Extraction: DOCX text, zip-slip blocked, ZIP compression bomb blocked, 7z valid + 7z compression bomb blocked, RAR valid extraction (when UnRAR/WinRAR available), TAR.GZ + nested ZIP, TAR.XZ, single GZ/BZ2/XZ, TAR traversal/symlink/compression-bomb blocked, nested 7z-in-ZIP, OCR PNG text, **PDF scanned page OCR**, audio skipped unless `--transcribe-media`, speech WAV transcribed by cached Whisper (Windows optional test).
- CLI: help/version, parse errors exit 3, invalid URL JSON exit 3, interactive requires TTY, verify folder/ZIP/exit codes, English-only `--locale` rejection exit 3, tampered folder exit 2, missing target exit 2.
- Forced browser fallback wiring (`force_browser_fallback=True`) skips API/HTML and uses adapter result; mock test verifies attempts + method + non-exact raw.
- GUI controller: English-only catalog, selection all/subset/none, filters/categories, view spec parsing, SOCKS5 IP+port validation, extraction flags; CustomTkinter smoke creates the modern app, updates tree values, toggles selection, confirms no locale switcher.
- DOM fallback builder: valid `dom-root` ? `dom-node-0000` chain and roles (regression for the fixed child-id bug).

## What is NOT covered by offline tests

- Live network behavior (covered separately below; not unit tests).
- DOM fallback branch live (browser JSON fetch succeeded live); DOM fallback code is minimal and unverified live.
- Real disk-full condition.
- Windows MSI/installer packaging, code signing, auto-update, accessibility screen-reader audit.
- macOS.
- OCR of PDF pages, TAR/GZ/BZ2/XZ/RAR5 unusual features, nested 7z/RAR recursion, transcription of long/large media.
- Long-running memory stress for multi-GB files.

## Live acceptance (private, opt-in)

Real Share links and all artifacts remain in `.private/` (Git-ignored). Public repo contains no real Share ids, conversation content, cookies or signed URLs.

### Phase 1 differential acceptance (0.1.0 — preserved evidence)

All four supplied Shares + Network+ regression were exported fresh with full formats (`json,md,html,txt,zip,pdf`) through SOCKS5, and independently audited with `tools/live_audit.py`:
**5/5 pass, 0 mismatches**. Outputs: `.private/final-exports/`, `.private/audit-final/summary.{json,md}`, `.private/final-report/comparison.{json,md}` (private, row-by-row files/web media/messages), `.private/batch-final/` (batch isolation passed for all 5).

Summary of the final 0.1.0 audit (still valid under 0.2.0 default behavior):
- Messages visible/total nodes: 64/173, 38/115, 206/621, 42/115, 16/101; all text nodes present (0 missing full Markdown).
- File identities: 49 with source ids verified 19 / unavailable at source 30, plus 2 sandbox reference-only; all matched or correctly unavailable in audit.
- Web media: 313 variants downloaded and byte-matched independently.
- Network+ regression: 253/253 assets verified (7 files totaling 33,648,644 bytes + 246 web-media variants), exit 0, complete within discovered scope.

### Bugs found during live audit and fixed + regression tests

| Issue found | Root cause | Fix | Regression coverage |
|---|---|---|---|
| Raw bytes differed across requests | Share API placeholder root id/volatile fields | Archive exact bytes; compare raw file hash vs manifest + semantic nodes | Integration raw hash tests; audit semantic comparison |
| Root placeholder counted as extra message | Placeholder had `{}` content | `normalize` uses `None`; audit ignores placeholder message-less roots | Integration normalized root assertion; live audit |
| Thought bodies missing from full Markdown | `graph.message_text` dropped body when different from summary | Include both summary and body | Live audit; integration thoughts |
| URL-encoded local HTML links looked broken in audit | Audit didn't unquote `%20` | Audit unquotes like verifier | Live audit; verifier link check |
| Sandbox-link message missing in audit text | Annotation regex stopped at underscore in `reference_only` | Non-greedy match to `)_` | Live audit |
| ZIP mismatch after resumed old export | Audit picked wrong sibling ZIP after resume | Fresh final re-export; audit picks newest sibling; safe ZIP naming | Live audit; verify tests |
| Audit `shareId` None / result overwritten | Variable shadowing + output path collision | Renamed exporter-report variable; per-`<sid>.json` audit outputs | Audit summary check |
| Large app-shell `page.html` bloated archive | Multi-MB page without embedded state saved | Omit with `page_snapshot_omitted` warning/attempt/hash; keep large pages with embedded state | Integration tests |
| `internal_error` was generic unavailable | Missing resolver mapping | Map to retryable `source_internal_error` | Integration + resume retry |
| Resume on moved archive failed | Absolute state `exportDir` used | `.state/state.json` location authoritative; update state | `test_resume_after_moving_export_directory`; live moved resume |
| `verify` skipped raw SHA/size checks | Looked for `rawSnapshot` key but manifest uses `raw` | Check both keys | Tamper test asserts `raw_size_mismatch`/`raw_sha_mismatch`; live verify |
| Page redirect could loop unbounded | `fetch_share_page` no redirect limit | Bound to 5 + same-URL loop detection | `test_share_page_redirect_loop_is_bounded` |
| `knownByteCoverage` could exceed 1.0 | Numerator included unknown-size verified media | Restrict numerator to verified assets with known declared size | Integration coverage assertion |
| Document-kind accepted HTML error page | `kind_matches` allowed `text/*` for documents | Reject `text/html` for non-HTML document expectations | Unit + integration |
| Rare full-suite `ValueError: Path escapes export root` in parallel downloads (first misread as `network_error`) | `PathAllocator.abs_path` called `Path.resolve()` per asset while sibling threads created directories; on Windows/Python 3.14 this transiently returned a truncated `\\?\` path (`...\images-only\a`) | Root resolved once at allocator init; `abs_path` now does pure lexical normalization + `commonpath` containment with no per-call filesystem resolution | New `test_allocator_abs_path_is_concurrency_safe` (8 threads × 40 paths); full-suite runs |

### 0.2.0 live/feature verification

| Feature | Evidence | Result |
|---|---|---|
| Browser fallback live | `scan --browser-fallback-only --proxy 127.0.0.1:10808 --json` (link2) | Pass: `method=browser_state`, 115 nodes, 11 assets, warning `page_snapshot_omitted`; `.private/extra2/browser-fallback-scan.json` |
| SOCKS5-only proxy | All live runs used `127.0.0.1:10808` / `socks5h://127.0.0.1:10808`; HTTP/HTTPS rejected by tests | CLI shorthand `IP:PORT`, GUI IP/port fields work; HTTP/HTTPS deferred by explicit instruction |
| OCR live | `export ... --extract-contents --ocr --proxy 127.0.0.1:10808` on link2 | 4/4 verified WebP images produced `ocr.txt` (584–973 chars each); ZIP + 2 PDFs also extracted; 4 unavailable-at-source recorded; `.private/extra2/extract-ocr/` |
| 7z / RAR / OCR / transcription tools | Extras tests + manual tool run | 7z valid extract, 7z bomb blocked, RAR valid extract (WinRAR+UnRAR), OCR PNG → `HELLO WORLD 123`, TTS WAV → Whisper small transcript "Hello, this is a test of the local transcription feature. The quick brown fox jumps over the lazy dog." (2 segments, en) |
| Modern GUI live | `gui_live_test2.py` drove actual CustomTkinter app: set link2 + proxy IP/port, Scan, Export | Scan 11 assets; export 7 verified/4 unavailable, partial; ZIP/report/folder buttons enabled; screenshot `.private/gui-run/gui-screenshot.png` (1440×920) |
| Linux WSL | Full offline suite in Kali WSL | 69 tests, OK, 3 environment skips (RAR tools, Whisper/SAPI, CustomTkinter GUI smoke); 7z + OCR passed |
| Render-only message/branch filter | Unit + integration suite | Include branch path / exclude subtree / unknown warning / resume; raw+manifest complete |
| Pause/Resume | Integration `test_pause_event_holds_export_until_resumed` + GUI live | Pass |
| Version | 0.2.0 in `version.py`/`pyproject.toml`; 0.1.0 archive evidence kept private | Schema IDs still v1 (additive fields only) |

### 0.3.0 live/feature verification

| Feature | Evidence | Result |
|---|---|---|
| DOM fallback live | `scan --dom-fallback-only --proxy 127.0.0.1:10808 --json` on the test Share | Pass: `method=dom_fallback`, 43 nodes (root + 42 turns), 0 assets, 53,316 raw bytes, warning `dom_fallback_used`; `.private/extra2/dom-fallback-scan.json` |
| Scanned PDF OCR | Synthetic image-only PDF "PDF OCR 456" via PyMuPDF render + local Tesseract | Pass: `ocr.txt` contains "PDF OCR 456", `ocrPages=1`; included in offline suite |
| TAR/GZ/BZ2/XZ + nested archives | Unit fixtures in `tests/test_extras.py` | Pass on Windows and WSL (stdlib TAR/GZ/BZ2/XZ; nested ZIP-in-TAR.GZ and 7z-in-ZIP extracted) |
| English-only cleanup | Repo-wide scan for Persian UI strings/characters; tests | Pass: no Persian/RTL UI/docs/example; `--locale` rejected (exit 3); source data untouched |
| Windows standalone build | `packaging\windows\build_windows.ps1 -Version 0.3.0` + Inno Setup 6.7.3 | Built `gpt-full-exporter.exe` (76.7 MB), `gpt-full-exporter-gui.exe` (76.7 MB), `GPT-Full-Exporter-portable.zip` (152.5 MB), `GPT-Full-Exporter-Setup-0.3.0.exe` (153.7 MB) under `.private\dist`; CLI exe `--version` = 0.3.0 and `verify examples\synthetic-export` exit 0; GUI exe launched and stayed running until terminated; installer silent install to a private test dir succeeded (exit 0), installed CLI `--version` = 0.3.0, uninstaller ran (exit 0; one leftover exe cleaned manually) |
| Dependency audit | `pip-audit -r requirements.lock` | Before: 5 advisories (urllib3 2.7.0 ?3, certifi 2026.7.22 ?2). After upgrading to urllib3 2.8.0 / certifi 2026.10.18: **No known vulnerabilities found** |

### Test environment

- OS: Windows 10 Pro build 19045 (PowerShell 5.1; CLI forces UTF-8 output) and WSL Kali Linux.
- Python: CPython 3.14.7 both.
- Primary packages: `requirements.lock` (requests 2.34.2, urllib3 2.7.0, certifi 2026.7.22, charset-normalizer 3.5.1, idna 3.19, PySocks 1.7.1, playwright 1.65.2, greenlet 3.5.6, pypdf 7.2.0, customtkinter 6.0.0, darkdetect 0.8.0, py7zr 1.1.4, faster-whisper 1.2.1).
- Local tools used: Microsoft Edge (Playwright `msedge`), Tesseract 5.4.0 (eng+osd data), WinRAR/UnRAR 7.23 (fixture/extraction), cached Hugging Face faster-whisper-small model, imageio-ffmpeg, PyMuPDF 2.2, Inno Setup 6.7.3, PyInstaller 6.22.3.
- Primary package pins updated for 0.3.0: urllib3 2.8.0, certifi 2026.10.18, pymupdf 2.2 (see `requirements.lock`).
- Network for live tests: local SOCKS5h proxy `127.0.0.1:10808`; some `*.oaiusercontent.com` hosts reset direct connections in this environment.
- Private artifacts: `.private/` (ignored): `final-exports`, `audit-final`, `final-report`, `batch-final`, `extra-tests`, `extra2`, `gui-run`.
