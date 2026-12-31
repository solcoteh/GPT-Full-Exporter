# Security and privacy

## Scope and authorization

GPT-Full-Exporter processes only **public Share links** the user is authorized to archive. It accepts no account cookies, credentials or tokens, never logs in, never guesses/brute-forces Share or file ids, never uses file ids from other conversations, and does not attempt to recover deleted, private, redacted or hidden content. The public Share snapshot is the ground truth; missing content is reported as unavailable/unknown, not reconstructed.

## Local-first data flow

- No telemetry, analytics, crash reporting, cloud storage, external AI/OCR/PDF/translation service, or web crawler.
- Outbound HTTP is limited to:
  1. the configured ChatGPT provider host (`chatgpt.com` by default) for Share JSON, page HTML and file resolution;
  2. provider-approved `*.oaiusercontent.com` / `*.openai.com` download hosts for resolved files;
  3. public web-media URLs displayed in the conversation (image widgets, search thumbnails, nested references) for downloading those displayed variants only;
  4. standard outbound requests from the optional local browser for PDF/fallback.
- Ordinary links in messages are recorded in `links.json`, never fetched/crawled.

## Credentials, cookies and URLs

- Provider requests use a random anonymous device cookie `oai-did` (`.chatgpt.com` domain) like a normal guest browser. No account session is used.
- External/CDN downloads use a separate `requests.Session` that is never given the provider cookie, `Authorization`, or Referer with sensitive data. A regression test inspects the mock server's captured request flags: provider file API requests carry a cookie; CDN/media requests carry neither cookie nor Authorization.
- Signed URLs returned by the file resolver are kept in memory/state only as needed and redacted in logs/reports (`redact_url` removes sensitive query keys and all query/credential material on `oaiusercontent.com`/sensitive URLs). Signed URLs are host-restricted before use and re-resolved through the normal endpoint on expiry.
- **Proxy:** only SOCKS5 is supported (`IP:PORT`, `socks5://`, `socks5h://`); HTTP/HTTPS proxy types are rejected/deferred. Proxy URLs may include credentials; `config.public_dict()` and `redact_proxy` strip credentials from state/report, and logs do not print the config/proxy URL. State never stores proxy credentials; pass `--proxy` again on resume. Avoid putting proxy passwords in shell history; pass the value from a protected prompt/script variable if needed. The GUI exposes only SOCKS5 IP/host and Port fields (no credential fields).
- Logs use `redact_text` for Authorization/Cookie headers and URL credentials/query strings. Tests assert that mock `SECRET_SIGNATURE`/`SECRET_TOKEN` strings never appear in exported JSON/Markdown/HTML/TXT/logs.
- Raw JSON/page HTML are source data. They are not enriched with request headers or account data. Archives can still contain personal conversation content; treat them as private and keep them out of Git/public uploads.

## Network policy / SSRF

`url_policy.validate_outbound_url` enforces:

- only `http`/`https` (public outbound requires `https`; `http` allowed only in explicit local-test mode);
- no credentials in URLs;
- host allow-lists where applicable (provider host for provider requests; OpenAI/oaiusercontent/provider host for resolved files; unrestricted public hosts for displayed web media);
- blocks `localhost`, `.localhost`, and IP literals that are not globally routable (loopback, private, link-local, metadata `169.254.169.254`, multicast, reserved, IPv6 unique-local/loopback);
- DNS resolution check rejects hostnames resolving to non-global addresses;
- every redirect (provider, page, external download) is re-validated against the same policy; redirect counts are bounded;
- TLS verification stays enabled (`requests.Session.verify = True`); there is no option to disable certificate verification.

**Residual risk (documented):** validation resolves DNS before `requests` opens its own connection, so a DNS-rebinding attacker controlling a hostname could return a public IP at validation time and a private IP at connect time. The policy substantially raises the bar for SSRF but is not a socket-level pinned-IP transport. For untrusted media URLs in high-assurance environments, use a network egress firewall/proxy. This limitation is intentional and transparent rather than claiming full SSRF immunity.

Provider redirects are restricted to the provider host; a redirect loop on the page endpoint raises `share_unavailable` and does not consume unbounded requests. 429/5xx responses respect `Retry-After` (capped at 300 s) and bounded retries with exponential backoff + jitter. Request concurrency is bounded 1..16 and `--request-delay` is available.

## Untrusted input handling

All conversation JSON, HTML, Markdown, filenames, URLs, archives and downloaded files are untrusted:

- JSON parsing is data-only; no JavaScript `eval` of embedded state; HTML state parser uses `json.loads` / `json.JSONDecoder.raw_decode`.
- Markdown to HTML uses a custom safe renderer: raw HTML is escaped, dangerous schemes (`javascript:`, etc.) are not emitted as links, remote images are shown as placeholders rather than auto-loaded, local archive images get relative `src`. `conversation.html` contains inline CSS only, no scripts, iframes, objects, embeds, event handlers or remote resources; external links carry `rel="noopener noreferrer nofollow"`.
- Original HTML/SVG/EXE/scripts are stored only as bytes under `files/`; they are never executed, rendered inline, or opened automatically.
- Filenames are sanitized: path separators, control characters, Windows reserved names (`CON`, `NUL`, `COM1`, …), trailing dots/spaces, overlong names and traversal (`..`, absolute paths) are neutralized or rejected. Storage paths are allocated inside `export_dir` with containment checks and never overwrite existing files; collisions get numeric suffixes.
- Archives are extracted only in opt-in `--extract-contents` mode, into `extracted/<assetId>/`: symlinks, encrypted entries, absolute paths, `..`, excessive depth/file count/bytes and suspicious compression ratios (bomb >1 MiB and ratio > configured limit) are rejected as `blocked`; originals remain untouched. Nested ZIPs are bounded by remaining budget; nested failures do not delete originals.
- ZIP verification extracts to a temporary directory using the same safety checks before validating contents.
- Child browser processes are launched by Playwright for this program only and closed in `finally`; user browsers are not touched or terminated.

