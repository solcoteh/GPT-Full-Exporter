# Roadmap and Core API contract (0.4.0)

The core package + CLI are Phase 1; the modern desktop GUI is Phase 2 and is implemented in 0.2.0+. Version 0.3.0 added deep local extraction, English-only cleanup and Windows packaging; version 0.4.0 adds the code-signed portable bundle and the `Other` selection option for unrecognized files/programs. Browser extensions (Phase 3), an installer, cloud/account features and CA-trusted signing are not implemented in 0.4.0. The Core API below is real Python today, not pseudo-code.

## 1. Core API (available now)

```python
from pathlib import Path
from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.events import EventEmitter
from gpt_full_exporter.pipeline import (
    scan_share, scan_to_json, export_share, resume_export, batch_export, result_for_cli,
)
from gpt_full_exporter.selection import SelectionSpec, ViewSpec
from gpt_full_exporter.verification import verify_archive
```

| Concept | Actual entry point | Notes |
|---|---|---|
| Scan inventory | `outcome = scan_share(share_url, config, emitter=None, cancel_event=None)` | Returns `ScanOutcome` (`.acq`, `.graph`, `.discovery`, `.normalized`, `.links_doc`, `.http`, `.warnings`). **Caller must call `outcome.http.close()`** in `finally`. No asset bodies are downloaded. |
| Scan JSON | `scan_to_json(outcome)` | JSON-serializable inventory for GUI tables/automation. |
| Asset selection | `SelectionSpec(include_types=..., exclude_types=..., include_ids=..., exclude_ids=...)`; `apply_selection(assets, spec)` | Controls which assets are downloaded; excluded items never downloaded. |
| Render-only message/branch filter | `ViewSpec(include_nodes=..., exclude_nodes=...)`; `resolve_view(nodes, spec)` | Passed as `view=` to `export_share`. Affects MD/HTML/TXT/PDF only; raw/normalized JSON, manifest and files remain complete. |
| Execute export | `result = export_share(share_url, config, selection=None, interactive=False, emitter=None, cancel_event=None, view=None, pause_event=None)` | Result dict; `result_for_cli(result)` strips large embedded documents for transport. |
| Resume | `resume_export(state_or_dir, config_overrides=None, emitter=None, pause_event=None)` | Restores verified files by SHA, view selection and state; `resumed=True`. |
| Batch | `batch_export(input_path, config, selection=None, emitter=None, cancel_event=None, view=None)` | Independent per-URL exports and summary. |
| Verify | `verify_archive(folder_or_zip, strict=False)` | `verification.json`-shaped dict with `ok`, `errors`, `stats`. |
| Pause / Cancel | `pause_event` (set = paused) and `cancel_event` passed to `export_share`/`resume_export` | `Downloader` checks cooperate at chunk/attempt boundaries; cancel preserves `.part`/state. |

Config is immutable/validated via `ExportConfig(...).validated()`. `public_dict()` redacts proxy credentials. Test-only injection fields (`api_base`, `allow_private_network`, `interactive_io`, `chunk_size`) are not exposed as CLI flags.

Events use `EventEmitter(run_id, callback=...)`; every event has `schemaVersion` (`gpt-full-exporter.event.v1`), `sequence`, `type`, `runId`, `timestamp`, `payload`. GUI and future applications subscribe to callbacks instead of parsing console output.

### Runnable examples

- `examples/api_demo.py` — scans, exports, verifies a public Share via the Core API (no CLI imports).
- `examples/offline_synthetic_demo.py` — starts the local mock server, exports the synthetic fixture, verifies it, prints counts; no network/private data.

```powershell
python examples\offline_synthetic_demo.py
python examples\api_demo.py "https://chatgpt.com/share/<share-id>" --output .\exports --proxy 127.0.0.1:10808
```

## 2. Phase 2 — Desktop GUI (implemented in 0.2.0)

