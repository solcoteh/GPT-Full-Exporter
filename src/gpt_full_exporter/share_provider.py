"""ChatGPT public Share acquisition (structured API + HTML embedded state + browser fallback)."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from .browser_adapter import browser_available, fetch_with_browser
from .config import ExportConfig
from .errors import (
    ERR_SCHEMA_UNKNOWN,
    ERR_SHARE_PARSE_MISMATCH,
    ERR_SHARE_UNAVAILABLE,
    ExporterError,
    SourceFormatError,
    SourceUnavailableError,
)
from .events import EventEmitter
from .http_client import HttpClient
from .models import utc_now_iso
from .url_policy import ShareRef, parse_share_url, redact_url, redact_text
from .version import ACQUISITION_VERSION, PARSER_VERSION

logger = logging.getLogger("gpt_full_exporter.acquisition")

SCRIPT_JSON_RE = re.compile(r"<script[^>]*\btype\s*=\s*[\"']application/json[\"'][^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL)


@dataclass
class AcquiredShare:
    share: ShareRef
    raw: dict[str, Any]
    raw_bytes: bytes
    raw_sha256: str
    raw_exact_server_bytes: bool
    method: str
    parser_version: str
    attempts: list[dict[str, Any]] = field(default_factory=list)
    page_html: Optional[bytes] = None
    page_html_sha256: Optional[str] = None
    warnings: list[dict[str, Any]] = field(default_factory=list)

    def to_public_dict(self) -> dict[str, Any]:
        return {
            "provider": self.share.provider,
            "shareId": self.share.share_id,
            "shareUrl": self.share.canonical_url,
            "method": self.method,
            "parserVersion": self.parser_version,
            "rawBytes": len(self.raw_bytes),
            "rawSha256": self.raw_sha256,
            "rawExactServerBytes": self.raw_exact_server_bytes,
            "pageHtmlBytes": len(self.page_html) if self.page_html else None,
            "pageHtmlSha256": self.page_html_sha256,
            "attempts": self.attempts,
            "warnings": self.warnings,
        }


def _find_conversation_in_json(obj: Any, depth: int = 0) -> Optional[dict[str, Any]]:
    """Recursively locate a conversation-shaped object (mapping + current_node) in parsed JSON."""
    if depth > 12:
        return None
    if isinstance(obj, dict):
        if isinstance(obj.get("mapping"), dict) and obj.get("mapping") and ("current_node" in obj or "conversation_id" in obj):
            return obj
        # Prefer known loader keys first
        for key in ("serverResponse", "loaderData", "conversation", "data", "state", "routes/share.$shareId.($action)"):
            if key in obj:
                found = _find_conversation_in_json(obj[key], depth + 1)
                if found is not None:
                    return found
        for k, v in obj.items():
            if isinstance(v, (dict, list)):
                found = _find_conversation_in_json(v, depth + 1)
                if found is not None:
                    return found
    elif isinstance(obj, list):
        for v in obj:
            found = _find_conversation_in_json(v, depth + 1)
            if found is not None:
                return found
    return None


def parse_html_share_state(html_bytes: bytes) -> Optional[dict[str, Any]]:
    """Safely parse embedded JSON share state from HTML without evaluating scripts."""
    try:
        html = html_bytes.decode("utf-8", errors="replace")
    except Exception:
        return None
    for m in SCRIPT_JSON_RE.finditer(html):
        chunk = m.group(1).strip()
        if not chunk:
            continue
        try:
            data = json.loads(chunk)
        except Exception:
            continue
        found = _find_conversation_in_json(data)
        if found is not None:
            return found
    # Some pages embed a JSON object inside a plain script assignment; try a balanced-brace
    # scan only on script bodies that mention the required keys, without executing anything.
    for m in re.finditer(r"<script\b[^>]*>(.*?)</script>", html, flags=re.IGNORECASE | re.DOTALL):
        body = m.group(1)
        if '"mapping"' not in body or '"current_node"' not in body:
            continue
        for marker in ("{", "["):
            start = body.find(marker)
            # attempt from first '{' containing mapping; parse via JSONDecoder.raw_decode (safe JSON only)
            if start < 0:
                continue
            try:
                obj, _ = json.JSONDecoder().raw_decode(body[start:])
                found = _find_conversation_in_json(obj)
                if found is not None:
                    return found
            except Exception:
                continue
    return None


def _validate_raw_conversation(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise SourceFormatError(ERR_SHARE_PARSE_MISMATCH, "Share payload is not a JSON object", retryable=False)
    mapping = raw.get("mapping")
    if not isinstance(mapping, dict) or not mapping:
        raise SourceFormatError(ERR_SCHEMA_UNKNOWN, "Share payload has no conversation mapping", retryable=False)
    return raw


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def acquire_share(
    share_url: str,
    config: ExportConfig,
    http: HttpClient,
    emitter: Optional[EventEmitter] = None,
    cancel_event: Optional[threading.Event] = None,
) -> AcquiredShare:
    share = parse_share_url(share_url)
    attempts: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    t0 = time.monotonic()
    if emitter:
        emitter.emit("scan_started", shareUrl=share.canonical_url, provider=share.provider)

    def record(method: str, status: str, *, http_status: Optional[int] = None, error_code: Optional[str] = None, error: Optional[str] = None, byte_count: Optional[int] = None, sha: Optional[str] = None, started: Optional[float] = None) -> None:
        attempts.append({
            "method": method,
            "attemptedAt": utc_now_iso(),
            "durationMs": int((time.monotonic() - (started or t0)) * 1000),
            "status": status,
            "httpStatus": http_status,
            "errorCode": error_code,
            "error": redact_text(error)[:300] if error else None,
            "bytes": byte_count,
            "sha256": sha,
            "parserVersion": PARSER_VERSION,
            "acquisitionVersion": ACQUISITION_VERSION,
        })

    raw: Optional[dict[str, Any]] = None
    raw_bytes: Optional[bytes] = None
    raw_exact = False
    method_used: Optional[str] = None
    primary_error: Optional[ExporterError] = None

    # Step 1: structured public API
    started = time.monotonic()
    if config.force_browser_fallback:
        record("structured_public_api", "skipped", error_code="forced_browser_fallback", error="Skipped by --browser-fallback-only diagnostic mode", started=started)
    else:
        try:
            body, meta = http.fetch_share_raw(share.share_id, share.canonical_url, cancel_event=cancel_event)
            parsed = _validate_raw_conversation(json.loads(body.decode("utf-8")))
            raw, raw_bytes, raw_exact = parsed, body, True
            method_used = "structured_public_api"
            record("structured_public_api", "success", http_status=meta.get("httpStatus"), byte_count=len(body), sha=_sha256(body), started=started)
        except ExporterError as exc:
            primary_error = exc
            record("structured_public_api", "failed", error_code=exc.code, error=exc.message, started=started)
        except Exception as exc:  # malformed JSON etc.
            primary_error = SourceFormatError(ERR_SHARE_PARSE_MISMATCH, f"Share API response could not be parsed: {type(exc).__name__}", retryable=False)
            record("structured_public_api", "failed", error_code=primary_error.code, error=str(exc), started=started)

    # Step 2: HTML public page / embedded state (also used for optional page snapshot)
    page_html: Optional[bytes] = None
    page_meta: Optional[dict[str, Any]] = None
    started = time.monotonic()
    if config.force_browser_fallback:
        record("html_page_snapshot", "skipped", error_code="forced_browser_fallback", error="Skipped by --browser-fallback-only diagnostic mode", started=started)
    else:
        try:
            page_bytes, page_meta = http.fetch_share_page(share.canonical_url, cancel_event=cancel_event)
            if page_bytes:
                page_html = page_bytes
                record("html_page_snapshot", "success", http_status=page_meta.get("httpStatus"), byte_count=len(page_bytes), sha=_sha256(page_bytes), started=started)
            else:
                record("html_page_snapshot", "failed", http_status=page_meta.get("httpStatus") if page_meta else None, error_code=ERR_SHARE_UNAVAILABLE, error="empty page", started=started)
        except ExporterError as exc:
            page_meta = None
            record("html_page_snapshot", "failed", error_code=exc.code, error=exc.message, started=started)
            warnings.append({"code": "page_snapshot_failed", "message": exc.message})

    embedded_state = parse_html_share_state(page_html) if page_html else None
    if raw is None and page_html:
        started = time.monotonic()
        embedded = embedded_state
        if embedded is not None:
            try:
                parsed = _validate_raw_conversation(embedded)
                raw = parsed
                raw_bytes = json.dumps(parsed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                raw_exact = False
                method_used = "html_embedded_state"
                record("html_embedded_state", "success", http_status=page_meta.get("httpStatus") if page_meta else None, byte_count=len(raw_bytes), sha=_sha256(raw_bytes), started=started)
            except ExporterError as exc:
                record("html_embedded_state", "failed", error_code=exc.code, error=exc.message, started=started)
        else:
            record("html_embedded_state", "not_found", error_code=ERR_SHARE_PARSE_MISMATCH, error="no embedded conversation JSON found in public HTML", started=started)

    # Step 3: browser fallback (optional) when structured API + HTML state failed
    if raw is None and config.browser_fallback:
        started = time.monotonic()
        if browser_available():
            try:
                result = fetch_with_browser(share.canonical_url, share.share_id, config, cancel_event=cancel_event)
                parsed = _validate_raw_conversation(result["raw"])
                raw = parsed
                raw_bytes = json.dumps(parsed, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                raw_exact = bool(result.get("rawExactServerBytes", False))
                method_used = result.get("method") or "browser_fallback"
                if result.get("page_html") and not page_html:
                    page_html = str(result["page_html"]).encode("utf-8", errors="replace")
                if method_used == "dom_fallback":
                    warnings.append({"code": "dom_fallback_used", "message": "Structured data was unavailable; only visible DOM text was captured. Coverage is limited."})
                record(method_used, "success", byte_count=len(raw_bytes), sha=_sha256(raw_bytes), started=started)
            except ExporterError as exc:
                record("browser_fallback", "failed", error_code=exc.code, error=exc.message, started=started)
            except Exception as exc:
                record("browser_fallback", "failed", error_code=ERR_SHARE_UNAVAILABLE, error=f"{type(exc).__name__}: {exc}", started=started)
        else:
            record("browser_fallback", "skipped", error_code="browser_unavailable", error="Playwright not installed")

    # A full app-shell page snapshot with no embedded conversation state is not useful evidence;
    # keep small snapshots and snapshots needed for acquisition/DOM fallback, drop multi-MB shells.
    if page_html is not None and len(page_html) > 1_000_000 and method_used != "dom_fallback" and embedded_state is None:
        page_html = None
        attempts.append({
            "method": "page_snapshot_omitted",
            "attemptedAt": utc_now_iso(),
            "durationMs": 0,
            "status": "skipped",
            "httpStatus": page_meta.get("httpStatus") if page_meta else None,
            "errorCode": "large_app_shell_without_conversation_state",
            "error": "Public page HTML was a multi-megabyte app shell without embedded conversation state; omitted to avoid archive bloat.",
            "bytes": None,
            "sha256": None,
            "parserVersion": PARSER_VERSION,
            "acquisitionVersion": ACQUISITION_VERSION,
        })
        warnings.append({"code": "page_snapshot_omitted", "message": "Public page HTML snapshot was omitted (large app shell without embedded conversation state)."})

    if raw is None or raw_bytes is None or method_used is None:
        # Build a clear error: keep primary share error if permanent (404/410/401/403), else generic unavailable.
        if primary_error is not None and primary_error.code in ("share_expired_or_deleted", "auth_required"):
            raise primary_error
        details = {"attempts": attempts, "primaryError": primary_error.to_dict() if primary_error else None}
        raise SourceUnavailableError(
            ERR_SHARE_UNAVAILABLE,
            "Could not acquire share data from any permitted acquisition method",
            retryable=bool(primary_error.retryable) if primary_error else False,
            details=details,
        )

    acq = AcquiredShare(
        share=share,
        raw=raw,
        raw_bytes=raw_bytes,
        raw_sha256=_sha256(raw_bytes),
        raw_exact_server_bytes=raw_exact,
        method=method_used,
        parser_version=PARSER_VERSION,
        attempts=attempts,
        page_html=page_html if config.keep_page_snapshot else None,
        page_html_sha256=_sha256(page_html) if (config.keep_page_snapshot and page_html) else None,
        warnings=warnings,
    )
    if emitter:
        emitter.emit("source_acquired", method=method_used, bytes=len(raw_bytes), sha256=acq.raw_sha256, shareId=share.share_id, exactServerBytes=raw_exact)
    return acq
