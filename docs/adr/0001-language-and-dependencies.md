# ADR 0001 — Language, runtime and dependency choices

- **Status:** Accepted for Phase 1
- **Date:** 2026-12-31
- **Decision owner:** engineering (Phase 1 implementation)

## Context

The product must run on Windows 10/11 first, archive arbitrary-size files with bounded memory, parse untrusted JSON/HTML, optionally drive a browser for PDF/fallback, remain testable offline with a mock server, and expose a Core API usable by a future Windows GUI and browser-extension bridge. The previous exploratory prototype was a throwaway script with hard-coded IDs; it was explicitly not a reason to keep a language or tool.

## Options considered

| Criterion | TypeScript / Node.js | Python 3.10+ | Rust | Go |
|---|---|---|---|---|
| Web/HTTP and HTML/JSON extraction | Very good (`fetch`/undici, cheerio, Playwright); JSON is native | Very good (`requests`, stdlib `json`, `html.parser`, Playwright bindings) | Good HTTP (`reqwest`) but ecosystem for HTML/JS-heavy browser automation is thinner; Playwright support less direct | Good stdlib HTTP/JSON; HTML/JS browser automation weaker |
| Stream downloads, resume, hash, ZIP64 | Good (streams, `crypto`, archiver libs), event-loop backpressure needs care | Good (`requests` streaming, `hashlib`, `zipfile` with ZIP64; blocking I/O is simple with thread pool) | Excellent performance and memory control | Excellent performance and single binary |
| Browser automation / PDF | Playwright is first-class | Playwright Python drives the same Chromium/Edge engine; local PDF verified | Possible via CDP/headless Chrome, more integration work | Possible via Chrome DevTools Protocol, more work |
| Tests and fixtures | Jest/Vitest good; ESM/build config adds moving parts | `unittest` built in; local `http.server` mock; zero extra test dependency; easy subprocess-free tests | Built-in tests; compile-time safety valuable | Built-in tests; compile-time safety |
| Dependency/supply-chain footprint | `node_modules` large; bundling and native deps for desktop | Tiny runtime dependency (`requests`), optional extras only when used | Cargo crates + native TLS/ring; compile times | Go modules; static binary |
| Windows compatibility | Good, but Node runtime/version management and path quirks | Good; tested on Windows 10 Pro (build 19045) + CPython 3.14.7; explicit UTF-8 console handling | Cross-compile easy; TLS backend choices | Cross-compile easy |
| Core reuse for GUI / extensions | GUI (Electron/Tauri) and browser extension can share pure TS; but core might become coupled to Node APIs | GUI can bundle Python (PyInstaller/Nuitka/Briefcase) or talk to a local core process; browser extensions always need a bridge; pure modules are isolated | GUI via Tauri; extension still needs native host; slower iteration | GUI via Wails; extension needs native host |
| Iteration speed for research-heavy schema discovery | Fast | Fast, no compile step, excellent ad-hoc data inspection | Slower compile/debug cycle | Fast compile, more verbose |
| Packaging/simple install for Phase 1 CLI | Requires Node runtime + npm install | `pip install -e .` / wheel; optional Playwright browser reuse of installed Edge on Windows | Single binary attractive but build toolchain required | Single binary attractive |

## Decision

Use **Python 3.10+** (Phase 1 core + Phase 2 GUI) with:

- **Runtime dependency:** `requests>=2.31,<3` (only mandatory third-party package).
- **Optional extras:** `PySocks>=1.7.1,<2` for SOCKS5; `playwright>=1.40,<2` for optional PDF and browser fallback; `pypdf>=4,<8` for PDF text; `pymupdf>=1.24,<3` for PDF-page OCR rendering; `py7zr>=0.20,<2` for 7z; `faster-whisper>=1,<2` for local transcription; `customtkinter>=5.2,<7` for the modern GUI.
- **External local tools (not bundled):** Tesseract OCR executable for `--ocr`; `UnRAR`/`unrar` for RAR; Edge/Chrome/Chromium for Playwright; optional `ffmpeg` fallback (bundled `imageio-ffmpeg` is normally available through faster-whisper dependencies). Build-time only: PyInstaller and Inno Setup for the Windows portable/installer build.
- **Language:** English-only UI, docs and CLI messages (owner decision, 0.3.0); no Persian/RTL localization. Arbitrary source message text is preserved losslessly.
- **Standard library** for JSON, hashing, ZIP/ZIP64, HTTP mock server, tests (`unittest`), HTML/Markdown escaping/rendering and subprocess-free orchestration.
- CLI entry point `gpt-full-exporter` (`python -m gpt_full_exporter` equivalent).

## Why not the others

- **TypeScript/Node.js** was the strongest alternative, especially for sharing pure logic with a future browser extension and for a potential Electron UI. It was rejected for Phase 1 because the build/tooling/`node_modules` surface is larger, native browser/desktop integration still needs separate packaging, and Python's blocking streaming model plus tiny dependency set produced a shorter, more auditable archival core for the time budget. The pure domain concepts (normalized schema, statuses, event contract, selection spec) are language-neutral and remain reusable if a TS UI/bridge is built later.
- **Rust** would give the best resource control and a single binary, but slower iteration for schema-discovery work, more manual Playwright/PDF integration and a much larger implementation effort for the same Phase 1 feature set.
- **Go** compiles quickly and ships a single binary, but its browser-automation/HTML extraction ergonomics are weaker than Python/Node, and nothing in the requirements needs Go's concurrency model over a small thread pool.

## Trade-offs accepted

- Requires a Python runtime on user machines; Phase 2 GUI packaging will need a bundled runtime or an installer strategy.
- Python threads (not async) are used for at most 16 concurrent downloads; this is I/O-bound and simple to reason about. SHA-256 over a completed file is streamed in 1 MiB chunks, not loaded into RAM.
- `requests` handles HTTP; optional `PySocks` is required for SOCKS5. In 0.2.0 **only SOCKS5** is supported (`IP:PORT`, `socks5://`, `socks5h://`); HTTP/HTTPS proxy types are rejected/deferred. SOCKS5 was live-tested through CLI, GUI and browser fallback.
- Browser automation is delegated to installed Edge/Chrome/Chromium via Playwright rather than bundling Chromium, reducing download size at the cost of requiring a local browser for PDF/browser fallback. Browser fallback acquisition was live-verified in 0.2.0.
- The modern GUI uses optional `customtkinter` (pure-Python Tk wrapper); Linux WSL verification used `tkinter`/CustomTkinter where display support existed. A future installer may bundle a Python runtime and these optional packages.
- OCR uses a local Tesseract executable (Apache-2.0) and transcription uses `faster-whisper` with locally cached models; this keeps conversation data on-device while adding optional heavy dependencies only for those features. Windows RAR extraction uses a local `UnRAR` executable.
- Browser extensions cannot import the Python core directly; they will use a message/native-host bridge to the local core (see roadmap).

## Consequences

- Tests run with stdlib `unittest`; no pytest dependency.
- Dependency inventory is small and pinned in `requirements.lock`; licenses are listed in `docs/dependency-inventory.md` and `THIRD_PARTY_NOTICES.md`.
- The product itself is **Free to use**; third-party licenses remain unaffected by this ADR.
