"""Streaming, resumable, verified asset downloader with bounded concurrency."""
from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

from .config import ExportConfig
from .errors import (
    ERR_CONTENT_TYPE_MISMATCH,
    ERR_DISK_SPACE,
    ERR_FILE_NOT_FOUND,
    ERR_FILE_SAFETY_BLOCKED,
    ERR_HASH_MISMATCH,
    ERR_HTML_INSTEAD_OF_FILE,
    ERR_NETWORK,
    ERR_RATE_LIMITED,
    ERR_SIZE_MISMATCH,
    ERR_TIMEOUT,
    ERR_URL_EXPIRED,
    CancelledError,
    DownloadError,
    ExporterError,
)
from .events import EventEmitter
from .file_utils import (
    detect_mime_from_bytes,
    extension_from_mime,
    extension_from_name,
    kind_matches,
    looks_like_html,
    sanitize_filename,
)
from .http_client import HttpClient
from .models import (
    Asset,
    STATUS_DOWNLOADING,
    STATUS_EXCLUDED,
    STATUS_FAILED,
    STATUS_PARTIAL,
    STATUS_REFERENCE_ONLY,
    STATUS_SELECTED,
    STATUS_UNAVAILABLE,
    STATUS_VERIFIED,
    utc_now_iso,
)
from .storage import PathAllocator
from .url_policy import host_of, is_sensitive_url, redact_text, redact_url

logger = logging.getLogger("gpt_full_exporter.downloader")


