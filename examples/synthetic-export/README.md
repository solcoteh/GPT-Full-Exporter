# Synthetic Share test

- **Source URL:** https://chatgpt.com/share/11111111-2222-3333-4444-555555555555
- **Share ID:** `11111111-2222-3333-4444-555555555555`
- **Exported:** 2026-12-31T15:35:09.168Z
- **Tool:** GPT-Full-Exporter 0.3.0
- **Result status:** `partial` (selected_assets_unavailable_at_source, selected_assets_reference_only, reason:sandbox_path_without_file_id, reason:source_safety_check_failed, reason:file_not_found)

## What is in this archive

| Path | Purpose |
|---|---|
| `conversation.visible.md` | Readable main conversation (visible user/assistant turns) with local links for verified files |
| `conversation.md` | Full readable view: visible conversation + thinking, tool calls/outputs, hidden/internal nodes, branches, inventory, web media and references |
| `conversation.html` | Safe offline viewer (no scripts, no remote auto-load); open it in any modern browser |
| `conversation.txt` | Simple plain-text transcript |
| `conversation.pdf` | Optional local PDF rendering of the offline HTML (when requested and available) |
| `conversation.json` | Normalized, lossless-oriented structured conversation (nodes, messages, assets summary, counts, acquisition) |
| `manifest.json` | Complete inventory: every discovered asset/reference with status, path, hashes and provenance |
| `links.json` | All discovered URLs/link occurrences and file reference mappings |
| `report.json` / `report.md` | Machine- and human-readable completeness/coverage report, limitations and failures |
| `verification.json` | Result of independent verification run on this archive |
| `checksums.sha256` | SHA-256 of every archive file (except itself) |
| `raw/share-response.json` | Exact raw bytes returned by the public share data endpoint (if acquired); private/local-only |
| `raw/page.html` | Public share page snapshot (optional, for debugging; not rendered as trusted content) |
| `raw/sources-index.json` | Acquisition methods, timestamps, parser versions and artifacts provenance |
| `files/` | Original files: `uploaded/`, `generated/`, `other/` (PDF, DOCX, HTML, media, archives, etc. — arbitrary extensions preserved) |
| `assets/` | Web media discovered in the conversation (`external-media/images|video|audio|other/`) and inline data files (`inline/`) |
| `extracted/` | Optional derived extraction (only with `--extract-contents`); originals in `files/` are never modified |
| `logs/export.log` | Sanitized run log (no cookies, tokens or signed URLs) |

## Offline viewing

1. Extract the ZIP (if you downloaded the ZIP) or open this folder directly.
2. Open `conversation.html` in a browser for a safe offline read; it uses only local CSS and local archived files. External links are plain links and are not loaded automatically.
3. For reading in a Markdown app, open `conversation.visible.md` (main view) or `conversation.md` (everything).
4. Verify integrity any time with: `gpt-full-exporter verify <this-folder-or-zip>`

## Important interpretation notes

- `complete_within_discovered_scope` means every **selected asset discovered in the public share snapshot** was downloaded and verified. It is **not** a claim about private/deleted/redacted content or what the original account may contain.
- `unavailable` / `failed` / `reference_only` assets are kept in the inventory with their exact reason. They are never silently dropped or counted as downloaded.
- `reference_only` means a link such as a sandbox path exists, but the public share exposes no downloadable file identity for it.
- `excluded_by_user` assets were left out by selection; the result status applies only to the selected scope.
- Web-search result thumbnails/full hosted images and generated image widgets are archived as web media variants when legitimately downloadable. External `original_content_url` provenance is recorded as a reference, not downloaded by default.
- Raw HTML/JS/SVG/PDF/office files are untrusted data. They are stored as-is under `files/` and are **never executed or rendered inline**; the offline viewer escapes message HTML and never runs scripts.
- Signed/expiring URLs and credentials are redacted from reports/logs. `raw/` files may contain the data the public share exposed; treat the archive as private.

## Status summary

- Discovered assets: **18**; selected: **18**; excluded by user: **0**
- Verified: **14**; unavailable: **2**; failed: **0**; partial: **0**; reference_only: **2**

See `report.md` and `manifest.json` for the full per-asset table and reasons.

## Privacy and non-affiliation

GPT-Full-Exporter is a local-first tool and is not affiliated with, endorsed by, or sponsored by OpenAI. It only processes Share data that the public link exposes and that the user is authorized to archive. No data is uploaded to third-party services by this tool; no telemetry is included.
