# Desktop GUI (Phase 2)

The Phase 2 GUI is a modern dark dashboard built with **CustomTkinter** (optional dependency, `pip install -e ".[gui]"`). It is a thin layer over the Core API: it never reimplements HTTP, parsing, downloading or verification.

```powershell
python -m pip install -e ".[gui]"
python -m gpt_full_exporter gui --output .\exports
# or with the console script:
gpt-full-exporter-gui
```

## Design

- Deep-navy background, rounded cards, violet/cyan/green accent palette, color-coded action buttons (violet export, amber pause, red cancel, cyan progress).
- Header with brand badge and privacy/SOCKS5/offline badges (English-only UI, LTR).
- Left scrollable control column: Source links → Output/archive/formats → **SOCKS5 proxy IP/host + Port only** → local extraction toggles (Extract / OCR / Transcribe, Whisper model, PDF engine) → render-only message/branch filter fields.
- Right dashboard: Inventory card (Share selector, search, category filter, All/None, dark striped Treeview with checkbox-style selection cells, stat chips) and Run card (Export, Pause/Resume, Cancel, Resume state…, Verify…, Open folder/Report/ZIP), thin cyan progress bar, status line, activity log.
- English-only labels/buttons/headings/tooltips in `GUI_TEXT["en"]`; no RTL/Persian toggle.

## Features

1. **One or more Share links** (one per line, `#` comments ignored) → background scan; each Share becomes an entry in the Share selector with its own selection state.
2. **Inventory table** shows asset id, category, kind, variant, name, status, size, reason and node; search/category filters apply immediately; the category filter always includes **Other** (unrecognized files/programs: `kind=unknown/other` or `category=other`, displayed as kind `Other`), and selecting/filtering them still downloads them byte-for-byte; click the `Sel` cell or press Space to toggle an asset; All/None operate on currently visible rows.
3. **Options**: output folder, archive name, formats (json/md/html/txt/zip/pdf), extract/OCR/transcribe flags, Whisper model, PDF engine, render include/exclude node ids.
4. **SOCKS5 only**: the two proxy fields accept only IP/host and port 1–65535; they are combined to `socks5h://IP:PORT` (remote DNS). HTTP/HTTPS proxy fields are intentionally absent; other proxy types are deferred.
5. **Progress**: real bytes/total/percent/speed from `download_progress` events; log lines for resolved/verified/unavailable/failed/errors.
6. **Pause / Resume / Cancel**: pause sets a cooperative `pause_event` checked by the downloader at chunk and attempt boundaries; Resume clears it; Cancel sets `cancel_event`, preserves state and allows **Resume state…** to continue via `resume_export`.
7. **Resume from state…**: pick `.state/state.json` or an export folder (works after moving the archive folder).
8. **Verify…**: choose folder/ZIP and run the independent offline verifier, with a result dialog and log.
9. **Open**: open archive folder, `report.md` or sibling ZIP after a completed/partial export.
10. **Localized UI**: English-only (LTR), no RTL/Persian language toggle.
11. **Security**: no telemetry/cloud; no downloader logic in GUI; proxy credentials are not stored; everything runs locally.

## Automated verification

- `tests/test_gui.py` — controller unit tests (selection logic, filters including **Other**, SOCKS5 IP/port validation, localization, view spec) and a Tk/CustomTkinter smoke test (skipped when CustomTkinter/display is unavailable).
- Live GUI automation executed on Windows 10: launched CustomTkinter app, entered a live public Share URL + `127.0.0.1:10808` SOCKS5 fields, clicked Scan and Export through the actual UI queue/threads, obtained verified counts (7 verified / 4 unavailable at source), screenshot captured to private `.private/gui-run/gui-screenshot.png`.
- Optional dependency: if `customtkinter` is missing, `gui` returns a clear install hint; CLI/tests for the core do not require it.
- Standalone build: `packaging\windows\build_windows.ps1 -Version 0.4.0` builds and Authenticode-signs the portable `gpt-full-exporter.exe` and `gpt-full-exporter-gui.exe` (local self-signed certificate, valid on this profile; public `.cer` in the portable ZIP). No installer is built in 0.4.0. The signed GUI EXE was extracted from the portable ZIP, launched (`GPT-Full-Exporter - Archive Studio`), and terminated cleanly.

## Not included yet

- Installer/MSI packaging (deferred in 0.4.0), auto-update, CA-issued/universally trusted code signing (portable EXEs are signed with a local self-signed certificate; see README for trust instructions).
- Drag-and-drop links, per-asset grouping trees, pause on scan/finalization (pause currently applies to downloads).