The modern CustomTkinter dashboard is in `src/gpt_full_exporter/gui.py` (see `docs/gui.md`). It is a thin layer over the Core API and does not reimplement downloading/parsing. Implemented flow:

1. **Input**: multi-line Share URLs (comments/blank lines ignored); scan validates and scans each in a background thread.
2. **Scan**: `scan_share` + `scan_to_json`; inventory table with search/category filters, Share selector, stat chips, checkbox-style `Sel` cells and All/None for visible rows.
3. **Selection**: per-Share selected asset set -> `SelectionSpec`; excluded items stay visible in the table.
4. **Options**: output folder, archive name, formats, extraction/OCR/transcription toggles, Whisper model, PDF engine, render-only include/exclude node fields, and **SOCKS5 IP/host + Port only** (built into `socks5h://IP:PORT`). No HTTP/HTTPS proxy fields.
5. **Progress/pause/cancel**: `EventEmitter` events drive progress/speed/status/log; Pause/Resume toggles `pause_event`; Cancel sets `cancel_event` and preserves state; Resume state… calls `resume_export` with a selected state file/folder.
6. **Results**: result counts/status update after export; Open folder/report/ZIP buttons; Verify… runs the independent offline verifier and shows errors/result.
7. **Language**: English-only UI (LTR); no RTL/Persian localization in this release. Source conversation text in any language is archived verbatim.
8. **Security**: local-only, no telemetry, no credentials stored, Core API redaction rules honored.

### Phase 2 status and remaining polish

- Done in 0.4.0: standalone portable bundle is produced and Authenticode-signed (local self-signed certificate) by `packaging\windows\build_windows.ps1` + `sign_portable.ps1`; no installer is built in 0.4.0. CA-issued/universal code signing and auto-update remain future work.
- Drag-and-drop links, per-asset group tree, accessibility audit with screen reader.
- Pause currently holds downloads only (not scan/render phases).
- Packaging `customtkinter`, Playwright/Edge, Tesseract, UnRAR and optional Python ML wheels into one installer (deferred).

## 3. Phase 3 — Chrome / Firefox extensions and commercialization readiness (contract only)

Browsers cannot import Python/Node modules directly (Manifest V3 service workers, CORS/host permissions, downloads API, memory limits). Reusable assets are **schemas, status vocabulary, selection/view specs, event contract, provider semantics and tests**, not direct execution of Python.

### Extension approach

- Thin extension UI communicates with a locally installed **native host/bridge** (Native Messaging or a localhost loopback service with a per-user origin/token policy) running the Core API. The extension must not silently read the user's ChatGPT cookies/profile.
- Extension-only mode may scan/preview via browser APIs with explicit user action, but must clearly mark reduced coverage and must not claim full archival parity.
- Minimal permissions: active tab/selected Share URL only; optional `downloads` for user-initiated saves; no broad history/cookies permission.
- All processing stays local; provider registrations remain pluggable (a future authorized private-conversation provider would be a separate adapter, out of scope now).

### Commercial readiness (free to use now)

- Product is **Free to use**; no pricing/paywall/account/DRM/license enforcement is added. A later paid edition or formal open-source license would be a separate owner decision.
- Branding must not use OpenAI logos/trade dress or imply official affiliation (README states non-affiliation).
- Portable Windows builds are signed since 0.4.0 (local self-signed certificate); CA-trusted signing, support bundles and installer packaging are future work.

## 4. Backlog (priority order)

1. CA-issued/universal code signing, auto-update and installer when requested; accessibility polish (signed portable bundle already produced).
2. Offline/import adapter: re-render/normalize from an existing raw snapshot without network.
3. egress-firewall/pinned-IP hardening for the documented DNS-rebinding residual risk.
4. Progress reporting for OCR/transcription and additional edge-case coverage for nested/extracted archives.
5. CI matrix and packaged builds (Linux WSL already verified; macOS low priority per owner).
6. Phase 3 extension bridge + minimal-permission Chrome/Firefox UI.
7. Optional future provider adapters (only with authorization and scope).
