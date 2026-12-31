"""Filename, MIME and kind helpers shared by discovery and download verification."""
from __future__ import annotations

import os
import re
import unicodedata
from typing import Optional

MIME_BY_EXT = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".markdown": "text/markdown",
    ".html": "text/html",
    ".htm": "text/html",
    ".css": "text/css",
    ".js": "text/javascript",
    ".ts": "text/typescript",
    ".py": "text/x-python",
    ".json": "application/json",
    ".xml": "application/xml",
    ".yaml": "application/yaml",
    ".yml": "application/yaml",
    ".csv": "text/csv",
    ".tsv": "text/tab-separated-values",
    ".zip": "application/zip",
    ".rar": "application/vnd.rar",
    ".7z": "application/x-7z-compressed",
    ".tar": "application/x-tar",
    ".gz": "application/gzip",
    ".tgz": "application/gzip",
    ".bz2": "application/x-bzip2",
    ".xz": "application/x-xz",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
    ".avif": "image/avif",
    ".ico": "image/x-icon",
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
    ".mkv": "video/x-matroska",
    ".avi": "video/x-msvideo",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
    ".flac": "audio/flac",
    ".aac": "audio/aac",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
}
EXT_BY_MIME = {v: k for k, v in MIME_BY_EXT.items()}
EXT_BY_MIME.update({
    "application/x-zip-compressed": ".zip",
    "application/x-zip": ".zip",
    "image/jpg": ".jpg",
    "text/x-markdown": ".md",
    "application/x-yaml": ".yaml",
    "audio/mp4": ".m4a",
    "audio/x-wav": ".wav",
    "video/x-matroska": ".mkv",
})

KIND_BY_MIME_PREFIX = [
    ("image/", "image"),
    ("video/", "video"),
    ("audio/", "audio"),
    ("font/", "other"),
    ("text/", "text"),
]
ARCHIVE_MIMES = {
    "application/zip", "application/x-zip-compressed", "application/x-zip", "application/x-tar",
    "application/gzip", "application/x-gzip", "application/x-bzip2", "application/x-xz",
    "application/x-7z-compressed", "application/vnd.rar", "application/x-rar-compressed",
}
DOCUMENT_MIMES = {
    "application/pdf", "application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/rtf", "application/vnd.oasis.opendocument.text",
    "application/vnd.oasis.opendocument.spreadsheet", "application/vnd.oasis.opendocument.presentation",
}
CODE_EXTS = {
    ".py", ".js", ".ts", ".tsx", ".jsx", ".c", ".h", ".cpp", ".hpp", ".cs", ".java", ".go", ".rs",
    ".rb", ".php", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".sql", ".html", ".htm", ".css",
    ".scss", ".sass", ".less", ".vue", ".svelte", ".swift", ".kt", ".kts", ".lua", ".r", ".pl",
    ".yaml", ".yml", ".json", ".xml", ".toml", ".ini", ".cfg", ".conf", ".env", ".dockerfile",
}
WINDOWS_RESERVED = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')


def normalize_name(name: str) -> str:
    return unicodedata.normalize("NFC", str(name))


def sanitize_filename(name: Optional[str], fallback: str = "file", max_length: int = 150) -> str:
    """Return a conservative cross-platform filename (not a path)."""
    if not name:
        return fallback
    name = normalize_name(name).replace("\u200f", "").replace("\u200e", "")
    name = INVALID_FILENAME_RE.sub("_", name)
    name = name.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    name = re.sub(r"\s+", " ", name).strip()
    name = name.strip(". ")
    if not name or name in (".", ".."):
        return fallback
    # Reserved Windows device names apply to the stem, with or without extension.
    stem = name.split(".", 1)[0].upper().strip()
    if stem in WINDOWS_RESERVED:
        name = "_" + name
    if len(name) > max_length:
        root, ext = os.path.splitext(name)
        ext = ext[:20]
        keep = max(1, max_length - len(ext))
        name = root[:keep].rstrip(". ") + ext
    return name or fallback


def extension_from_name(name: Optional[str]) -> str:
    if not name:
        return ""
    ext = os.path.splitext(str(name))[1].lower()
    if len(ext) > 16 or any(c in ext for c in ' /\\:*?"<>|'):
        return ""
    return ext


def extension_from_mime(mime: Optional[str]) -> str:
    if not mime:
        return ""
    return EXT_BY_MIME.get(str(mime).split(";")[0].strip().lower(), "")


