"""Collision-safe, cross-platform storage path allocation."""
from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Optional

from .file_utils import sanitize_filename


class PathAllocator:
    """Allocates unique relative POSIX paths under an export root.

    Windows paths are case-insensitive, so uniqueness is tracked casefolded.
    No path is allowed to escape the root.
    """

    def __init__(self, root: Path) -> None:
        # Resolve the root once, single-threaded. Per-asset abs_path() avoids Path.resolve()
        # because concurrent directory creation + resolve() on Windows/Python 3.14 can
        # transiently return a truncated extended-length path.
        self.root = Path(os.path.realpath(os.path.abspath(str(root))))
        self._lock = threading.Lock()
        self._used: set[str] = set()

    @staticmethod
    def _key(rel: str) -> str:
        return rel.replace("\\", "/").strip("/").casefold()

    def reserve_existing(self, rel: str) -> bool:
        with self._lock:
            key = self._key(rel)
            if key in self._used:
                return False
            self._used.add(key)
            return True

    def is_used(self, rel: str) -> bool:
        with self._lock:
            return self._key(rel) in self._used

    def allocate(self, directory: str, filename: str, fallback: str = "file") -> str:
        directory = directory.strip("/").replace("\\", "/")
        safe = sanitize_filename(filename, fallback=fallback)
        stem, ext = os.path.splitext(safe)
        if not stem:
            stem = fallback
        with self._lock:
            candidate = f"{directory}/{safe}" if directory else safe
            n = 1
            while self._key(candidate) in self._used:
                n += 1
                candidate = f"{directory}/{stem} ({n}){ext}" if directory else f"{stem} ({n}){ext}"
            self._used.add(self._key(candidate))
            return candidate

    def replace_extension(self, old_rel: str, new_filename: str) -> str:
        """Try to swap old_rel with directory/new_filename; keep old_rel if target is taken."""
        directory = os.path.dirname(old_rel).replace("\\", "/")
        new_rel = f"{directory}/{new_filename}" if directory else new_filename
        with self._lock:
            old_key = self._key(old_rel)
            new_key = self._key(new_rel)
            if new_key == old_key:
                return old_rel
            if new_key in self._used:
                return old_rel
            self._used.discard(old_key)
            self._used.add(new_key)
            return new_rel

    def abs_path(self, rel: str) -> Path:
        """Return a normalized absolute path contained under the export root.

        Pure lexical containment (no filesystem resolve per call) keeps this safe and
        deterministic under concurrent downloads. Symlink components are rejected by
        the normal writer/verifier path checks; rel values come from our allocator and
        sanitizer, never raw source names.
        """
        raw = str(rel).replace("\\", "/")
        parts = raw.split("/")
        if not raw or raw.startswith("/") or (len(raw) > 1 and raw[1] == ":") or any(p == ".." for p in parts):
            raise ValueError(f"Path escapes export root: {rel}")
        p = Path(os.path.normpath(os.path.join(str(self.root), raw.replace("/", os.sep))))
        root_norm = os.path.normcase(str(self.root))
        p_norm = os.path.normcase(str(p))
        try:
            common = os.path.commonpath([root_norm, p_norm])
        except ValueError as exc:
            raise ValueError(f"Path escapes export root: {rel}") from exc
        if common != root_norm or p_norm == root_norm:
            raise ValueError(f"Path escapes export root: {rel}")
        return p
