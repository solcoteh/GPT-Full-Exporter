"""Share URL parsing/validation and safe external URL policy."""
from __future__ import annotations

import hashlib
import ipaddress
import re
import socket
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .errors import ERR_INVALID_URL, ERR_UNSUPPORTED_URL, InvalidInputError

SHARE_HOSTS = {"chatgpt.com", "www.chatgpt.com", "chat.openai.com"}
SHARE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{7,127}$")
SENSITIVE_QUERY_KEYS = {
    "sig", "signature", "token", "key", "apikey", "api_key", "se", "sp", "sv", "sr",
    "skoid", "sktid", "skt", "ske", "sks", "skv", "scid", "st", "spr", "sv", "sig",
    "x-amz-signature", "x-amz-credential", "x-amz-security-token", "x-goog-signature",
    "x-goog-credential", "expires", "expire", "auth", "authorization", "session", "s",
}
MEDIA_HOST_SUFFIXES = ("oaiusercontent.com", "openai.com", "images.openai.com")


@dataclass(frozen=True)
class ShareRef:
    provider: str
    share_id: str
    canonical_url: str
    original_url: str


def parse_share_url(value: str) -> ShareRef:
    """Validate a public ChatGPT Share URL and return canonical form.

    Accepted forms:
      https://chatgpt.com/share/<id>[/]
      https://chatgpt.com/share/e/<id>[/]      (enterprise nested share)
      https://chat.openai.com/share/<id>
      https://www.chatgpt.com/share/<id>
    Query strings and fragments are ignored. Credentials, non-default ports,
    http, other hosts and private chat URLs (/c/...) are rejected.
    """
    if not isinstance(value, str) or not value.strip():
        raise InvalidInputError(ERR_INVALID_URL, "Share URL is empty", details={"value": value})
    raw = value.strip()
    try:
        parts = urlsplit(raw)
    except Exception as exc:
        raise InvalidInputError(ERR_INVALID_URL, f"Malformed URL: {raw}", details={"value": raw}) from exc
    if parts.scheme.lower() != "https":
        raise InvalidInputError(ERR_INVALID_URL, f"Only https Share URLs are accepted: {raw}", details={"value": raw})
    host = (parts.hostname or "").lower()
    if host not in SHARE_HOSTS:
        raise InvalidInputError(ERR_UNSUPPORTED_URL, f"Unsupported Share host: {host or '(none)'}", details={"value": raw})
    if parts.username or parts.password:
        raise InvalidInputError(ERR_INVALID_URL, "Credentials are not allowed in a Share URL", details={"value": redact_url(raw)})
    if parts.port not in (None, 443):
        raise InvalidInputError(ERR_INVALID_URL, "Non-default ports are not allowed in a Share URL", details={"value": redact_url(raw)})
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) == 2 and segments[0] == "share":
        share_id = segments[1]
    elif len(segments) == 3 and segments[0] == "share" and segments[1] == "e":
        share_id = segments[2]
    else:
        raise InvalidInputError(
            ERR_UNSUPPORTED_URL,
            "URL is not a public Share link (expected /share/<id>). Private /c/ links require login and are out of scope.",
            details={"value": redact_url(raw)},
        )
    if not SHARE_ID_RE.match(share_id):
        raise InvalidInputError(ERR_INVALID_URL, "Share id is malformed", details={"value": redact_url(raw)})
    canonical = f"https://chatgpt.com/share/{share_id}"
    return ShareRef(provider="chatgpt_share", share_id=share_id, canonical_url=canonical, original_url=raw)


def canonicalize_http_url(url: str) -> str:
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    port = parts.port
    netloc = host
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        netloc = f"{host}:{port}"
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def url_identity(url: str) -> str:
    """Stable identity for a media URL (scheme/host lowercase, no fragment)."""
    canonical = canonicalize_http_url(url)
    return "url:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]


def is_sensitive_url(url: str) -> bool:
    try:
        q = parse_qsl(urlsplit(url).query, keep_blank_values=True)
    except Exception:
        return True
    keys = {k.lower() for k, _ in q}
    return bool(keys & SENSITIVE_QUERY_KEYS) or "oaiusercontent.com" in (urlsplit(url).hostname or "")