def kind_from(mime: Optional[str], name: Optional[str] = None, hint: Optional[str] = None) -> str:
    """Map mime/name/hint to one of the documented asset kinds."""
    hint_l = (hint or "").lower()
    for h in ("image", "video", "audio"):
        if h in hint_l:
            return h
    if "archive" in hint_l or "zip" in hint_l:
        return "archive"
    m = (mime or "").split(";")[0].strip().lower()
    ext = extension_from_name(name)
    if m:
        if m in ARCHIVE_MIMES:
            return "archive"
        if m in DOCUMENT_MIMES:
            return "document"
        if m in ("application/json", "application/xml", "application/javascript", "application/x-yaml", "application/yaml", "application/x-sh"):
            return "code" if ext in CODE_EXTS else "text"
        for prefix, kind in KIND_BY_MIME_PREFIX:
            if m.startswith(prefix):
                if kind == "text":
                    return "code" if ext in CODE_EXTS else "text"
                return kind
        if "font" in m:
            return "other"
    if ext:
        guess = MIME_BY_EXT.get(ext, "")
        if guess and guess != m:
            return kind_from(guess, None, hint)
        if ext in (".zip", ".rar", ".7z", ".tar", ".gz", ".tgz", ".bz2", ".xz"):
            return "archive"
        if ext in CODE_EXTS:
            return "code"
        if ext in (".txt", ".md", ".markdown", ".csv", ".tsv", ".log"):
            return "text"
    return "unknown"


def detect_mime_from_bytes(data: bytes) -> str:
    """Small magic-byte sniffer (no external dependencies)."""
    if not data:
        return "application/octet-stream"
    b = data[:512]
    if b.startswith(b"%PDF-"):
        return "application/pdf"
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if b.startswith(b"GIF87a") or b.startswith(b"GIF89a"):
        return "image/gif"
    if len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"WAVE":
        return "audio/wav"
    if len(b) >= 12 and b[:4] == b"RIFF" and b[8:12] == b"AVI ":
        return "video/x-msvideo"
    if b.startswith(b"PK\x03\x04") or b.startswith(b"PK\x05\x06") or b.startswith(b"PK\x07\x08"):
        return "application/zip"
    if b.startswith(b"\x1f\x8b"):
        return "application/gzip"
    if b.startswith(b"BZh"):
        return "application/x-bzip2"
    if b.startswith(b"\xfd7zXZ\x00"):
        return "application/x-xz"
    if b.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "application/x-7z-compressed"
    if b.startswith(b"Rar!\x1a\x07"):
        return "application/vnd.rar"
    if len(b) >= 12 and b[4:8] == b"ftyp":
        brand = b[8:12]
        if brand in (b"qt  ",):
            return "video/quicktime"
        if brand.startswith(b"M4A"):
            return "audio/mp4"
        if brand in (b"avif", b"avis"):
            return "image/avif"
        return "video/mp4"
    if b.startswith(b"\x1aE\xdf\xa3"):
        return "video/webm"
    if b.startswith(b"OggS"):
        return "audio/ogg"
    if b.startswith(b"ID3") or (len(b) >= 2 and b[0] == 0xFF and (b[1] & 0xE0) == 0xE0):
        return "audio/mpeg"
    if b.startswith(b"fLaC"):
        return "audio/flac"
    stripped = b.lstrip()
    low = stripped[:256].lower()
    if low.startswith(b"<!doctype html") or low.startswith(b"<html") or low.startswith(b"<head") or low.startswith(b"<body"):
        return "text/html"
    if low.startswith(b"<svg") or (low.startswith(b"<?xml") and b"<svg" in low[:400]):
        return "image/svg+xml"
    if low.startswith(b"<?xml"):
        return "application/xml"
    if stripped[:1] in (b"{", b"["):
        # JSON-ish; text sniffing below confirms readability, but do not over-claim.
        return "application/json"
    # Readable text heuristic
    sample = b[:512]
    printable = sum(1 for x in sample if x in (9, 10, 13) or 32 <= x < 127 or x >= 0x80)
    if printable / max(1, len(sample)) > 0.85:
        return "text/plain"
    return "application/octet-stream"


def looks_like_html(data: bytes) -> bool:
    head = data[:1024].lstrip().lower()
    return head.startswith(b"<!doctype html") or head.startswith(b"<html") or b"<html" in head[:200]


def kind_matches(expected_kind: str, detected_mime: str, expected_mime: Optional[str] = None) -> tuple[bool, Optional[str]]:
    """Conservative compatibility check between declared kind and detected bytes.

    Returns (ok, reason_code). Unknown/missing expected kind always passes.
    """
    if not expected_kind or expected_kind == "unknown":
        return True, None
    m = (detected_mime or "").split(";")[0].lower()
    if expected_kind == "image":
        ok = m.startswith("image/")
    elif expected_kind == "video":
        ok = m.startswith("video/")
    elif expected_kind == "audio":
        ok = m.startswith("audio/")
    elif expected_kind == "archive":
        ok = m in ARCHIVE_MIMES or m in ("application/zip", "application/octet-stream", "application/x-tar")
    elif expected_kind == "document":
        if m == "text/html" and "html" not in (expected_mime or "").lower():
            # A declared document (PDF/Office/archive-document) must not silently accept a login/error HTML page.
            ok = False
        else:
            ok = m in DOCUMENT_MIMES or m.startswith("text/") or m in ("application/zip", "application/json", "application/xml", "application/octet-stream")
    elif expected_kind in ("text", "code"):
        ok = m.startswith("text/") or m in ("application/json", "application/xml", "application/javascript", "application/x-yaml", "application/yaml", "application/octet-stream")
    elif expected_kind == "other":
        ok = True
    else:
        ok = True
    return (ok, None if ok else "content_type_mismatch")
