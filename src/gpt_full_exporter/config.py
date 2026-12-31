"""Runtime configuration and validation."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit

from .errors import ConfigError, ERR_PROXY_UNAVAILABLE

DEFAULT_FORMATS: tuple[str, ...] = ("json", "md", "html", "txt", "zip")
SUPPORTED_FORMATS: tuple[str, ...] = ("json", "md", "html", "txt", "zip", "pdf")
PROXY_SCHEMES = ("socks5", "socks5h")  # Only SOCKS5 is supported in this phase; HTTP/HTTPS proxies are deferred.
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)


@dataclass(frozen=True)
class ExportConfig:
    output_root: Path = Path("exports")
    archive_name: Optional[str] = None
    formats: tuple[str, ...] = DEFAULT_FORMATS
    proxy: Optional[str] = None
    timeout: float = 30.0
    connect_timeout: float = 15.0
    concurrency: int = 4
    retries: int = 3
    request_delay: float = 0.0
    locale: str = "en"
    json_output: bool = False
    non_interactive: bool = True
    log_level: str = "INFO"
    extract_contents: bool = False
    ocr_enabled: bool = False
    transcribe_media: bool = False
    whisper_model: str = "small"
    tesseract_cmd: Optional[str] = None
    unrar_cmd: Optional[str] = None
    strict_verify: bool = True
    retry_failed_on_resume: bool = False
    # Provider/network settings. api_base is injectable for local fixture tests;
    # CLI never changes it.
    api_base: str = "https://chatgpt.com"
    allow_private_network: bool = False  # tests only
    user_agent: str = DEFAULT_USER_AGENT
    keep_page_snapshot: bool = True
    browser_fallback: bool = True
    force_browser_fallback: bool = False  # advanced/diagnostic: skip API+HTML and exercise browser fallback
    force_dom_fallback: bool = False      # advanced/diagnostic: browser fallback + skip JSON fetch, use DOM text only
    pdf_engine: Optional[str] = None
    # Safe, configurable limits for optional archive extraction.
    max_extract_bytes: int = 200 * 1024 * 1024
    max_extract_files: int = 5000
    max_extract_depth: int = 3
    max_compression_ratio: int = 100
    # Internal/test hooks
    chunk_size: int = 64 * 1024
    max_retry_delay: float = 30.0
    interactive_io: Any = field(default=None, compare=False, repr=False)

    def validated(self) -> "ExportConfig":
        formats = tuple(f.strip().lower() for f in self.formats if f and f.strip())
        if not formats:
            raise ConfigError("invalid_argument", "At least one output format is required")
        unknown = [f for f in formats if f not in SUPPORTED_FORMATS]
        if unknown:
            raise ConfigError("invalid_argument", f"Unsupported format(s): {', '.join(unknown)}")
        if "zip" not in formats and "zip" in DEFAULT_FORMATS:
            # zip is optional; only requested formats are produced.
            pass
        # de-duplicate while preserving order
        formats = tuple(dict.fromkeys(formats))
        if not (1 <= int(self.concurrency) <= 16):
            raise ConfigError("invalid_argument", "concurrency must be between 1 and 16")
        if self.timeout <= 0 or self.connect_timeout <= 0:
            raise ConfigError("invalid_argument", "timeout must be positive")
        if not (0 <= int(self.retries) <= 10):
            raise ConfigError("invalid_argument", "retries must be between 0 and 10")
        if self.locale not in ("en",):
            raise ConfigError("invalid_argument", "This release is English-only; locale must be 'en'")
        proxy = normalize_proxy(self.proxy)
        if proxy:
            scheme = urlsplit(proxy).scheme.lower()
            if scheme.startswith("socks"):
                try:
                    import socks  # noqa: F401
                except Exception as exc:  # pragma: no cover - depends on environment
                    raise ConfigError(
                        ERR_PROXY_UNAVAILABLE,
                        "SOCKS proxy requested but PySocks is not installed. Install gpt-full-exporter[socks].",
                    ) from exc
        return replace(
            self,
            output_root=Path(self.output_root),
            formats=formats,
            proxy=proxy,
            timeout=float(self.timeout),
            connect_timeout=float(self.connect_timeout),
            concurrency=int(self.concurrency),
            retries=int(self.retries),
            request_delay=max(0.0, float(self.request_delay)),
        )

    def with_updates(self, **kwargs: Any) -> "ExportConfig":
        return replace(self, **kwargs)

    def public_dict(self) -> dict[str, Any]:
        """State-safe dictionary: proxy credentials are redacted."""
        return {
            "output_root": str(self.output_root),
            "archive_name": self.archive_name,
            "formats": list(self.formats),
            "proxy": redact_proxy(self.proxy),
            "timeout": self.timeout,
            "connect_timeout": self.connect_timeout,
            "concurrency": self.concurrency,
            "retries": self.retries,
            "request_delay": self.request_delay,
            "locale": self.locale,
            "extract_contents": self.extract_contents,
            "ocr_enabled": self.ocr_enabled,
            "transcribe_media": self.transcribe_media,
            "whisper_model": self.whisper_model,
            "strict_verify": self.strict_verify,
            "keep_page_snapshot": self.keep_page_snapshot,
            "browser_fallback": self.browser_fallback,
            "force_browser_fallback": self.force_browser_fallback,
            "force_dom_fallback": self.force_dom_fallback,
            "max_extract_bytes": self.max_extract_bytes,
            "max_extract_files": self.max_extract_files,
            "max_extract_depth": self.max_extract_depth,
            "max_compression_ratio": self.max_compression_ratio,
            "extract_limits_note": "credentials are never persisted; pass --proxy again on resume if needed",
        }


def normalize_proxy(proxy: Optional[str]) -> Optional[str]:
    """Normalize a SOCKS5 proxy given as socks5://host:port, socks5h://host:port or host:port.

    HTTP/HTTPS proxy support is intentionally deferred; only SOCKS5 is accepted.
    """
    if proxy is None:
        return None
    proxy = proxy.strip()
    if not proxy:
        return None
    raw = proxy
    if "://" not in raw:
        # Friendly shorthand for GUI/CLI: user supplies IP/host and port.
        raw = "socks5h://" + raw
    try:
        parts = urlsplit(raw)
        port = parts.port
    except ValueError as exc:
        raise ConfigError("invalid_argument", "SOCKS5 proxy must be socks5://IP:PORT, socks5h://IP:PORT or IP:PORT (port 1-65535)") from exc
    scheme = parts.scheme.lower()
    if scheme not in PROXY_SCHEMES:
        raise ConfigError("invalid_argument", "Only SOCKS5 proxy is supported in this phase. Use --proxy socks5://IP:PORT or IP:PORT; HTTP/HTTPS proxies are planned for later.")
    if not parts.hostname:
        raise ConfigError("invalid_argument", "SOCKS5 proxy must include a host/IP, for example 127.0.0.1:10808")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ConfigError("invalid_argument", "SOCKS5 proxy must be only host:port (no path/query)")
    if port is None:
        port = 1080
    if not (1 <= int(port) <= 65535):
        raise ConfigError("invalid_argument", "SOCKS5 proxy port must be between 1 and 65535")
    netloc = f"{parts.hostname}:{port}"
    if parts.username:
        # keep credentials in memory only
        netloc = f"{parts.username}:{parts.password or ''}@{netloc}"
    return urlunsplit((scheme, netloc, "", "", ""))


def redact_proxy(proxy: Optional[str]) -> Optional[str]:
    if not proxy:
        return None
    parts = urlsplit(proxy)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    auth = "***:***@" if parts.username or parts.password else ""
    return f"{parts.scheme}://{auth}{host}{port}"


def parse_formats(value: Optional[str]) -> tuple[str, ...]:
    if not value:
        return DEFAULT_FORMATS
    items = tuple(x.strip().lower() for x in value.split(",") if x.strip())
    if not items:
        raise ConfigError("invalid_argument", "formats list is empty")
    bad = [x for x in items if x not in SUPPORTED_FORMATS]
    if bad:
        raise ConfigError("invalid_argument", f"Unsupported format(s): {', '.join(bad)}")
    return tuple(dict.fromkeys(items))


def parse_csv(value: Optional[str]) -> tuple[str, ...]:
    if not value:
        return ()
    return tuple(x.strip() for x in value.split(",") if x.strip())


def default_config(**overrides: Any) -> ExportConfig:
    env_proxy = os.environ.get("GFE_PROXY") or None
    base = ExportConfig(proxy=env_proxy)
    if overrides:
        base = replace(base, **overrides)
    return base.validated()
