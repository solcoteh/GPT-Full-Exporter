"""Export directory creation, checksums and ZIP creation/verification."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import zipfile
from pathlib import Path
from typing import Any, Optional

from .errors import ExporterError
from .file_utils import sanitize_filename
from .models import utc_now_iso

EXCLUDED_DIR_NAMES = {".state", ".work"}


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def create_export_dir(output_root: Path, archive_name: Optional[str], title: Optional[str], share_id: str) -> tuple[Path, str]:
    """Create a collision-safe export directory under output_root (never overwrite)."""
    output_root = Path(output_root)
    output_root.mkdir(parents=True, exist_ok=True)
    if archive_name:
        base = sanitize_filename(archive_name, fallback=f"share-{share_id[:8]}")
    elif title and str(title).strip():
        base = sanitize_filename(str(title).strip(), fallback=f"share-{share_id[:8]}")
        base = base.rstrip(" .")[:90] or f"share-{share_id[:8]}"
    else:
        base = f"share-{share_id[:8]}"
    # Avoid names that clash with our internal artifacts.
    if base.lower() in ("con", "prn", "aux", "nul") or base.startswith("."):
        base = "export-" + base.lstrip(".")
    root_resolved = output_root.resolve()
    n = 1
    while True:
        name = base if n == 1 else f"{base}-{n}"
        candidate = (output_root / name).resolve()
        try:
            candidate.relative_to(root_resolved)
        except ValueError as exc:
            raise ExporterError("unsafe_path", "Archive name escapes output root", exit_code=3) from exc
        if not candidate.exists():
            candidate.mkdir(parents=True)
            return candidate, name
        n += 1


def write_json(path: Path, obj: Any, *, indent: int = 2, newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, ensure_ascii=False, indent=indent) + newline
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline=newline)
    os.replace(tmp, path)


def write_text(path: Path, text: str, *, newline: str = "\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline=newline)
    os.replace(tmp, path)


def write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, path)


def iter_archive_files(root: Path) -> list[Path]:
    """Return regular files belonging to the archive (excludes .state/.work)."""
    root = Path(root)
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIR_NAMES)
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            if p.is_file() and not p.is_symlink():
                out.append(p)
    return out


def rel_posix(path: Path, root: Path) -> str:
    return path.relative_to(root).as_posix()


def write_checksums(export_dir: Path) -> dict[str, Any]:
    export_dir = Path(export_dir)
    files = [p for p in iter_archive_files(export_dir) if p.name != "checksums.sha256" or p.parent != export_dir]
    # Exclude the checksums file itself (only at root).
    files = [p for p in files if not (p.parent == export_dir and p.name == "checksums.sha256")]
    lines = []
    total = 0
    for p in sorted(files, key=lambda x: rel_posix(x, export_dir)):
        h = sha256_file(p)
        lines.append(f"{h}  {rel_posix(p, export_dir)}")
        total += p.stat().st_size
    checksum_path = export_dir / "checksums.sha256"
    write_text(checksum_path, "\n".join(lines) + ("\n" if lines else ""))
    return {"entries": len(lines), "bytesHashed": total, "path": "checksums.sha256"}


def create_zip(export_dir: Path, zip_path: Path) -> dict[str, Any]:
    export_dir = Path(export_dir)
    zip_path = Path(zip_path)
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = zip_path.with_name(zip_path.name + ".tmp")
    if tmp.exists():
        tmp.unlink()
    count = 0
    total_input = 0
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
        for p in iter_archive_files(export_dir):
            rel = rel_posix(p, export_dir)
            # checksums.sha256 must be first in ordering for convenience; regular sort puts it early anyway.
            zf.write(p, arcname=rel)
            count += 1
            total_input += p.stat().st_size
    os.replace(tmp, zip_path)
    info = verify_zip(zip_path)
    info.update({"inputFiles": count, "inputBytes": total_input})
    return info


def verify_zip(zip_path: Path) -> dict[str, Any]:
    zip_path = Path(zip_path)
    errors: list[dict[str, Any]] = []
    entries = 0
    total_uncompressed = 0
    names: list[str] = []
    try:
        with zipfile.ZipFile(zip_path, "r") as zf:
            bad = zf.testzip()
            if bad is not None:
                errors.append({"code": "zip_crc_error", "message": f"CRC error in ZIP entry: {bad}", "path": bad})
            for zi in zf.infolist():
                entries += 1
                names.append(zi.filename)
                total_uncompressed += zi.file_size
                if zi.is_dir():
                    continue
                # Read fully in chunks to verify CRC even if testzip skipped after first error.
                with zf.open(zi, "r") as fh:
                    while fh.read(1024 * 1024):
                        pass
            if len(names) != len(set(names)):
                errors.append({"code": "zip_duplicate_entries", "message": "ZIP contains duplicate entry names"})
    except Exception as exc:
        errors.append({"code": "zip_invalid", "message": f"ZIP could not be read: {type(exc).__name__}: {exc}"})
    return {
        "path": str(zip_path),
        "name": zip_path.name,
        "bytes": zip_path.stat().st_size if zip_path.exists() else None,
        "sha256": sha256_file(zip_path) if zip_path.exists() else None,
        "entries": entries,
        "uncompressedBytes": total_uncompressed,
        "verified": not errors,
        "errors": errors,
        "checkedAt": utc_now_iso(),
    }


def safe_extract_zip(zip_path: Path, dest_dir: Path, *, max_total_bytes: Optional[int] = None, max_files: int = 100000) -> list[str]:
    """Extract a ZIP into dest_dir with path-traversal protection. Returns relative names."""
    dest_dir = Path(dest_dir).resolve()
    dest_dir.mkdir(parents=True, exist_ok=True)
    names: list[str] = []
    total = 0
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if len(infos) > max_files:
            raise ValueError(f"ZIP contains too many entries ({len(infos)} > {max_files})")
        for zi in infos:
            name = zi.filename.replace("\\", "/")
            if name.startswith("/") or (len(name) > 1 and name[1] == ":") or ".." in name.split("/"):
                raise ValueError(f"Unsafe ZIP entry path: {zi.filename!r}")
            target = (dest_dir / name).resolve()
            try:
                target.relative_to(dest_dir)
            except ValueError as exc:
                raise ValueError(f"Unsafe ZIP entry path: {zi.filename!r}") from exc
            if zi.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total += zi.file_size
            if max_total_bytes is not None and total > max_total_bytes:
                raise ValueError("ZIP exceeds maximum allowed total extracted size")
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(zi, "r") as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            names.append(name)
    return names
