# Known issues, limitations and explicit non-claims

This list is intentionally conservative. Anything not verified is marked as such.

## Source-side limits (not fixable by the exporter)

- **`source_safety_check_failed`** is common for uploaded HTML/JSON/TXT/MD/code files: the public file endpoint refuses to issue a download URL. The asset remains in the manifest with its identity/name/size and `unavailable` status. No byte-for-byte recovery is possible via permitted public paths.
- **`source_internal_error`** occurs for some uploaded files (observed on two HTML files in one live Share and one in another). It is marked retryable; `resume --retry-failed` retries it, but the source may keep failing.
- **`file_not_found`** (HTTP 404) was observed for one uploaded `image.webp` in a live Share.
- **Sandbox links without file ids**: two generated `sandbox:` files in one live Share had no downloadable identity in the public snapshot; they are preserved as `reference_only` with `sandbox_path_without_file_id`.
- **Share snapshot ≠ private account**: deleted, private, redacted or never-published messages/files are outside the accessible dataset and are never claimed.

## Product / implementation limitations (updated for 0.2.0)

| Area | Status / limitation |
|---|---|
| Offline/import adapter (arbitrary external JSON) | Not implemented. Resume works from an archive's own `.state/state.json` + raw snapshot. |
| Message/branch render selection | Implemented as render-only (`--include-node/--include-branch`, `--exclude-node/--exclude-branch`). Raw/normalized JSON, manifest inventory and archived files stay complete. It does not delete assets or filter downloads. |
| Live branch/unknown-type coverage in Phase 1 samples | All four supplied live Shares and the Network+ regression had 0 off-path branches and 0 unknown content types. Branch, hidden/preamble and unknown content handling is verified by synthetic fixtures only, not by live samples. |
| Browser fallback acquisition | **Verified live** through `--browser-fallback-only` with Edge + SOCKS5: `method=browser_state`, 115 nodes / 11 assets on the tested Share. |
| DOM fallback | Very limited: visible text from a few selectors in DOM order; no structured metadata/attachments; marked with warning and `exactServerBytes=false`. Never presented as full structured capture. Not live-verified (the browser's same-origin public JSON fetch succeeded). |
| HTML embedded-state fallback | Verified with synthetic fixtures (API 404); live pages were app shells without embedded state. |
| Page HTML snapshot | Live pages were 2.5–11.2 MB app shells with no embedded conversation state; omitted by policy (`page_snapshot_omitted`). Small pages and pages carrying embedded state are kept and tested synthetically. |
| Proxy | **SOCKS5 only** (`IP:PORT`, `socks5://`, `socks5h://`) verified live on Windows and available in GUI IP/port fields. HTTP/HTTPS proxy types are intentionally deferred and rejected with a clear message. |
| PDF | Requires Playwright + local Edge/Chrome/Chromium; verified live with Edge on Windows. Text/pages readable via `pypdf`. PDF is a readable derivative; it cannot embed playable video/ZIP/archives. |
| OCR (`--ocr`) | Verified live on real uploaded WebP images (4/4 OCR outputs, including English/Persian text with the `eng` model) and on synthetic PNG in Windows + Linux WSL tests. Windows Tesseract data only had `eng` + `osd`; Persian OCR quality needs `fas` traineddata and `GFE_TESSERACT_LANG=fas` (+ `eng`). Bounding-box images without text may yield empty output. |
| Audio/video transcription (`--transcribe-media`) | Verified on Windows with a synthetic spoken WAV and cached `faster-whisper` `small` model (2 segments, language `en`). The model must be cached locally unless `GFE_WHISPER_ALLOW_DOWNLOAD=1` is explicitly set. Transcription is CPU-bound and can be slow for long media; large videos were not live-transcribed. Video decoding uses local ffmpeg (`imageio-ffmpeg` or PATH). |
| Optional archive extraction | ZIP, DOCX, PDF, text, plain images/OCR, audio/video transcription, **7z via py7zr**, **RAR via UnRAR** implemented. TAR/GZ/BZ2/XZ, 7z-RAR nested recursion, macro/executable analysis and OCR of PDF pages are not implemented; unsupported types are reported `skipped` in `extraction-index.json`. |
| RAR extraction | Requires a local `UnRAR.exe`/`unrar` (WinRAR default path auto-detected, or `GFE_UNRAR`). Verified on Windows with WinRAR/UnRAR; skipped on Linux WSL because no unrar tool was installed there. Encrypted/unsafe RARs are blocked. |
| GUI (Phase 2) | Modern CustomTkinter dashboard implemented and live-tested (scan + export via actual UI on Windows). Requires optional `customtkinter`; Linux WSL GUI smoke works only when display + customtkinter are available. No Windows installer/MSI, code signing, auto-update, drag-and-drop, or true RTL layout mirroring yet. |
| Pause/Resume/Cancel | Cooperative pause works inside downloads (chunk/attempt boundaries), resume clears pause, cancel preserves state for `resume_export`. Pause does not freeze the scan/render phases. |
| Linux/macOS | Linux verified via WSL Kali: core offline suite passed; 7z/OCR tests passed after optional packages; RAR skipped (no UnRAR); Windows-only functions skipped. macOS not tested (low priority for now). |
| Content extraction on unsupported/encrypted archives | Reported skipped/blocked; passwords are never guessed. |
| Disk-full handling | Preflight free-space check and write-error handling exist, but a real disk-full condition was not fault-injected/tested. |
| Very large files | Streaming + SHA-256 chunking + ZIP64-aware writer are implemented; live files up to ~69 MB were handled. Multi-GB files were not tested; transcription of long media is limited by CPU/RAM. |
| ZIP compression | Standard ZIP64 support; original bytes preserved. Large incompressible files can take time; memory stays bounded. |
| Duplicate content | Every logical asset identity is stored separately; `distinctContentHashes` reports content reuse. Storage-level content dedup (`duplicate_content`) is reserved, not enabled. |
| Browser extensions | Not implemented (Phase 3 contract only). |
| Localization | CLI messages, GUI labels and archive READMEs are English/Persian; deeper log/error strings generated by modules are mostly English (machine codes are neutral). GUI layout is not RTL-mirrored. |
| Telemetry/licensing | No telemetry/cloud. License: **Free to use**; no paid tier. |
| Raw response non-determinism | Public Share API responses vary volatile fields/root placeholder ids across requests. Archived raw bytes are exact for their request; independent comparison is semantic, not byte-exact across time. |
| SSRF/DNS rebinding | Pre-connect DNS validation blocks private/local targets, but a DNS-rebinding attacker is a residual risk without a pinned-IP transport/egress firewall. See security doc. |
| Proxy credentials in shell history | State/reports/logs omit credentials; passing credentials on the CLI may still be visible in shell history/process list. GUI has IP/port fields only (no credential fields). |
| Interactive CLI mode | Requires a TTY; cannot be automated with `--json`; view selection via CLI flags rather than interactive prompts. |
| Web-media/CDN/media dependencies | Some `*.oaiusercontent.com` hosts reset direct connections in the verification environment; SOCKS5 worked. Live media URLs can expire; audit re-downloads at audit time. |

## Audit / evidence notes

- Independent audit checks semantic message nodes and content objects, file names/ids/categories, actual bytes and SHA-256 for resolvable files and web media, conversation node presence, visible/full Markdown text chunks, report counts/status, HTML local links/safety, ZIP bytes vs folder.
- The Phase 1 live differential audit (5/5 pass) is recorded in private `.private/audit-final/` and `.private/final-report/` and was generated with version 0.1.0. Version 0.2.0 keeps the same default export behavior; extra verification for 0.2.0 includes the offline suite, live browser fallback, live OCR extraction, live GUI export/scan, resume and Linux WSL run.
- Some web-media URLs may be ephemeral or CDN-personalized; the independent audit re-downloads at audit time and compares SHA-256. All tested in this round matched.
