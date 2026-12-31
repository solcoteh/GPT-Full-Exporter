"""English-only message catalog for CLI and archive text.

The product is English-only; the lookup helper keeps a stable key-based API for
future contributors. Source conversation text in any language is preserved
verbatim in archives (lossless), while the application UI stays English/LTR.
"""
from __future__ import annotations

from typing import Any

DEFAULT_LOCALE = "en"
SUPPORTED_LOCALES = ("en",)

_MESSAGES: dict[str, str] = {
    "app.tagline": "Local-first archival exporter for public ChatGPT Share conversations",
    "scan.started": "Scanning share: {url}",
    "scan.source_acquired": "Source acquired via {method} ({bytes} bytes, sha256 {sha})",
    "scan.assets_discovered": "Discovered {assets} asset(s) and {links} link reference(s)",
    "scan.done": "Scan complete: {nodes} nodes, {user} user messages, {assistant} assistant replies, {assets} assets",
    "export.started": "Starting export: {share_id}",
    "export.output_dir": "Output directory: {path}",
    "export.asset_verified": "Verified {asset_id}: {name} ({bytes} bytes)",
    "export.asset_unavailable": "{asset_id}: {name} unavailable ({reason})",
    "export.asset_failed": "{asset_id}: {name} failed ({reason})",
    "export.asset_excluded": "{asset_id}: {name} excluded by selection ({reason})",
    "export.completed": "Export {status}: {archive}",
    "export.status.complete_within_discovered_scope": "complete within discovered scope",
    "export.status.partial": "partial",
    "export.status.unavailable": "unavailable",
    "export.status.failed": "failed",
    "export.status.cancelled": "cancelled",
    "export.summary": "Verified {verified}/{selected} selected assets; unavailable {unavailable}; failed {failed}; excluded {excluded}",
    "export.zip_created": "ZIP created and verified: {path} ({bytes} bytes)",
    "verify.ok": "Verification passed: {target}",
    "verify.failed": "Verification failed: {target} ({errors} error(s))",
    "batch.started": "Batch started: {count} input line(s)",
    "batch.duplicate": "Duplicate link skipped: {url}",
    "batch.item_done": "Batch item {index}/{total}: {status}",
    "batch.done": "Batch complete: {complete} complete, {partial} partial/unavailable, {failed} failed, {invalid} invalid",
    "resume.started": "Resuming export from {state}",
    "interactive.header": "Discovered assets:",
    "interactive.prompt_types": "Include types (comma separated, blank = all): ",
    "interactive.prompt_exclude_types": "Exclude types (comma separated, blank = none): ",
    "interactive.prompt_exclude_ids": "Exclude asset ids/names (comma separated, blank = none): ",
    "interactive.prompt_formats": "Formats (comma separated, blank = default {defaults}): ",
    "interactive.prompt_name": "Archive name (blank = auto): ",
    "cancelled": "Operation cancelled. Partial state was preserved where possible.",
    "error.invalid_share_url": "Invalid ChatGPT Share URL: {value}",
    "error.unsupported_url": "Unsupported URL: {value}",
    "error.proxy_unavailable": "SOCKS proxy support is not installed. Install the 'socks' extra (PySocks).",
    "error.pdf_unavailable": "PDF generation is unavailable: {reason}",
    "warnings.count": "{count} warning(s); see report.json/logs",
}


def t(key: str, locale: str = DEFAULT_LOCALE, **kwargs: Any) -> str:
    """Return an English message for key. `locale` is accepted for API compatibility and ignored."""
    template = _MESSAGES.get(key, key)
    try:
        return template.format(**kwargs)
    except Exception:
        return template