class Downloader:
    def __init__(
        self,
        config: ExportConfig,
        http: HttpClient,
        *,
        share_id: str,
        share_url: str,
        export_dir: Path,
        allocator: PathAllocator,
        emitter: Optional[EventEmitter] = None,
        cancel_event: Optional[threading.Event] = None,
        pause_event: Optional[threading.Event] = None,
        update_callback: Optional[Callable[[Asset], None]] = None,
        logger_: Optional[logging.Logger] = None,
    ) -> None:
        self.config = config
        self.http = http
        self.share_id = share_id
        self.share_url = share_url
        self.export_dir = Path(export_dir)
        self.allocator = allocator
        self.emitter = emitter
        self.cancel_event = cancel_event or threading.Event()
        # Event set means "paused" (GUI controls this; CLI leaves it unset).
        self.pause_event = pause_event or threading.Event()
        self.update_callback = update_callback
        self.log = logger_ or logger
        self.work_dir = self.export_dir / ".work"
        self.work_dir.mkdir(parents=True, exist_ok=True)
        self._emit_lock = threading.Lock()

    # ---------------- helpers ----------------
    def _emit(self, event_type: str, **payload: Any) -> None:
        if self.emitter:
            with self._emit_lock:
                self.emitter.emit(event_type, **payload)

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise CancelledError()

    def _wait_if_paused(self) -> None:
        """Block cooperatively while paused; cancellation still wins."""
        while self.pause_event.is_set():
            if self.cancel_event.is_set():
                raise CancelledError()
            time.sleep(0.1)

    def _update(self, asset: Asset) -> None:
        if self.update_callback:
            try:
                self.update_callback(asset)
            except Exception:
                self.log.exception("State update callback failed for %s", asset.asset_id)

    def _dir_for(self, asset: Asset) -> str:
        if asset.category == "inline":
            return "assets/inline"
        if asset.category == "web_media":
            if asset.kind == "image":
                return "assets/external-media/images"
            if asset.kind == "video":
                return "assets/external-media/video"
            if asset.kind == "audio":
                return "assets/external-media/audio"
            return "assets/external-media/other"
        if asset.category == "uploaded":
            return "files/uploaded"
        if asset.category == "generated":
            return "files/generated"
        return "files/other"

    def _provisional_name(self, asset: Asset) -> tuple[str, bool]:
        """Return (filename, extension_known)."""
        name = asset.original_name or (asset.names[0] if asset.names else None)
        ext = extension_from_name(name) or extension_from_mime(asset.mime_declared)
        if name:
            base = sanitize_filename(name, fallback=asset.asset_id)
            if ext and os.path.splitext(base)[1].lower() != ext.lower():
                # Original name had no extension; add known mime extension.
                stem = os.path.splitext(base)[0] if os.path.splitext(base)[1] else base
                base = f"{stem}{ext}"
            if os.path.splitext(base)[1]:
                return base, True
            return base, False
        if asset.category == "web_media":
            suffix = asset.variant_role or "image"
            num = asset.asset_id.split("-")[-1]
            base = f"web-{num}-{suffix}"
            if ext:
                return base + ext, True
            return base, False
        # fallback
        fid = asset.source_id or asset.asset_id
        if ext:
            return f"{fid}{ext}", True
        return fid, False

    def plan_paths(self, assets: list[Asset], selected_ids: set[str]) -> None:
        """Reserve initial storage paths for all selected, downloadable assets.

        Must be called in the main thread before workers start. Already verified
        assets with a storage_path from a previous run reserve that path.
        """
        for asset in assets:
            if asset.asset_id not in selected_ids:
                continue
            if asset.storage_path and asset.status == STATUS_VERIFIED:
                asset.runtime["planned_path"] = asset.storage_path
                self.allocator.reserve_existing(asset.storage_path)
                continue
            if asset.status == STATUS_REFERENCE_ONLY or (not asset.source_id and asset.category not in ("web_media", "inline")):
                continue
            directory = self._dir_for(asset)
            name, known = self._provisional_name(asset)
            rel = self.allocator.allocate(directory, name, fallback=asset.asset_id)
            asset.runtime["planned_path"] = rel
            asset.runtime["planned_ext_known"] = known

    def _refresh_planned_path_after_detection(self, asset: Asset, asset_id: str, detected_mime: str) -> str:
        rel = asset.runtime.get("planned_path")
        if not rel:
            rel = self.allocator.allocate(self._dir_for(asset), self._provisional_name(asset)[0], fallback=asset_id)
            asset.runtime["planned_path"] = rel
        ext = extension_from_name(rel)
        known = bool(asset.runtime.get("planned_ext_known"))
        det_ext = extension_from_mime(detected_mime)
        if det_ext and (not ext or not known or ext.lower() in (".bin", ".part")):
            directory = os.path.dirname(rel).replace("\\", "/")
            stem = os.path.splitext(os.path.basename(rel))[0]
            if stem.lower().endswith(".part"):
                stem = stem[:-5]
            new_name = stem + det_ext
            new_rel = self.allocator.replace_extension(rel, new_name)
            asset.runtime["planned_path"] = new_rel
            return new_rel
        return rel

    # ---------------- disk/space ----------------
    def _check_disk_space(self, export_dir: Path, expected_size: Optional[int]) -> None:
        try:
            usage = shutil.disk_usage(export_dir if export_dir.exists() else export_dir.parent)
        except Exception:
            return
        need = int(expected_size) if expected_size and expected_size > 0 else 0
        margin = max(20 * 1024 * 1024, int(need * 0.05))
        if usage.free < need + margin:
            raise DownloadError(
                ERR_DISK_SPACE,
                f"Insufficient free disk space: need about {need + margin} bytes, free {usage.free}",
                status="failed",
                retryable=False,
            )

    # ---------------- inline assets ----------------
    def _download_inline(self, asset: Asset) -> None:
        data: bytes = asset.runtime.get("inline_bytes") or b""
        if not data and asset.extra.get("inlineBase64"):
            import base64
            data = base64.b64decode(asset.extra["inlineBase64"])
        if not data:
            raise DownloadError(ERR_HASH_MISMATCH, "Inline asset has no bytes after rediscovery", status="failed", retryable=False)
        sha = hashlib.sha256(data).hexdigest()
        if asset.expected_sha256 and sha != asset.expected_sha256:
            raise DownloadError(ERR_HASH_MISMATCH, "Inline asset hash mismatch", status="failed", retryable=False)
        rel = asset.runtime.get("planned_path")
        if not rel:
            rel = self.allocator.allocate(self._dir_for(asset), self._provisional_name(asset)[0], fallback=asset.asset_id)
            asset.runtime["planned_path"] = rel
        dest = self.allocator.abs_path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = self.work_dir / f"{asset.asset_id}.part"
        with open(part, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        self._check_disk_space(self.export_dir, len(data))
        os.replace(part, dest)
        asset.storage_path = rel
        asset.size_actual = len(data)
        asset.sha256 = sha
        asset.mime_detected = asset.mime_declared or detect_mime_from_bytes(data[:512])
        asset.size_verified = (asset.size_declared is not None and int(asset.size_declared) == asset.size_actual) if asset.size_declared is not None else None
        asset.hash_verified = True if asset.expected_sha256 else None
        asset.validation = {"size": asset.size_verified, "hash": asset.hash_verified, "contentType": True, "method": "inline-bytes"}
        asset.set_status(STATUS_VERIFIED, reason_code=None, reason=None, retryable=False)
        asset.download = {
            "attempts": 1,
            "httpStatus": None,
            "bytesDownloaded": len(data),
            "resumed": False,
            "source": "inline",
            "completedAt": utc_now_iso(),
            "startedAt": utc_now_iso(),
        }

    # ---------------- network download ----------------
    def _meta_path(self, asset: Asset) -> Path:
        return self.work_dir / f"{asset.asset_id}.meta.json"

    def _read_meta(self, asset: Asset) -> dict[str, Any]:
        p = self._meta_path(asset)
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _write_meta(self, asset: Asset, meta: dict[str, Any]) -> None:
        p = self._meta_path(asset)
        tmp = p.with_suffix(".tmp")
        try:
            tmp.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            pass

    def _resolve_source(self, asset: Asset) -> dict[str, Any]:
        """Resolve asset to {'url': str, 'allowed_hosts': tuple|None, 'source_kind': str, ...}."""
        if asset.category == "web_media":
            url = asset.runtime.get("download_url") or asset.source_url
            if not url or not str(url).startswith(("http://", "https://")):
                raise DownloadError(ERR_URL_EXPIRED, "Web media asset has no usable URL", status="failed", retryable=False)
            return {"url": str(url), "allowed_hosts": None, "source_kind": "web_media"}
        if asset.source_id:
            try:
                info = self.http.resolve_share_file(self.share_id, asset.source_id, self.share_url, cancel_event=self.cancel_event)
            except DownloadError:
                raise
            except ExporterError as exc:
                raise DownloadError(exc.code, exc.message, status="failed", retryable=exc.retryable) from exc
            if info.get("file_name") and not asset.original_name:
                asset.add_name(info["file_name"])
            if info.get("mime_type") and not asset.mime_declared:
                asset.mime_declared = info["mime_type"]
            if info.get("size") is not None and asset.size_declared is None:
                try:
                    asset.size_declared = int(info["size"])
                except Exception:
                    pass
            allowed = ("oaiusercontent.com", "openai.com", host_of(self.http.api_base), "chatgpt.com")
            return {"url": info["download_url"], "allowed_hosts": allowed, "source_kind": "share_file", "resolvedSize": info.get("size"), "resolvedMime": info.get("mime_type"), "resolvedName": info.get("file_name")}
        raise DownloadError(ERR_FILE_NOT_FOUND, "Asset has no resolvable identity", status="failed", retryable=False)

    def _download_network(self, asset: Asset) -> None:
        started_iso = utc_now_iso()
        part = self.work_dir / f"{asset.asset_id}.part"
        meta = self._read_meta(asset)
        self._check_cancel()
        source = self._resolve_source(asset)
        url = source["url"]
        allowed_hosts = source.get("allowed_hosts")
        # Expected size may become known after resolution.
        if source.get("resolvedSize") is not None and asset.size_declared is None:
            asset.size_declared = int(source["resolvedSize"])
        if source.get("resolvedMime") and not asset.mime_declared:
            asset.mime_declared = source["resolvedMime"]
        if source.get("resolvedName") and not asset.original_name:
            asset.add_name(source["resolvedName"])
            asset.original_name = source["resolvedName"]
        expected_size = asset.size_declared
        self._check_disk_space(self.export_dir, expected_size)
        self._emit("asset_resolved", assetId=asset.asset_id, sourceId=asset.source_id, resolvedHost=host_of(url))
        self._emit("download_started", assetId=asset.asset_id, name=asset.original_name, expectedBytes=expected_size, resumed=part.exists() and part.stat().st_size > 0)
        asset.download = {
            "attempts": 0,
            "httpStatus": None,
            "bytesDownloaded": 0,
            "resumed": False,
            "rangeSupported": None,
            "resolvedHost": host_of(url),
            "resolvedUrlRedacted": redact_url(url),
            "startedAt": started_iso,
            "completedAt": None,
        }
        attempts = self.config.retries + 1
        last_error: Optional[DownloadError] = None
        refreshed_url = False
        for attempt in range(1, attempts + 1):
            self._wait_if_paused()
            self._check_cancel()
            asset.download["attempts"] = attempt
            # Decide resume only when previous metadata has validators.
            use_range = False
            existing_size = part.stat().st_size if part.exists() else 0
            etag = meta.get("etag")
            last_modified = meta.get("lastModified")
            if existing_size > 0 and (etag or last_modified):
                use_range = True
            headers: dict[str, str] = {}
            if use_range:
                headers["Range"] = f"bytes={existing_size}-"
                if etag:
                    headers["If-Range"] = etag
                elif last_modified:
                    headers["If-Range"] = last_modified
            try:
                resp, final_url = self.http.open_external_stream(url, headers=headers, cancel_event=self.cancel_event, allowed_host_suffixes=allowed_hosts)
            except DownloadError as exc:
                last_error = exc
                if not exc.retryable or attempt >= attempts:
                    raise
                self._sleep_backoff(attempt)
                continue
            status = resp.status_code
            if status in (401, 403, 404, 410) and source["source_kind"] == "share_file" and not refreshed_url:
                # Signed URL expired or revoked: refresh through the normal resolver once.
                resp.close()
                refreshed_url = True
                try:
                    source = self._resolve_source(asset)
                    url = source["url"]
                    allowed_hosts = source.get("allowed_hosts")
                    self._emit("asset_resolved", assetId=asset.asset_id, sourceId=asset.source_id, resolvedHost=host_of(url), refreshed=True)
                    attempt -= 1 if attempt > 1 else 0
                    continue
                except DownloadError as exc:
                    last_error = exc
                    raise
            if status in (429, 500, 502, 503, 504, 408):
                wait = self.http._retry_after_seconds(resp, default=None) if status in (429, 503) else 0.0
                resp.close()
                last_error = DownloadError(ERR_RATE_LIMITED if status == 429 else ERR_NETWORK, f"Media download returned HTTP {status}", status="failed", retryable=True, http_status=status)
                if attempt >= attempts:
                    raise last_error
                self._sleep_backoff(attempt, wait)
                continue
            if status == 416:
                resp.close()
                if expected_size and existing_size == int(expected_size):
                    # Already complete partial; validate and promote below.
                    meta_complete = dict(meta)
                    break_after = True
                    # fall through by creating a sentinel: handle directly below
                    return self._finalize_existing_part(asset, part, source, started_iso, meta)
                if part.exists():
                    try:
                        part.unlink()
                    except Exception:
                        pass
                meta = {}
                if attempt >= attempts:
                    raise DownloadError(ERR_NETWORK, "Server rejected range and no complete part exists", status="failed", retryable=True, http_status=416)
                continue
            if status not in (200, 206):
                resp.close()
                if status in (401, 403, 404, 410):
                    raise DownloadError(ERR_URL_EXPIRED, f"Media download returned HTTP {status}", status="failed", retryable=False, http_status=status)
                last_error = DownloadError(ERR_NETWORK, f"Media download returned HTTP {status}", status="failed", retryable=status >= 500, http_status=status)
                if not last_error.retryable or attempt >= attempts:
                    raise last_error
                self._sleep_backoff(attempt)
                continue
            # Validate/choose append vs restart.
            resp_etag = resp.headers.get("ETag")
            resp_lm = resp.headers.get("Last-Modified")
            content_length = None
            if resp.headers.get("Content-Length"):
                try:
                    content_length = int(resp.headers["Content-Length"])
                except Exception:
                    content_length = None
            append = False
            if status == 206:
                cr = resp.headers.get("Content-Range", "")
                # Expected format: bytes <start>-<end>/<total>
                ok_range = False
                if cr.startswith("bytes "):
                    try:
                        rng, total_s = cr[6:].split("/", 1)
                        start_s = rng.split("-", 1)[0]
                        start = int(start_s)
                        ok_range = start == existing_size
                        if total_s.strip().isdigit() and expected_size is None:
                            expected_size = int(total_s.strip())
                            asset.size_declared = expected_size
                    except Exception:
                        ok_range = False
                same_validator = True
                if etag and resp_etag and etag != resp_etag:
                    same_validator = False
                if last_modified and resp_lm and last_modified != resp_lm:
                    same_validator = False
                if ok_range and same_validator and existing_size > 0:
                    append = True
                    asset.download["resumed"] = True
                    asset.download["rangeSupported"] = True
                else:
                    # Server sent unexpected range; restart from scratch.
                    resp.close()
                    try:
                        part.unlink()
                    except Exception:
                        pass
                    meta = {}
                    existing_size = 0
                    if attempt >= attempts:
                        raise DownloadError(ERR_NETWORK, "Invalid partial response from server", status="failed", retryable=True, http_status=206)
                    continue
            else:
                # 200: server ignored Range or fresh request -> restart from zero.
                if existing_size > 0:
                    asset.download["rangeSupported"] = False
                existing_size = 0
                append = False
                try:
                    if part.exists():
                        part.unlink()
                except Exception:
                    pass
            meta = {"etag": resp_etag or etag, "lastModified": resp_lm or last_modified, "urlHost": host_of(url), "expectedSize": expected_size}
            self._write_meta(asset, meta)
            asset.download["httpStatus"] = status
            if resp_etag:
                asset.download["etag"] = resp_etag
            if resp_lm:
                asset.download["lastModified"] = resp_lm
            if resp.headers.get("Content-Type"):
                asset.download["contentTypeHeader"] = resp.headers.get("Content-Type", "").split(";")[0].strip()
            # Stream to disk
            mode = "ab" if append else "wb"
            bytes_written = existing_size
            sniff = b""
            resp_ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            last_emit = 0.0
            try:
                with open(part, mode) as fh:
                    for chunk in resp.iter_content(chunk_size=self.config.chunk_size):
                        self._wait_if_paused()
                        if self.cancel_event.is_set():
                            raise CancelledError()
                        if not chunk:
                            continue
                        if not sniff:
                            sniff = chunk[:1024]
                        fh.write(chunk)
                        bytes_written += len(chunk)
                        now = time.monotonic()
                        if now - last_emit >= 0.4:
                            last_emit = now
                            percent = (round(bytes_written * 100.0 / expected_size, 2) if expected_size else None)
                            self._emit("download_progress", assetId=asset.asset_id, name=asset.original_name, bytesDownloaded=bytes_written, totalBytes=expected_size, percent=percent)
                    fh.flush()
                    os.fsync(fh.fileno())
            except CancelledError:
                raise
            except Exception as exc:
                # Connection dropped mid-stream. Keep partial + meta for a Range resume next attempt.
                last_error = DownloadError(ERR_NETWORK, f"Connection interrupted during download: {type(exc).__name__}", status="partial", retryable=True)
                asset.status = STATUS_PARTIAL
                asset.download["bytesDownloaded"] = bytes_written
                asset.reason_code = ERR_NETWORK
                asset.reason = last_error.message
                if attempt >= attempts:
                    raise last_error
                self._sleep_backoff(attempt)
                continue
            finally:
                try:
                    resp.close()
                except Exception:
                    pass
            # Validate bytes against expected length
            asset.download["bytesDownloaded"] = bytes_written
            if expected_size is not None and bytes_written != expected_size:
                last_error = DownloadError(ERR_SIZE_MISMATCH, f"Size mismatch: expected {expected_size}, got {bytes_written}", status="failed", retryable=True)
                # A complete-but-wrong-length response cannot be resumed validly; discard it and retry fresh.
                try:
                    if part.exists():
                        part.unlink()
                    self._meta_path(asset).unlink()
                except Exception:
                    pass
                meta = {}
                if attempt >= attempts:
                    raise last_error
                self._sleep_backoff(attempt)
                continue
            # Sniff + content validation
            detected = detect_mime_from_bytes(sniff)
            if resp_ctype and detected in ("application/octet-stream", "text/plain") and resp_ctype not in ("application/octet-stream", "text/plain"):
                # Prefer explicit header when sniffer cannot decide.
                if detected == "application/octet-stream":
                    detected = resp_ctype
            # An HTML error page served with 200 for a binary asset is a classic failure.
            expected_kind = asset.kind
            if looks_like_html(sniff) and expected_kind in ("image", "video", "audio", "archive") and (asset.mime_declared or "").lower() not in ("text/html", "application/xhtml+xml"):
                raise DownloadError(ERR_HTML_INSTEAD_OF_FILE, "Server returned an HTML page instead of the requested file", status="failed", retryable=False)
            ok_kind, reason_code = kind_matches(expected_kind, detected, asset.mime_declared)
            if not ok_kind:
                raise DownloadError(ERR_CONTENT_TYPE_MISMATCH, f"Downloaded content type {detected} does not match expected kind {expected_kind}", status="failed", retryable=False)
            asset.mime_detected = detected
            self._complete_part(asset, part, source, started_iso, detected, meta)
            return
        # Loop exhausted (should usually raise above)
        if last_error:
            raise last_error
        raise DownloadError(ERR_NETWORK, "Download failed after all attempts", status="failed", retryable=True)

    def _finalize_existing_part(self, asset: Asset, part: Path, source: dict[str, Any], started_iso: str, meta: dict[str, Any]) -> None:
        data = part.read_bytes()[:1024]
        detected = detect_mime_from_bytes(data)
        asset.mime_detected = detected
        self._complete_part(asset, part, source, started_iso, detected, meta)

    def _complete_part(self, asset: Asset, part: Path, source: dict[str, Any], started_iso: str, detected_mime: str, meta: dict[str, Any]) -> None:
        size = part.stat().st_size
        # streaming sha256 over the completed part
        h = hashlib.sha256()
        with open(part, "rb") as fh:
            while True:
                b = fh.read(1024 * 1024)
                if not b:
                    break
                h.update(b)
        sha = h.hexdigest()
        if asset.expected_sha256 and sha != asset.expected_sha256:
            raise DownloadError(ERR_HASH_MISMATCH, "SHA-256 mismatch against source-provided hash", status="failed", retryable=False)
        rel = self._refresh_planned_path_after_detection(asset, asset.asset_id, detected_mime)
        dest = self.allocator.abs_path(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            # Should not happen due to allocator; never overwrite silently.
            rel = self.allocator.allocate(os.path.dirname(rel).replace("\\", "/"), os.path.basename(rel), fallback=asset.asset_id)
            asset.runtime["planned_path"] = rel
            dest = self.allocator.abs_path(rel)
        os.replace(part, dest)
        try:
            self._meta_path(asset).unlink()
        except Exception:
            pass
        asset.storage_path = rel
        asset.size_actual = size
        asset.sha256 = sha
        asset.mime_detected = detected_mime or asset.mime_detected
        asset.size_verified = (int(asset.size_declared) == size) if asset.size_declared is not None else None
        asset.hash_verified = bool(asset.expected_sha256 == sha) if asset.expected_sha256 else None
        asset.validation = {
            "size": asset.size_verified,
            "hash": asset.hash_verified,
            "contentType": True,
            "method": "streaming-sha256+magic-bytes",
        }
        asset.set_status(STATUS_VERIFIED, reason_code=None, reason=None, retryable=False)
        asset.download.update({
            "bytesDownloaded": size,
            "completedAt": utc_now_iso(),
            "httpStatus": asset.download.get("httpStatus"),
        })
        self._emit("asset_verified", assetId=asset.asset_id, name=asset.original_name, path=rel, bytes=size, sha256=sha)

    def _sleep_backoff(self, attempt: int, override_wait: Optional[float] = None) -> None:
        if override_wait and override_wait > 0:
            wait = override_wait
        else:
            base = min(self.config.max_retry_delay, 0.8 * (2 ** (attempt - 1)))
            wait = base + random.uniform(0.0, 0.25 * base)
        self.http._sleep(wait, self.cancel_event)

    # ---------------- per-asset entry ----------------
    def download_one(self, asset: Asset) -> None:
        asset.runtime.setdefault("planned_path", asset.storage_path)
        try:
            self._wait_if_paused()
            self._check_cancel()
            if asset.status in (STATUS_EXCLUDED, STATUS_REFERENCE_ONLY, STATUS_VERIFIED, STATUS_UNAVAILABLE):
                return
            asset.set_status(STATUS_DOWNLOADING, reason_code=None, reason=None, retryable=None)
            self._update(asset)
            if asset.category == "inline":
                self._download_inline(asset)
                self._update(asset)
                return
            if asset.category == "web_media" or asset.source_id:
                self._download_network(asset)
                self._update(asset)
                return
            # No identity: should have been reference_only at discovery.
            asset.set_status(STATUS_REFERENCE_ONLY, reason_code="no_file_identity", reason="No downloadable identity was discovered", retryable=False)
            self._update(asset)
        except CancelledError as exc:
            if asset.status in (STATUS_DOWNLOADING, STATUS_SELECTED):
                asset.set_status(STATUS_PARTIAL, reason_code="cancelled", reason="Download cancelled; partial state preserved", retryable=True)
            asset.download["cancelledAt"] = utc_now_iso()
            self._update(asset)
            raise
        except DownloadError as exc:
            http_status = exc.http_status
            asset.download["httpStatus"] = http_status if http_status is not None else asset.download.get("httpStatus")
            asset.download["completedAt"] = utc_now_iso()
            asset.download["errorCode"] = exc.code
            asset.download["error"] = redact_text(exc.message)[:300]
            if exc.status == "unavailable":
                asset.set_status(STATUS_UNAVAILABLE, reason_code=exc.code, reason=redact_text(exc.message)[:300], retryable=exc.retryable)
                self._emit("asset_unavailable", assetId=asset.asset_id, name=asset.original_name, reasonCode=exc.code, reason=asset.reason)
            elif exc.status == "partial":
                asset.set_status(STATUS_PARTIAL, reason_code=exc.code, reason=redact_text(exc.message)[:300], retryable=exc.retryable)
                self._emit("asset_failed", assetId=asset.asset_id, name=asset.original_name, reasonCode=exc.code, reason=asset.reason, partial=True)
            else:
                asset.set_status(STATUS_FAILED, reason_code=exc.code, reason=redact_text(exc.message)[:300], retryable=exc.retryable)
                self._emit("asset_failed", assetId=asset.asset_id, name=asset.original_name, reasonCode=exc.code, reason=asset.reason)
            self._update(asset)
        except ExporterError as exc:
            asset.set_status(STATUS_FAILED, reason_code=exc.code, reason=redact_text(exc.message)[:300], retryable=exc.retryable)
            asset.download["errorCode"] = exc.code
            asset.download["error"] = redact_text(exc.message)[:300]
            self._emit("asset_failed", assetId=asset.asset_id, name=asset.original_name, reasonCode=exc.code, reason=asset.reason)
            self._update(asset)
        except Exception as exc:
            detail = redact_text(f"{type(exc).__name__}: {exc}")[:240]
            asset.set_status(STATUS_FAILED, reason_code=ERR_NETWORK, reason=f"Unexpected download error: {detail}", retryable=True)
            asset.download["errorCode"] = ERR_NETWORK
            asset.download["error"] = detail
            self.log.exception("Unexpected download error for %s: %s", asset.asset_id, detail)
            self._emit("asset_failed", assetId=asset.asset_id, name=asset.original_name, reasonCode=ERR_NETWORK, reason=asset.reason)
            self._update(asset)

    def download_many(self, assets: list[Asset], selected_ids: set[str]) -> None:
        todo = [a for a in assets if a.asset_id in selected_ids and a.status not in (STATUS_EXCLUDED, STATUS_REFERENCE_ONLY, STATUS_VERIFIED, STATUS_UNAVAILABLE)]
        if not todo:
            return
        cancel_encountered = False
        with ThreadPoolExecutor(max_workers=max(1, self.config.concurrency), thread_name_prefix="gfe-dl") as pool:
            futures = {pool.submit(self.download_one, a): a for a in todo}
            for fut in as_completed(futures):
                a = futures[fut]
                try:
                    fut.result()
                except CancelledError:
                    cancel_encountered = True
                except Exception:
                    self.log.exception("Worker crashed for %s", a.asset_id)
                    a.set_status(STATUS_FAILED, reason_code=ERR_NETWORK, reason="Worker crashed", retryable=True)
                    self._update(a)
        if cancel_encountered:
            raise CancelledError("Download cancelled by user")
