"""HTTP transport with retries, safe redirects, proxy support and redacted logging."""
from __future__ import annotations

import logging
import random
import threading
import time
import uuid
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urljoin, urlsplit

import requests

from .config import ExportConfig
from .errors import (
    ERR_FILE_NOT_FOUND,
    ERR_FILE_SAFETY_BLOCKED,
    ERR_NETWORK,
    ERR_RATE_LIMITED,
    ERR_SHARE_AUTH_REQUIRED,
    ERR_SHARE_EXPIRED,
    ERR_SHARE_PARSE_MISMATCH,
    ERR_SHARE_UNAVAILABLE,
    ERR_SOURCE_INTERNAL_ERROR,
    ERR_TIMEOUT,
    CancelledError,
    DownloadError,
    ExporterError,
    SourceFormatError,
    SourceUnavailableError,
    http_error_code,
)
from .url_policy import redact_text, redact_url, validate_outbound_url

logger = logging.getLogger("gpt_full_exporter.http")


class HttpClient:
    """ChatGPT provider client + clean external media client.

    The chatgpt session carries a random anonymous device cookie (`oai-did`),
    the same kind of identifier a normal guest browser sends. No account
    cookies, credentials or Authorization headers are ever used or stored.
    The external session carries no ChatGPT cookies and is used for public /
    signed media URLs.
    """

    def __init__(self, config: ExportConfig) -> None:
        self.config = config
        self.api_base = config.api_base.rstrip("/")
        self._local = threading.local()
        self._lock = threading.Lock()
        self._sessions: list[requests.Session] = []
        self._did = str(uuid.uuid4())
        self._rate_lock = threading.Lock()
        self._last_request_at = 0.0

    # ---------------- session setup ----------------
    def _base_session(self, *, chatgpt: bool) -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": self.config.user_agent,
            "Accept-Language": "en-US,en;q=0.9",
        })
        if self.config.proxy:
            s.proxies = {"http": self.config.proxy, "https": self.config.proxy}
        s.verify = True
        if chatgpt:
            host = urlsplit(self.api_base).hostname or "chatgpt.com"
            # A normal browser stores oai-did as a domain cookie for .chatgpt.com. Using a
            # domain cookie matches that guest-browser shape. (The share endpoint's synthetic
            # placeholder node id is still non-deterministic between requests; raw bytes are
            # archived exactly as received, and the graph handles any placeholder id.)
            cookie_domain = ".chatgpt.com" if (host == "chatgpt.com" or host.endswith(".chatgpt.com")) else host
            s.cookies.set("oai-did", self._did, domain=cookie_domain, path="/")
        with self._lock:
            self._sessions.append(s)
        return s

    def _session(self, *, chatgpt: bool) -> requests.Session:
        key = "chatgpt_session" if chatgpt else "external_session"
        s = getattr(self._local, key, None)
        if s is None:
            s = self._base_session(chatgpt=chatgpt)
            setattr(self._local, key, s)
        return s

    def close(self) -> None:
        with self._lock:
            sessions = list(self._sessions)
            self._sessions.clear()
        for s in sessions:
            try:
                s.close()
            except Exception:
                pass

    # ---------------- generic helpers ----------------
    def _sleep(self, seconds: float, cancel_event: Optional[threading.Event]) -> None:
        end = time.monotonic() + max(0.0, seconds)
        while True:
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError("Operation cancelled during retry wait")
            remaining = end - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.25, remaining))

    def _throttle(self, cancel_event: Optional[threading.Event]) -> None:
        delay = self.config.request_delay
        if delay <= 0:
            return
        with self._rate_lock:
            now = time.monotonic()
            wait = self._last_request_at + delay - now
            if wait > 0:
                # Cannot call _sleep while holding the lock if cancellation only leaves; it's safe enough.
                self._sleep(wait, cancel_event)
            self._last_request_at = time.monotonic()

    @staticmethod
    def _retry_after_seconds(resp: requests.Response, default: Optional[float] = None) -> float:
        ra = resp.headers.get("Retry-After")
        if ra:
            ra = ra.strip()
            try:
                val = float(ra)
                if val >= 0:
                    return min(val, 300.0)
            except ValueError:
                try:
                    dt = parsedate_to_datetime(ra)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=timezone.utc)
                    val = (dt - datetime.now(timezone.utc)).total_seconds()
                    if val >= 0:
                        return min(val, 300.0)
                except Exception:
                    pass
        if default is not None:
            return default
        return 0.0

    def _backoff(self, attempt: int) -> float:
        base = min(self.config.max_retry_delay, 0.8 * (2 ** (attempt - 1)))
        return base + random.uniform(0.0, 0.25 * base)

    def _validate_url(self, url: str, allowed_host_suffixes: Optional[Iterable[str]]) -> str:
        return validate_outbound_url(
            url,
            allowed_host_suffixes=allowed_host_suffixes,
            allow_private=self.config.allow_private_network,
        )

    def _provider_url(self, path: str) -> str:
        if not path.startswith("/"):
            path = "/" + path
        return self.api_base + path

    # ---------------- JSON/bytes requests to provider ----------------
    def request_provider(
        self,
        method: str,
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        cancel_event: Optional[threading.Event] = None,
        stream: bool = False,
        timeout: Optional[float] = None,
        max_redirects: int = 3,
    ) -> requests.Response:
        """Perform a provider request with bounded redirects and retries.

        Returns an open Response (caller must read/close). Retries are only done
        for 429, 408, 5xx and transport errors; 4xx are returned to the caller.
        """
        allowed = (urlsplit(self.api_base).hostname or "chatgpt.com",)
        current = url
        attempts = self.config.retries + 1
        last_resp: Optional[requests.Response] = None
        last_exc: Optional[Exception] = None
        for attempt in range(1, attempts + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError()
            self._throttle(cancel_event)
            sess = self._session(chatgpt=True)
            try:
                self._validate_url(current, allowed)
                req_headers = {"Accept": "application/json"}
                if headers:
                    req_headers.update(headers)
                t = timeout or self.config.timeout
                resp = sess.request(method, current, headers=req_headers, allow_redirects=False, stream=stream, timeout=(self.config.connect_timeout, t))
            except ExporterError:
                raise
            except requests.Timeout as exc:
                last_exc = exc
                if attempt >= attempts:
                    raise DownloadError(ERR_TIMEOUT, f"Provider request timed out after {attempt} attempt(s)", status="failed", retryable=True) from exc
                self._sleep(self._backoff(attempt), cancel_event)
                continue
            except requests.RequestException as exc:
                last_exc = exc
                if attempt >= attempts:
                    raise DownloadError(ERR_NETWORK, f"Provider network error after {attempt} attempt(s): {type(exc).__name__}", status="failed", retryable=True) from exc
                self._sleep(self._backoff(attempt), cancel_event)
                continue
            # redirects: only same provider host allowed
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location")
                resp.close()
                if not loc or max_redirects <= 0:
                    raise SourceUnavailableError(ERR_SHARE_UNAVAILABLE, "Provider redirect without a valid target", retryable=False)
                nxt = urljoin(current, loc)
                try:
                    self._validate_url(nxt, allowed)
                except Exception as exc:
                    raise SourceUnavailableError(ERR_SHARE_UNAVAILABLE, "Provider redirect left the allowed host", retryable=False) from exc
                current = nxt
                max_redirects -= 1
                # redirect doesn't consume a retry attempt in a meaningful way; loop again
                # Avoid infinite loops by decrementing; attempts counter still bounds.
                continue
            if resp.status_code == 429 or resp.status_code >= 500 or resp.status_code == 408:
                if attempt >= attempts:
                    last_resp = resp
                    break
                wait = self._retry_after_seconds(resp)
                if wait <= 0:
                    wait = self._backoff(attempt)
                logger.warning("Provider HTTP %s; retrying in %.1fs (%s/%s)", resp.status_code, wait, attempt, attempts)
                resp.close()
                self._sleep(wait, cancel_event)
                continue
            return resp
        if last_resp is not None:
            return last_resp
        raise DownloadError(ERR_NETWORK, f"Provider request failed: {type(last_exc).__name__ if last_exc else 'unknown'}", status="failed", retryable=True)

    # ---------------- provider operations ----------------
    def fetch_share_raw(self, share_id: str, share_url: str, cancel_event: Optional[threading.Event] = None) -> tuple[bytes, dict[str, Any]]:
        url = self._provider_url(f"/backend-api/share/{share_id}")
        try:
            resp = self.request_provider("GET", url, headers={"Referer": share_url, "Accept": "application/json"}, cancel_event=cancel_event)
        except DownloadError as exc:
            raise SourceUnavailableError(exc.code, exc.message, retryable=exc.retryable) from exc
        try:
            status = resp.status_code
            ctype = resp.headers.get("content-type", "")
            body = resp.content
        finally:
            resp.close()
        if status in (404, 410):
            raise SourceUnavailableError(ERR_SHARE_EXPIRED, f"Share is unavailable or expired (HTTP {status})", retryable=False)
        if status in (401, 403):
            raise SourceUnavailableError(ERR_SHARE_AUTH_REQUIRED, f"Share requires authorization (HTTP {status})", retryable=False)
        if status == 429:
            raise SourceUnavailableError(ERR_RATE_LIMITED, "Share API is rate limited", retryable=True)
        if status >= 400:
            raise SourceUnavailableError(http_error_code(status), f"Share API returned HTTP {status}", retryable=status >= 500)
        if "json" not in ctype.lower() and not body.lstrip().startswith(b"{"):
            raise SourceFormatError(ERR_SHARE_PARSE_MISMATCH, "Share API did not return JSON (possible login/error page)", retryable=False)
        return body, {"httpStatus": status, "contentType": ctype, "url": redact_url(url)}

    def fetch_share_page(self, share_url: str, cancel_event: Optional[threading.Event] = None) -> tuple[bytes, dict[str, Any]]:
        allowed = (urlsplit(self.api_base).hostname or "chatgpt.com", "chatgpt.com", "www.chatgpt.com", "chat.openai.com")
        current = share_url
        # Local fixture servers: map the canonical share path onto the injected api_base.
        if self.config.allow_private_network:
            base_host = urlsplit(self.api_base).hostname or ""
            share_parts = urlsplit(share_url)
            if base_host not in ("chatgpt.com", "www.chatgpt.com", "chat.openai.com", ""):
                current = self.api_base.rstrip("/") + share_parts.path + (("?" + share_parts.query) if share_parts.query else "")
        sess = self._session(chatgpt=True)
        attempts = self.config.retries + 1
        last_exc: Optional[Exception] = None
        redirects_left = 5
        for attempt in range(1, attempts + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError()
            self._throttle(cancel_event)
            try:
                self._validate_url(current, allowed)
                resp = sess.get(
                    current,
                    headers={"Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"},
                    allow_redirects=False,
                    timeout=(self.config.connect_timeout, self.config.timeout),
                )
            except ExporterError:
                raise
            except requests.Timeout as exc:
                last_exc = exc
                if attempt >= attempts:
                    raise DownloadError(ERR_TIMEOUT, "Share page request timed out", status="failed", retryable=True) from exc
                self._sleep(self._backoff(attempt), cancel_event)
                continue
            except requests.RequestException as exc:
                last_exc = exc
                if attempt >= attempts:
                    raise DownloadError(ERR_NETWORK, f"Share page network error: {type(exc).__name__}", status="failed", retryable=True) from exc
                self._sleep(self._backoff(attempt), cancel_event)
                continue
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location")
                resp.close()
                if not loc:
                    break
                nxt = urljoin(current, loc)
                try:
                    self._validate_url(nxt, allowed)
                except Exception as exc:
                    raise SourceUnavailableError(ERR_SHARE_UNAVAILABLE, "Share page redirect left the allowed host", retryable=False) from exc
                if nxt == current or redirects_left <= 0:
                    raise SourceUnavailableError(ERR_SHARE_UNAVAILABLE, "Share page redirect loop or too many redirects", retryable=False)
                redirects_left -= 1
                current = nxt
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt >= attempts:
                    status = resp.status_code
                    resp.close()
                    raise DownloadError(ERR_RATE_LIMITED if status == 429 else ERR_NETWORK, f"Share page returned HTTP {status}", status="failed", retryable=True)
                wait = self._retry_after_seconds(resp) or self._backoff(attempt)
                resp.close()
                self._sleep(wait, cancel_event)
                continue
            try:
                body = resp.content
                meta = {"httpStatus": resp.status_code, "contentType": resp.headers.get("content-type", ""), "url": redact_url(current)}
            finally:
                resp.close()
            return body, meta
        raise DownloadError(ERR_NETWORK, f"Share page request failed: {type(last_exc).__name__ if last_exc else 'unknown'}", status="failed", retryable=True)

    def resolve_share_file(self, share_id: str, file_id: str, share_url: str, cancel_event: Optional[threading.Event] = None) -> dict[str, Any]:
        """Resolve a public share file id to a short-lived download URL.

        Returns on success:
          {"ok": True, "download_url": ..., "file_name": ..., "mime_type": ..., "size": ..., "http_status": 200}
        Raises DownloadError with stable status/reason on failure:
          - unavailable / source_safety_check_failed (not retryable)
          - unavailable / file_not_found (not retryable)
          - failed / rate_limited or network_error (retryable)
        """
        url = self._provider_url(f"/backend-anon/share/{share_id}/file/{file_id}")
        try:
            resp = self.request_provider("GET", url, headers={"Referer": share_url, "Accept": "application/json"}, cancel_event=cancel_event)
        except DownloadError as exc:
            raise DownloadError(exc.code, exc.message, status="failed", retryable=exc.retryable) from exc
        try:
            status = resp.status_code
            text = resp.text
        finally:
            resp.close()
        if status in (404, 410):
            raise DownloadError(ERR_FILE_NOT_FOUND, f"File resource not found in this share (HTTP {status})", status="unavailable", retryable=False, http_status=status)
        if status in (401, 403):
            raise DownloadError(ERR_SHARE_AUTH_REQUIRED, f"File resource requires authorization (HTTP {status})", status="unavailable", retryable=False, http_status=status)
        if status == 429:
            raise DownloadError(ERR_RATE_LIMITED, "File resolver is rate limited", status="failed", retryable=True, http_status=status)
        if status >= 400:
            raise DownloadError(http_error_code(status), f"File resolver returned HTTP {status}", status="failed", retryable=status >= 500, http_status=status)
        try:
            import json as _json
            payload = _json.loads(text)
        except Exception:
            payload = None
        if not isinstance(payload, dict):
            raise DownloadError(ERR_SHARE_PARSE_MISMATCH, "File resolver returned malformed JSON", status="failed", retryable=True, http_status=status)
        if payload.get("status") == "success" and payload.get("download_url"):
            dl = payload["download_url"]
            host = urlsplit(self.api_base).hostname or "chatgpt.com"
            allowed = ("oaiusercontent.com", "openai.com", host, "chatgpt.com")
            validate_outbound_url(dl, allowed_host_suffixes=allowed, allow_private=self.config.allow_private_network)
            raw_size = payload.get("file_size_bytes")
            try:
                size = int(raw_size) if raw_size is not None else None
            except Exception:
                size = None
            return {
                "ok": True,
                "download_url": dl,
                "file_name": payload.get("file_name"),
                "mime_type": payload.get("mime_type"),
                "size": size,
                "http_status": status,
            }
        err_code = str(payload.get("error_code") or payload.get("code") or "file_unavailable")
        if err_code == "safety_check_failed":
            raise DownloadError(ERR_FILE_SAFETY_BLOCKED, "Source refused to provide a download URL (safety_check_failed)", status="unavailable", retryable=False, http_status=status)
        if err_code in ("not_found", "shared_conversation_inaccessible"):
            raise DownloadError(ERR_FILE_NOT_FOUND, f"Source reports file unavailable ({err_code})", status="unavailable", retryable=False, http_status=status)
        if err_code == "internal_error":
            raise DownloadError(ERR_SOURCE_INTERNAL_ERROR, "Source reported an internal error while resolving this file", status="unavailable", retryable=True, http_status=status)
        raise DownloadError(ERR_SHARE_UNAVAILABLE, f"Source refused file download ({err_code})", status="unavailable", retryable=False, http_status=status)

    # ---------------- external media / signed URL streaming ----------------
    def open_external_stream(
        self,
        url: str,
        *,
        headers: Optional[dict[str, str]] = None,
        cancel_event: Optional[threading.Event] = None,
        timeout: Optional[float] = None,
        allowed_host_suffixes: Optional[Iterable[str]] = None,
        max_redirects: int = 5,
    ) -> tuple[requests.Response, str]:
        """Open a streaming GET for external/signed media with validated redirects.

        No ChatGPT cookies are attached (separate external session). Caller must close.
        """
        current = url
        sess = self._session(chatgpt=False)
        for _ in range(max_redirects + 1):
            if cancel_event is not None and cancel_event.is_set():
                raise CancelledError()
            self._validate_url(current, allowed_host_suffixes)
            try:
                resp = sess.get(
                    current,
                    headers={"Accept": "*/*", **(headers or {})},
                    stream=True,
                    allow_redirects=False,
                    timeout=(self.config.connect_timeout, timeout or self.config.timeout),
                )
            except requests.Timeout as exc:
                raise DownloadError(ERR_TIMEOUT, "Media request timed out", status="failed", retryable=True) from exc
            except requests.RequestException as exc:
                raise DownloadError(ERR_NETWORK, f"Media network error: {type(exc).__name__}", status="failed", retryable=True) from exc
            if resp.status_code in (301, 302, 303, 307, 308):
                loc = resp.headers.get("Location")
                resp.close()
                if not loc:
                    raise DownloadError(ERR_NETWORK, "Redirect without Location", status="failed", retryable=True)
                nxt = urljoin(current, loc)
                try:
                    self._validate_url(nxt, allowed_host_suffixes)
                except ExporterError as exc:
                    raise DownloadError(ERR_NETWORK, "Media redirect to a blocked destination", status="failed", retryable=False) from exc
                current = nxt
                continue
            try:
                resp._gfe_final_url = current  # type: ignore[attr-defined]
            except Exception:
                pass
            return resp, current
        raise DownloadError(ERR_NETWORK, "Too many redirects for media URL", status="failed", retryable=False)

    def get_json(self, url: str, *, headers: Optional[dict[str, str]] = None, cancel_event: Optional[threading.Event] = None, allowed_host_suffixes: Optional[Iterable[str]] = None, timeout: Optional[float] = None) -> Any:
        """Small JSON GET helper for web media JSON endpoints (unused for provider)."""
        resp, _ = self.open_external_stream(url, headers={"Accept": "application/json", **(headers or {})}, cancel_event=cancel_event, timeout=timeout, allowed_host_suffixes=allowed_host_suffixes)
        try:
            return resp.json()
        finally:
            resp.close()


def resp_text_full(status: int, preview: str) -> str:  # pragma: no cover - helper kept for unusual large errors
    return preview
