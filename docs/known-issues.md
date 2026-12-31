# Known issues, limitations and explicit non-claims (0.4.0)

This list is intentionally conservative. Anything not verified is marked as such.

## Source-side limits (not fixable by the exporter)

- **`source_safety_check_failed`** is common for uploaded HTML/JSON/TXT/MD/code files: the public file endpoint refuses to issue a download URL. The asset remains in the manifest with its identity/name/size and `unavailable` status. No byte-for-byte recovery is possible via permitted public paths.
- **`source_internal_error`** occurs for some uploaded files (observed on two HTML files in one live Share and one in another). It is marked retryable; `resume --retry-failed` retries it, but the source may keep failing.
- **`file_not_found`** (HTTP 404) was observed for one uploaded `image.webp` in a live Share.
- **Sandbox links without file ids**: two generated `sandbox:` files in one live Share had no downloadable identity in the public snapshot; they are preserved as `reference_only` with `sandbox_path_without_file_id`.
- **Share snapshot ≠ private account**: deleted, private, redacted or never-published messages/files are outside the accessible dataset and are never claimed.

## Product / implementation limitations (0.4.0)

| Area | Status / limitation |
|---|---|
| Language / RTL | **English-only** application UI, CLI, docs and archive README. No Persian/RTL UI or `--locale` option. Source conversation text in any language (including Persian) is still preserved verbatim as lossless data; the offline HTML uses `lang="en" dir="ltr"`. |
| Offline/import adapter (arbitrary external JSON) | Not implemented. Resume works from an archive's own `.state/state.json` + raw snapshot. |
| Message/branch render selection | Implemented as render-only (`--include-node/--include-branch`, `--exclude-node/--exclude-branch`); raw/normalized JSON, manifest inventory and archived files stay complete. |
| "Other" selection for unrecognized files/programs | **Implemented (0.4.0)**: `--include-type other` / `--exclude-type other` and the GUI category filter **Other** select assets with `kind=unknown/other` or `category=other`; unknown kinds display as `Other` in the GUI table. Such files are still downloaded and verified byte-for-byte when selected (default = all assets, never silently dropped). Covered by unit, GUI and zero-byte unknown-extension end-to-end tests. |
| Live branch/unknown-type coverage in Phase 1 samples | All four supplied live Shares and the Network+ regression had 0 off-path branches and 0 unknown content types; those paths are verified by synthetic fixtures only. |
| Browser fallback acquisition | **Verified live** (`--browser-fallback-only`, Edge + SOCKS5): `method=browser_state`, 115 nodes / 11 assets. |
| DOM fallback | **Verified live** (`--dom-fallback-only`, Edge + SOCKS5) after scrolling lazy-rendered `<li data-message-role>` turns: `method=dom_fallback`, 43 nodes (42 turns, empty text for image-only turns), 0 assets, `rawExactServerBytes=false`, warning `dom_fallback_used`. Limited to visible DOM text; no structured metadata/files/web-media and no attachment extraction. |
| HTML embedded-state fallback | Verified with synthetic fixtures (API 404); live pages were app shells without embedded state. |
| Page HTML snapshot | Live pages were 2.5–11.2 MB app shells with no embedded conversation state; omitted by policy (`page_snapshot_omitted`) for primary acquisition. DOM fallback keeps its needed page snapshot. |
| Proxy | **SOCKS5 only** (`IP:PORT`, `socks5://`, `socks5h://`) verified live; GUI has IP/host + Port fields. HTTP/HTTPS proxy types are deferred and rejected with a clear message. |
| PDF | Requires Playwright + local Edge/Chrome/Chromium; verified live with Edge. Text/pages readable via `pypdf`. Readable derivative; cannot embed playable video/ZIP/archives. |
| OCR (`--ocr`) | Verified live on real uploaded WebP images (4/4 OCR outputs) and synthetic PNG (Windows + Linux WSL). **PDF page OCR** verified on a scanned PDF via local PyMuPDF rendering + Tesseract (`ocr.txt`, `ocrPages`). Windows Tesseract data only had `eng` + `osd`; other languages need traineddata + `GFE_TESSERACT_LANG`. PDF OCR is capped by `GFE_PDF_OCR_MAX_PAGES` (default 200). |
| Audio/video transcription (`--transcribe-media`) | Verified on Windows with synthetic spoken WAV and cached `faster-whisper` `small` model. Model must be cached locally unless `GFE_WHISPER_ALLOW_DOWNLOAD=1`; CPU-bound for long media; large videos not live-transcribed. |
| Optional archive extraction | ZIP, **TAR/TAR.GZ/TGZ/TAR.BZ2/TBZ2/TAR.XZ/TXZ**, **single-file GZ/BZ2/XZ**, DOCX, PDF text + PDF-page OCR, text, images OCR, audio/video transcription, **7z via py7zr**, **RAR via UnRAR**. Bounded recursive extraction of nested archives (`.zip/.7z/.rar/.tar*/.gz/.bz2/.xz`) up to `--max-extract-depth` (default 3). Not implemented: 7z/RAR creation, OCR of embedded PDF images beyond page rendering, macro/executable analysis, ZIP nesting beyond depth budget. |
| RAR extraction | Requires local `UnRAR.exe`/`unrar` (WinRAR default path auto-detected, or `GFE_UNRAR`). Verified on Windows; skipped on Linux WSL (no unrar installed there). Encrypted/unsafe RARs are blocked. |
| GUI (Phase 2) | Modern CustomTkinter dark dashboard, English-only/LTR, implemented and live-tested (scan + export via actual UI on Windows). Requires optional `customtkinter`; standalone GUI exe built via PyInstaller. No drag-and-drop, per-asset grouping tree, or screen-reader accessibility audit yet. |
| Windows packaging | `packaging\windows\build_windows.ps1` builds standalone `gpt-full-exporter.exe`, `gpt-full-exporter-gui.exe`, portable ZIP and the public signing certificate. **No installer is built in 0.4.0** (portable only, per owner request); `installer.iss` is retained for a later phase. Standalone exes bundle core + GUI + requests/PySocks/pypdf/py7zr/customtkinter; Playwright/PDF rendering, faster-whisper transcription and PyMuPDF PDF OCR are NOT bundled in the lightweight exe (use a Python install with extras). |
| Code signing (portable EXEs) | **Implemented (0.4.0)**: both portable EXEs are Authenticode-signed with a local self-signed certificate (`CN=GPT-Full-Exporter Local Code Signing`, RSA-3072/SHA-256, timestamped; public `.cer` in the portable ZIP). `Get-AuthenticodeSignature` reports `Valid` on this machine where the certificate is trusted. Limitation: other machines do not trust a self-signed certificate automatically (SmartScreen may still warn) unless `GPTFullExporter-CodeSigning.cer` is imported into `Root` + `TrustedPublisher`, or the build is repeated with a CA-issued certificate via `-CertThumbprint`/`-CertSubject`. |
| Pause/Resume/Cancel | Cooperative pause inside downloads (chunk/attempt boundaries), resume clears pause, cancel preserves state for `resume_export`. Pause does not freeze scan/render phases. |
| Linux/macOS | Linux verified via WSL Kali (offline suite passed; 7z, TAR/GZ/BZ2/XZ, OCR passed; RAR/Whisper/GUI smoke skipped per environment). macOS not tested (low priority per owner). |
| Disk-full handling | Preflight free-space check exists; real disk-full condition not fault-injected. |
| Very large files | Streaming + SHA-256 + ZIP64-aware writer used; live files up to ~69 MB; multi-GB files not stress-tested. |
| Duplicate content | Every logical asset identity stored separately; `distinctContentHashes` reports reuse; storage-level dedup not enabled. |
| Browser extensions | Not implemented (Phase 3 contract only). |
| Telemetry/licensing | No telemetry/cloud. License: **Free to use**; no paid tier. |
| Raw response non-determinism | Public Share API varies volatile fields/root placeholder ids across requests; archived raw bytes are exact for their request and semantic comparison is used across requests. |
| SSRF/DNS rebinding | Pre-connect DNS validation blocks private/local targets; DNS-rebinding residual risk remains without pinned-IP transport/egress firewall. |
| Proxy credentials | State/reports/logs omit credentials; CLI args may appear in shell history. GUI has no credential fields. |
| Interactive CLI mode | TTY only; view selection via flags, not interactive prompts. |
| Dependency audit | `pip-audit -r requirements.lock` initially found 5 advisories in urllib3 2.7.0 / certifi 2026.7.22; upgraded to urllib3 2.8.0 / certifi 2026.10.18 and re-ran clean (`No known vulnerabilities found`). Transitive optional packages (`faster-whisper` tree, Playwright) are resolved by pip and should be audited in CI. |

## Audit / evidence notes

- Independent live differential audit (Phase 1, version 0.1.0): 5/5 pass, 0 mismatches, preserved privately in `.private/audit-final/` and `.private/final-report/`.
- Version 0.3.0 added deep extraction, English-only cleanup, TAR/PDF OCR/nested archives and live DOM fallback; version 0.4.0 adds the code-signed portable build and the `Other` selection option.
- Independent 0.4.0 manual reference audit: 7 supplied public Shares exported with all formats (`json,md,html,txt,zip,pdf`) and compared with a separate reference extractor (`tools/manual_reference.py`, which does not import the exporter): **7/7 pass, 0 mismatches**. Totals: 1,119 nodes, 373 visible messages, 52 file identities (17 verified and byte/SHA-256 matched, 35 unavailable at source), 68 web-media variants verified and byte/SHA-256 matched, 2 sandbox reference-only items, report counts, checksums and ZIP integrity. The signed portable EXEs re-exported 2 Shares through the same comparison with 0 mismatches.
- Web-media URLs may be ephemeral/CDN-personalized; the independent audit re-downloads at audit time and compares SHA-256.