def redact_url(url: str) -> str:
    """Redact credentials and query strings that commonly carry signatures/tokens."""
    if not url:
        return url
    try:
        parts = urlsplit(url)
    except Exception:
        return "<invalid-url>"
    host = parts.hostname or ""
    netloc = host
    if parts.port:
        netloc = f"{host}:{parts.port}"
    if parts.username or parts.password:
        netloc = f"***@{netloc}"
    query = parts.query
    if query:
        q = []
        for k, v in parse_qsl(query, keep_blank_values=True):
            if k.lower() in SENSITIVE_QUERY_KEYS:
                q.append((k, "REDACTED"))
            else:
                q.append((k, v))
        query = urlencode(q, doseq=True)
        # Be conservative: any long opaque query value on a file host is redacted.
        if is_sensitive_url(url):
            query = "REDACTED"
    return urlunsplit((parts.scheme, netloc, parts.path, query, ""))


def redact_text(text: str) -> str:
    """Best-effort log sanitizer for URLs, bearer tokens and cookies."""
    if not text:
        return text
    text = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)[A-Za-z0-9._~+/=-]+", r"\1REDACTED", text)
    text = re.sub(r"(?i)(cookie\s*[:=]\s*)[^\r\n]+", r"\1REDACTED", text)
    text = re.sub(r"(?i)(set-cookie\s*[:=]\s*)[^\r\n]+", r"\1REDACTED", text)

    def _url_repl(match: re.Match[str]) -> str:
        try:
            return redact_url(match.group(0))
        except Exception:
            return "REDACTED_URL"

    text = re.sub(r"https?://[^\s'\"<>]+", _url_repl, text)
    return text


def _is_global_ip(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return ip.is_global


def validate_outbound_url(
    url: str,
    *,
    allowed_host_suffixes: Optional[Iterable[str]] = None,
    allow_private: bool = False,
) -> str:
    """Validate an outbound HTTP(S) URL against SSRF and scheme policy.

    Returns the canonical URL. Raises InvalidInputError on policy violation.
    DNS resolution is used to reject private, loopback, link-local and reserved
    addresses. This is a best-effort pre-connect check; redirects are validated
    again by the HTTP layer.
    """
    if not isinstance(url, str) or not url.strip():
        raise InvalidInputError(ERR_INVALID_URL, "Empty outbound URL")
    try:
        parts = urlsplit(url.strip())
    except Exception as exc:
        raise InvalidInputError(ERR_INVALID_URL, f"Malformed outbound URL: {redact_url(url)}") from exc
    if parts.scheme.lower() not in ("http", "https"):
        raise InvalidInputError(ERR_UNSUPPORTED_URL, f"Unsupported URL scheme: {parts.scheme}")
    if parts.scheme.lower() != "https" and not allow_private:
        raise InvalidInputError(ERR_UNSUPPORTED_URL, "Only https outbound URLs are allowed")
    if not parts.hostname:
        raise InvalidInputError(ERR_INVALID_URL, "Outbound URL has no host")
    if parts.username or parts.password:
        raise InvalidInputError(ERR_INVALID_URL, "Credentials in outbound URL are not allowed")
    host = parts.hostname.lower()
    if allowed_host_suffixes is not None:
        allowed = tuple(h.lower().lstrip(".") for h in allowed_host_suffixes)
        if not any(host == a or host.endswith("." + a) for a in allowed):
            raise InvalidInputError(ERR_UNSUPPORTED_URL, f"Host not allowed: {host}")
    if host in ("localhost", "localhost.localdomain") or host.endswith(".localhost"):
        if not allow_private:
            raise InvalidInputError(ERR_UNSUPPORTED_URL, "Localhost destinations are blocked")
    if parts.scheme.lower() == "https" or allow_private:
        pass
    # IP literal check first
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
        if not allow_private and not ip.is_global:
            raise InvalidInputError(ERR_UNSUPPORTED_URL, f"Non-public IP address is blocked: {host}")
    except ValueError:
        pass
    # DNS resolution check (skip for test/localhost when allow_private=True)
    if not allow_private:
        try:
            infos = socket.getaddrinfo(host, parts.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise InvalidInputError(ERR_UNSUPPORTED_URL, f"Host cannot be resolved: {host}") from exc
        for info in infos:
            addr = info[4][0]
            if not _is_global_ip(addr):
                raise InvalidInputError(ERR_UNSUPPORTED_URL, f"Host resolves to a non-public address: {host}")
    return canonicalize_http_url(url)


def is_media_host(host: str) -> bool:
    h = (host or "").lower()
    return any(h == s or h.endswith("." + s) for s in MEDIA_HOST_SUFFIXES)


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()
