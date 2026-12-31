"""Machine-readable error codes and exception hierarchy.

Exit-code contract (documented in README):
  0  selected scope complete / verified
  2  partial, unavailable source, or coverage limitation requiring attention
  1  fatal operational error (unexpected I/O, internal error, all batch items failed)
  3  invalid command-line arguments / invalid input link
  130 interrupted by user (Ctrl+C); state is preserved for resume where possible
"""
from __future__ import annotations

from typing import Any, Optional

EXIT_OK = 0
EXIT_FATAL = 1
EXIT_PARTIAL = 2
EXIT_INVALID = 3
EXIT_CANCELLED = 130

# Error categories (machine-readable)
ERR_INVALID_URL = "invalid_share_url"
ERR_UNSUPPORTED_URL = "unsupported_url"
ERR_INVALID_ARGUMENT = "invalid_argument"
ERR_SHARE_UNAVAILABLE = "share_unavailable"
ERR_SHARE_EXPIRED = "share_expired_or_deleted"
ERR_SHARE_AUTH_REQUIRED = "auth_required"
ERR_SHARE_PARSE_MISMATCH = "parse_mismatch"
ERR_SOURCE_INTERNAL_ERROR = "source_internal_error"
ERR_SCHEMA_UNKNOWN = "schema_unknown"
ERR_NETWORK = "network_error"
ERR_TIMEOUT = "network_timeout"
ERR_RATE_LIMITED = "rate_limited"
ERR_FILE_NOT_FOUND = "file_not_found"
ERR_FILE_SAFETY_BLOCKED = "source_safety_check_failed"
ERR_URL_EXPIRED = "url_expired"
ERR_CONTENT_TYPE_MISMATCH = "content_type_mismatch"
ERR_HTML_INSTEAD_OF_FILE = "html_page_instead_of_file"
ERR_SIZE_MISMATCH = "size_mismatch"
ERR_HASH_MISMATCH = "hash_mismatch"
ERR_DISK_SPACE = "insufficient_disk_space"
ERR_PATH_UNSAFE = "unsafe_path"
ERR_PROXY_UNAVAILABLE = "proxy_unavailable"
ERR_BROWSER_UNAVAILABLE = "browser_unavailable"
ERR_PDF_ENGINE_UNAVAILABLE = "pdf_engine_unavailable"
ERR_EXTRACTION_BLOCKED = "extraction_blocked"
ERR_CANCELLED = "cancelled"
ERR_VERIFY_FAILED = "verification_failed"
ERR_INTERNAL = "internal_error"


class ExporterError(Exception):
    """Base error with a stable code, optional translation key and exit code."""

    exit_code: int = EXIT_FATAL

    def __init__(
        self,
        code: str,
        message: str,
        *,
        message_key: Optional[str] = None,
        details: Optional[dict[str, Any]] = None,
        retryable: bool = False,
        exit_code: Optional[int] = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.message_key = message_key or code
        self.details = details or {}
        self.retryable = retryable
        if exit_code is not None:
            self.exit_code = exit_code

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "messageKey": self.message_key,
            "message": self.message,
            "retryable": self.retryable,
            "details": self.details,
        }


class InvalidInputError(ExporterError):
    exit_code = EXIT_INVALID


class ConfigError(InvalidInputError):
    pass


class SourceUnavailableError(ExporterError):
    exit_code = EXIT_PARTIAL


class SourceFormatError(ExporterError):
    exit_code = EXIT_PARTIAL


class DownloadError(ExporterError):
    """A per-asset download failure. Does not abort the whole export by itself."""

    exit_code = EXIT_PARTIAL

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status: str = "failed",
        retryable: bool = False,
        http_status: Optional[int] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(code, message, retryable=retryable, **kwargs)
        self.status = status
        self.http_status = http_status


class CancelledError(ExporterError):
    exit_code = EXIT_CANCELLED

    def __init__(self, message: str = "Operation cancelled") -> None:
        super().__init__(ERR_CANCELLED, message, message_key="cancelled", retryable=True)


class VerificationError(ExporterError):
    exit_code = EXIT_PARTIAL


def http_error_code(status: int) -> str:
    if status in (401, 403):
        return ERR_SHARE_AUTH_REQUIRED
    if status in (404, 410):
        return ERR_FILE_NOT_FOUND
    if status == 429:
        return ERR_RATE_LIMITED
    if status in (408, 504):
        return ERR_TIMEOUT
    if status >= 500:
        return ERR_NETWORK
    return ERR_NETWORK