## Privacy and redaction of reports

- Reports/logs never include provider cookies, Authorization headers, proxy credentials or signed URL query strings. Source URL fields for `oaiusercontent.com` are redacted in download metadata.
- `links.json` keeps ordinary/display URLs; sensitive query strings are flagged and redacted in logs. Media URLs may be needed in `manifest.json`/`links.json` for provenance within the private archive; treat the archive as private.
- The optional derived extraction index records tool names, derivatives and limits; no external service is called.
- `.gitignore` excludes `.private/`, `exports/`, `live/`, `*.zip`, `.state/`, `.work/`, logs, cookies, `.env`, and reference prompt/transcript files. The synthetic example archive is the only content under `examples/` and contains no real data.

## Dependency and supply chain

- Mandatory runtime dependency is only `requests` (with its standard transitive dependencies).
- Optional extras (`PySocks`, `playwright`, `pypdf`) are only needed for the corresponding features; missing extras produce clear errors/skips rather than crashes.
- Exact pins used for verification are in `requirements.lock`; inventory/licenses in `docs/dependency-inventory.md` and `THIRD_PARTY_NOTICES.md`.
- Product license is **Free to use**; `pyproject.toml` records that in package metadata.

## Known security limitations and operational advice

- Treat every export as sensitive personal data. Encrypt disks/archives where appropriate.
- Run downloads on a trusted network; the SSRF policy is best-effort pre-connect validation (see DNS-rebinding note).
- Browser fallback uses a fresh Playwright context but the browser binary/Edge installation is a local trust dependency.
- PDF generation relies on a local browser and blocks network requests at the browser routing layer; it is an optional derivative and does not affect original data.
- The HTML viewer is static and script-free; do not open archived HTML originals directly in a browser without a sandbox.

## Local extraction, OCR and transcription privacy

- **ZIP/7z/RAR/TAR/GZ/BZ2/XZ/PDF/DOCX/text** extraction is local. 7z uses the optional pure-Python `py7zr` package (LGPL-2.1-or-later; dynamically imported, not vendored). RAR uses a locally installed `UnRAR.exe`/`unrar` executable (trusted local tool; not bundled). TAR/GZ/BZ2/XZ use Python stdlib `tarfile`/`gzip`/`bz2`/`lzma`. Nested archives are recursively extracted into sibling `.extracted/` directories under the same depth/file/byte budgets. All use preflight safety checks and staging directories; originals are never modified.
- **OCR** runs a local Tesseract executable via `subprocess` with argument lists (no shell). Images write `extracted/<assetId>/ocr.txt`; with `--ocr`, PDF pages are rendered locally by PyMuPDF (optional `pdf-ocr` extra, AGPL/commercial license ? review before redistribution) and OCRed to `ocr.txt` (capped by `GFE_PDF_OCR_MAX_PAGES`). No image/page leaves the machine. Tesseract/traineddata are local trust dependencies.
- **Transcription** decodes audio/video locally via bundled `imageio-ffmpeg` or a local `ffmpeg`, then runs `faster-whisper` on CPU with a locally cached model (`local_files_only=True` by default). No audio/video/transcript is uploaded. A model download happens only if the user explicitly sets `GFE_WHISPER_ALLOW_DOWNLOAD=1`; that fetches model weights only, never conversation data. Downloaded model files and local wheels are supply-chain dependencies outside this repository.
- Derived artifacts are clearly separated under `extracted/<assetId>/` and indexed; deleting `extracted/` never harms the originals.
- GUI (`customtkinter`) runs only locally, uses the same Core API and redaction rules, and has no telemetry. Its activity log mirrors sanitized events/messages. The UI/docs are English-only (no Persian/RTL/translation feature); source message text is never altered.
- Windows portable build (`packaging\windows\build_windows.ps1`) invokes local PyInstaller only at build time and then Authenticode-signs both executables via `packaging\windows\sign_portable.ps1`; `pip-audit` is run against `requirements.lock` and currently reports no known vulnerabilities.
- **Code signing (0.4.0):** the portable `gpt-full-exporter.exe` and `gpt-full-exporter-gui.exe` are signed with a local self-signed Authenticode certificate (`CN=GPT-Full-Exporter Local Code Signing`, RSA-3072/SHA-256, 3-year validity; private key non-exportable in the current Windows user's certificate store). The public certificate is exported as `GPTFullExporter-CodeSigning.cer` beside the EXEs and in the portable ZIP; the local build imports it into the current user's Root and TrustedPublisher stores so `Get-AuthenticodeSignature` reports `Valid` on this machine. A self-signed certificate does **not** remove Windows SmartScreen/"Unknown publisher" warnings on other machines unless its `.cer` is imported; for universal trust rebuild with a CA-issued code-signing certificate via `-CertSubject`/`-CertThumbprint`. No installer is built in 0.4.0 (portable bundle only, per owner request); `installer.iss` is retained for a later phase.
