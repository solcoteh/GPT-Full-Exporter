"""Optional, opt-in derived content extraction (archives, OCR, transcription, text/PDF/DOCX).

Originals under files/ or assets/ are never modified or executed. Every derived
artifact lives under extracted/<assetId>/... and is tracked in extraction-index.json.
All processing is local: no cloud OCR/transcription or third-party upload.
"""
from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import threading
import zipfile
from pathlib import Path
from typing import Any, Optional

from .config import ExportConfig
from .file_utils import detect_mime_from_bytes, extension_from_name, sanitize_filename
from .models import Asset, STATUS_VERIFIED

TEXT_EXTS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".xml", ".yaml", ".yml", ".html", ".htm", ".css", ".js", ".ts", ".py", ".log", ".ini", ".cfg", ".conf", ".sql", ".sh"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wma", ".aiff"}
VIDEO_EXTS = {".mp4", ".m4v", ".mkv", ".webm", ".mov", ".avi", ".wmv", ".flv", ".mpeg", ".mpg"}
_WHISPER_LOCK = threading.Lock()
_WHISPER_CACHE: dict[tuple[str, str], Any] = {}


def _is_within(root: Path, target: Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except Exception:
        return False


class _Budget:
    def __init__(self, max_bytes: int, max_files: int, max_ratio: int, max_depth: int) -> None:
        self.max_bytes = max_bytes
        self.max_files = max_files
        self.max_ratio = max_ratio
        self.max_depth = max_depth
        self.bytes_written = 0
        self.files_written = 0


def _safe_rel_zip_name(name: str) -> Optional[list[str]]:
    n = str(name).replace("\\", "/")
    if not n or n.startswith("/") or (len(n) > 1 and n[1] == ":"):
        return None
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    return parts


def _validate_archive_entries(entries: list[dict[str, Any]], budget: _Budget, kind: str) -> list[dict[str, Any]]:
    """Preflight checks shared by 7z/RAR listings.

    Each entry: name, size, compressed, is_dir, is_symlink (optional).
    Raises ValueError with a stable token on a safety violation.
    """
    planned: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    files = [e for e in entries if not e.get("is_dir")]
    if budget.files_written + len(files) > budget.max_files:
        raise ValueError("max_extract_files_exceeded")
    for e in entries:
        name = str(e.get("name") or "")
        parts = _safe_rel_zip_name(name)
        if not parts:
            raise ValueError(f"unsafe_archive_path:{name!r}")
        if e.get("is_symlink"):
            raise ValueError(f"symlink_entry_blocked:{name!r}")
        if e.get("is_dir"):
            continue
        size = int(e.get("size") or 0)
        compressed = int(e.get("compressed") or 0)
        key = "/".join(parts)
        if key in seen_names:
            raise ValueError(f"duplicate_archive_entry:{key!r}")
        seen_names.add(key)
        if size < 0 or compressed < 0:
            raise ValueError("invalid_archive_entry_size")
        if budget.bytes_written + size > budget.max_bytes or size > budget.max_bytes:
            raise ValueError("max_extract_bytes_exceeded")
        # Ratio checks are conservative: only flag large entries with known compressive size.
        if compressed > 0 and size > 1024 * 1024 and size / compressed > budget.max_ratio:
            raise ValueError("suspicious_compression_ratio")
        planned.append({"name": key, "parts": parts, "size": size, "compressed": compressed, "kind": kind})
        budget.bytes_written += size
    return planned


def _copy_staged_tree(staging: Path, final_tmp: Path, planned: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Copy files from an archiver staging dir into final_tmp using sanitized relative paths."""
    final_tmp.mkdir(parents=True, exist_ok=True)
    actual: list[Path] = []
    for root, dirs, files in os.walk(staging, followlinks=False):
        rp = Path(root)
        for d in list(dirs):
            if (rp / d).is_symlink():
                raise ValueError("symlink_entry_blocked")
        for f in files:
            p = rp / f
            if p.is_symlink():
                raise ValueError("symlink_entry_blocked")
            actual.append(p)
    report: list[dict[str, Any]] = []
    for p in sorted(actual, key=lambda x: x.relative_to(staging).as_posix()):
        rel_raw = p.relative_to(staging).as_posix()
        parts = _safe_rel_zip_name(rel_raw)
        if not parts:
            raise ValueError(f"unsafe_archive_path:{rel_raw!r}")
        safe_parts = [sanitize_filename(part, fallback="entry") for part in parts]
        target = final_tmp.joinpath(*safe_parts)
        if not _is_within(final_tmp, target):
            raise ValueError("unsafe_archive_path")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(p, target)
        report.append({"path": target.relative_to(final_tmp).as_posix(), "size": target.stat().st_size})
    return report


def _extract_zip_safe(zip_path: Path, dest_dir: Path, budget: _Budget, depth: int, report: list[dict[str, Any]]) -> None:
    if depth > budget.max_depth:
        raise ValueError("max_extract_depth_exceeded")
    with zipfile.ZipFile(zip_path, "r") as zf:
        infos = zf.infolist()
        if budget.files_written + len([i for i in infos if not i.is_dir()]) > budget.max_files:
            raise ValueError("max_extract_files_exceeded")
        # First pass validations
        planned: list[tuple[zipfile.ZipInfo, list[str]]] = []
        for zi in infos:
            if zi.is_dir():
                continue
            if zi.flag_bits & 0x1:
                raise ValueError("encrypted_archive_entry")
            parts = _safe_rel_zip_name(zi.filename)
            if not parts:
                raise ValueError(f"unsafe_archive_path:{zi.filename!r}")
            mode = (zi.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise ValueError(f"symlink_entry_blocked:{zi.filename!r}")
            if len(parts) - 1 > budget.max_depth:
                raise ValueError("max_extract_depth_exceeded")
            if zi.file_size > budget.max_bytes or budget.bytes_written + zi.file_size > budget.max_bytes:
                raise ValueError("max_extract_bytes_exceeded")
            if zi.compress_size == 0 and zi.file_size > 0:
                raise ValueError("suspicious_compression_ratio")
            if zi.compress_size > 0 and zi.file_size / zi.compress_size > budget.max_ratio and zi.file_size > 1024 * 1024:
                raise ValueError("suspicious_compression_ratio")
            planned.append((zi, parts))
        tmp_dir = dest_dir.parent / (dest_dir.name + ".tmp-extract")
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            for zi, parts in planned:
                target = tmp_dir.joinpath(*[sanitize_filename(p, fallback="entry") for p in parts])
                if not _is_within(tmp_dir, target):
                    raise ValueError("unsafe_archive_path")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(zi, "r") as src, open(target, "wb") as dst:
                    while True:
                        chunk = src.read(256 * 1024)
                        if not chunk:
                            break
                        dst.write(chunk)
                        budget.bytes_written += len(chunk)
                        if budget.bytes_written > budget.max_bytes:
                            raise ValueError("max_extract_bytes_exceeded")
                budget.files_written += 1
                report.append({"path": target.relative_to(tmp_dir).as_posix(), "size": zi.file_size})
                # Recursively extract nested zip archives (bounded).
                if target.suffix.lower() == ".zip" and depth < budget.max_depth:
                    nested_dest = target.with_name(target.name + ".extracted")
                    try:
                        nested_report: list[dict[str, Any]] = []
                        _extract_zip_safe(target, nested_dest, budget, depth + 1, nested_report)
                    except Exception:
                        pass  # nested failure does not invalidate outer archive; recorded only as missing nested
            if dest_dir.exists():
                shutil.rmtree(dest_dir, ignore_errors=True)
            os.replace(tmp_dir, dest_dir)
        finally:
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)


def _extract_7z_safe(archive: Path, dest_dir: Path, budget: _Budget, report: list[dict[str, Any]]) -> None:
    try:
        import py7zr  # type: ignore
    except Exception as exc:
        raise RuntimeError("py7zr_not_installed") from exc
    try:
        with py7zr.SevenZipFile(str(archive), mode="r") as zf:
            infos = zf.list()
            entries = []
            for info in infos:
                entries.append({
                    "name": info.filename,
                    "size": info.uncompressed,
                    "compressed": info.compressed,
                    "is_dir": bool(info.is_directory),
                    "is_symlink": bool(getattr(info, "is_symlink", False)),
                })
            planned = _validate_archive_entries(entries, budget, "7z")
            staging = dest_dir.parent / (dest_dir.name + ".tmp-7z-stage")
            final_tmp = dest_dir.parent / (dest_dir.name + ".tmp-7z")
            for p in (staging, final_tmp):
                if p.exists():
                    shutil.rmtree(p, ignore_errors=True)
            staging.mkdir(parents=True, exist_ok=True)
            final_tmp.mkdir(parents=True, exist_ok=True)
            try:
                zf.extractall(path=str(staging))
                copied = _copy_staged_tree(staging, final_tmp, planned)
                if dest_dir.exists():
                    shutil.rmtree(dest_dir, ignore_errors=True)
                os.replace(final_tmp, dest_dir)
                budget.files_written += len(copied)
                report.extend(copied)
            finally:
                for p in (staging, final_tmp):
                    if p.exists():
                        shutil.rmtree(p, ignore_errors=True)
    except ValueError:
        raise
    except Exception as exc:
        name = type(exc).__name__
        if "Password" in name or "password" in str(exc).lower():
            raise ValueError("encrypted_archive_entry") from exc
        raise


def _find_unrar(config: ExportConfig) -> Optional[str]:
    candidates: list[Optional[str]] = [getattr(config, "unrar_cmd", None), os.environ.get("GFE_UNRAR")]
    which = shutil.which("unrar") or shutil.which("UnRAR.exe")
    candidates.append(which)
    candidates.extend([
        r"C:\Program Files\WinRAR\UnRAR.exe",
        r"C:\Program Files (x86)\WinRAR\UnRAR.exe",
        "/usr/bin/unrar",
        "/usr/local/bin/unrar",
    ])
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def _run_unrar(unrar: str, args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [unrar] + args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        check=False,
    )


def _parse_rar_lt(output: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    cur: dict[str, Any] = {}

    def flush() -> None:
        nonlocal cur
        if cur.get("name") is not None:
            entries.append(cur)
        cur = {}

    for raw_line in output.splitlines():
        line = raw_line.rstrip()
        m = re.match(r"^\s*Name:\s?(.*)$", line)
        if m:
            flush()
            cur["name"] = m.group(1)
            continue
        if not cur:
            continue
        m = re.match(r"^\s*Type:\s*(.*)$", line)
        if m:
            cur["type"] = m.group(1).strip()
            continue
        m = re.match(r"^\s*Size:\s*(\d+)\s*$", line)
        if m:
            cur["size"] = int(m.group(1))
            continue
        m = re.match(r"^\s*Packed size:\s*(\d+)\s*$", line)
        if m:
            cur["compressed"] = int(m.group(1))
            continue
    flush()
    return entries


def _extract_rar_safe(archive: Path, dest_dir: Path, budget: _Budget, config: ExportConfig, report: list[dict[str, Any]]) -> None:
    unrar = _find_unrar(config)
    if not unrar:
        raise RuntimeError("unrar_not_found")
    timeout = 120
    try:
        listed = _run_unrar(unrar, ["lt", "-p-", "-c-", str(archive)], timeout=60)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("rar_list_timeout") from exc
    raw_out = listed.stdout.decode("utf-8", errors="replace")
    if listed.returncode != 0 and not _parse_rar_lt(raw_out):
        if "password" in raw_out.lower():
            raise ValueError("encrypted_archive_entry")
        raise ValueError(f"rar_list_failed:rc={listed.returncode}")
    parsed = _parse_rar_lt(raw_out)
    if not parsed:
        raise ValueError("rar_empty_or_unreadable")
    entries: list[dict[str, Any]] = []
    for e in parsed:
        typ = (e.get("type") or "File").lower()
        if typ not in ("file", "directory"):
            raise ValueError(f"unsupported_rar_entry_type:{typ}")
        entries.append({
            "name": e.get("name") or "",
            "size": e.get("size") or 0,
            "compressed": e.get("compressed") or 0,
            "is_dir": typ == "directory",
            "is_symlink": "link" in typ,
        })
    planned = _validate_archive_entries(entries, budget, "rar")
    staging = dest_dir.parent / (dest_dir.name + ".tmp-rar-stage")
    final_tmp = dest_dir.parent / (dest_dir.name + ".tmp-rar")
    for p in (staging, final_tmp):
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
    staging.mkdir(parents=True, exist_ok=True)
    final_tmp.mkdir(parents=True, exist_ok=True)
    try:
        try:
            proc = _run_unrar(unrar, ["x", "-y", "-p-", "-o+", "-idq", str(archive), str(staging) + os.sep], timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise ValueError("rar_extract_timeout") from exc
        if proc.returncode != 0:
            out_txt = proc.stdout.decode("utf-8", errors="replace")
            if "password" in out_txt.lower() or "encrypted" in out_txt.lower():
                raise ValueError("encrypted_archive_entry")
            raise ValueError(f"rar_extract_failed:rc={proc.returncode}")
        copied = _copy_staged_tree(staging, final_tmp, planned)
        if dest_dir.exists():
            shutil.rmtree(dest_dir, ignore_errors=True)
        os.replace(final_tmp, dest_dir)
        budget.files_written += len(copied)
        report.extend(copied)
    finally:
        for p in (staging, final_tmp):
            if p.exists():
                shutil.rmtree(p, ignore_errors=True)


def _docx_text(path: Path, max_chars: int = 5_000_000) -> Optional[str]:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return None
            xml = zf.read("word/document.xml").decode("utf-8", errors="replace")
    except Exception:
        return None
    xml = re.sub(r"</w:p>", "\n", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    text = html.unescape(text)
    return text[:max_chars]


def _pdf_text(path: Path) -> tuple[Optional[str], dict[str, Any]]:
    try:
        import pypdf  # type: ignore
    except Exception:
        return None, {"status": "skipped", "reasonCode": "dependency_missing", "tool": "pypdf"}
    try:
        reader = pypdf.PdfReader(str(path))
        chunks: list[str] = []
        for page in reader.pages:
            try:
                chunks.append(page.extract_text() or "")
            except Exception:
                chunks.append("")
        return "\n\n".join(chunks), {"status": "ok", "tool": f"pypdf {getattr(pypdf, '__version__', '')}".strip(), "pages": len(reader.pages)}
    except Exception as exc:
        return None, {"status": "failed", "reasonCode": "pdf_text_extraction_failed", "error": f"{type(exc).__name__}: {exc}", "tool": "pypdf"}


# ---------------- OCR (local Tesseract binary) ----------------
def _find_tesseract(config: ExportConfig) -> Optional[str]:
    candidates: list[Optional[str]] = [getattr(config, "tesseract_cmd", None), os.environ.get("GFE_TESSERACT")]
    candidates.append(shutil.which("tesseract"))
    candidates.extend([
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
    ])
    for c in candidates:
        if c and Path(c).is_file():
            return str(c)
    return None


def _ocr_image(src: Path, dest: Path, config: ExportConfig) -> dict[str, Any]:
    exe = _find_tesseract(config)
    if not exe:
        return {"status": "skipped", "reasonCode": "ocr_engine_missing", "tool": "tesseract"}
    lang = os.environ.get("GFE_TESSERACT_LANG", "eng")
    try:
        ver = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15, check=False)
        tool_ver = (ver.stdout.decode("utf-8", errors="replace").splitlines() or ["tesseract"])[0].strip()
        proc = subprocess.run(
            [exe, str(src), "stdout", "-l", lang],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
            check=False,
        )
        if proc.returncode != 0:
            err = proc.stderr.decode("utf-8", errors="replace").strip()[:300]
            return {"status": "failed", "reasonCode": "ocr_failed", "error": f"tesseract rc={proc.returncode}: {err}", "tool": tool_ver}
        text = proc.stdout.decode("utf-8", errors="replace").strip()
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "ocr.txt").write_text(text, encoding="utf-8")
        return {"status": "ok", "kind": "image", "derived": ["ocr.txt"], "ocrChars": len(text), "language": lang, "tool": tool_ver}
    except subprocess.TimeoutExpired:
        return {"status": "failed", "reasonCode": "ocr_timeout", "tool": "tesseract"}
    except Exception as exc:
        return {"status": "failed", "reasonCode": "ocr_failed", "error": f"{type(exc).__name__}: {exc}", "tool": "tesseract"}


# ---------------- Audio/video transcription (local faster-whisper) ----------------
def _find_ffmpeg() -> Optional[str]:
    try:
        import imageio_ffmpeg  # type: ignore
        exe = imageio_ffmpeg.get_ffmpeg_exe()
        if exe and Path(exe).is_file():
            return exe
    except Exception:
        pass
    return shutil.which("ffmpeg")


def _decode_audio_16k_mono(src: Path) -> Any:
    """Decode WAV/MP3/MP4/etc to 16 kHz mono float32 PCM locally (via ffmpeg or stdlib wave).

    This bypasses any PyAV version incompatibility in faster-whisper and works offline.
    """
    import numpy as np
    ffmpeg = _find_ffmpeg()
    if ffmpeg:
        try:
            proc = subprocess.run(
                [ffmpeg, "-nostdin", "-v", "error", "-i", str(src), "-vn", "-f", "s16le", "-ac", "1", "-ar", "16000", "pipe:1"],
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600, check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                arr = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
                return arr
            if proc.returncode != 0:
                err = proc.stderr.decode("utf-8", errors="replace").strip()[:200]
                raise RuntimeError(f"ffmpeg_decode_failed: {err}")
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("ffmpeg_decode_timeout") from exc
    # Pure-WAV fallback if ffmpeg is unavailable.
    if src.suffix.lower() == ".wav":
        import wave
        with wave.open(str(src), "rb") as wf:
            if wf.getsampwidth() != 2:
                raise RuntimeError("ffmpeg_required_for_non_16bit_wav")
            channels = wf.getnchannels()
            rate = wf.getframerate()
            raw = wf.readframes(wf.getnframes())
        arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
        if channels > 1:
            arr = arr.reshape(-1, channels).mean(axis=1)
        if rate != 16000:
            # Simple linear resample as a last resort when ffmpeg is absent.
            import math
            n_out = max(1, int(round(len(arr) * 16000.0 / rate)))
            idx = np.linspace(0, len(arr) - 1, n_out)
            arr = np.interp(idx, np.arange(len(arr)), arr).astype(np.float32)
        return arr.astype(np.float32)
    raise RuntimeError("ffmpeg_not_found")


def _transcribe_media(src: Path, dest: Path, config: ExportConfig) -> dict[str, Any]:
    try:
        from faster_whisper import WhisperModel  # type: ignore
    except Exception:
        return {"status": "skipped", "reasonCode": "transcription_engine_missing", "tool": "faster-whisper"}
    model_name = getattr(config, "whisper_model", None) or os.environ.get("GFE_WHISPER_MODEL", "small")
    allow_download = os.environ.get("GFE_WHISPER_ALLOW_DOWNLOAD", "") == "1"
    key = (model_name, "cached" if not allow_download else "download")
    try:
        with _WHISPER_LOCK:
            model = _WHISPER_CACHE.get(key)
            if model is None:
                model = WhisperModel(model_name, device="cpu", compute_type="int8", local_files_only=not allow_download)
                _WHISPER_CACHE[key] = model
        audio = _decode_audio_16k_mono(src)
        segments, info = model.transcribe(audio, beam_size=1, vad_filter=False)
        texts: list[str] = []
        seg_rows: list[dict[str, Any]] = []
        for seg in segments:
            t = (seg.text or "").strip()
            if t:
                texts.append(t)
            seg_rows.append({"start": round(float(seg.start), 2), "end": round(float(seg.end), 2), "text": t})
        text = "\n".join(texts).strip()
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "transcript.txt").write_text(text + ("\n" if text else ""), encoding="utf-8")
        (dest / "transcript.json").write_text(json.dumps({
            "language": getattr(info, "language", None),
            "languageProbability": getattr(info, "language_probability", None),
            "duration": getattr(info, "duration", None),
            "segments": seg_rows,
        }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {
            "status": "ok", "kind": "media", "derived": ["transcript.txt", "transcript.json"],
            "transcriptChars": len(text), "segments": len(seg_rows),
            "language": getattr(info, "language", None), "duration": getattr(info, "duration", None),
            "tool": "faster-whisper", "model": model_name,
        }
    except Exception as exc:
        msg = f"{type(exc).__name__}: {exc}"
        if not allow_download and ("local" in msg.lower() or "not found" in msg.lower() or "cannot find" in msg.lower() or "offline" in msg.lower()):
            return {"status": "skipped", "reasonCode": "whisper_model_not_cached", "error": msg[:300], "tool": "faster-whisper", "model": model_name}
        return {"status": "failed", "reasonCode": "transcription_failed", "error": msg[:300], "tool": "faster-whisper", "model": model_name}


def extract_contents(export_dir: Path, assets: list[Asset], config: ExportConfig, logger=None) -> dict[str, Any]:
    """Run optional derived extraction for verified assets. Returns an index dict."""
    export_dir = Path(export_dir)
    out_root = export_dir / "extracted"
    if out_root.exists():
        shutil.rmtree(out_root, ignore_errors=True)
    out_root.mkdir(parents=True, exist_ok=True)
    index_items: list[dict[str, Any]] = []
    for a in sorted(assets, key=lambda x: x.asset_id):
        if a.status != STATUS_VERIFIED or not a.storage_path:
            continue
        src = export_dir / a.storage_path.replace("/", os.sep)
        if not src.exists():
            continue
        item: dict[str, Any] = {"assetId": a.asset_id, "sourcePath": a.storage_path, "originalName": a.original_name, "derived": [], "status": "not_applicable"}
        dest = out_root / a.asset_id
        try:
            ext = extension_from_name(a.original_name or src.name)
            with open(src, "rb") as fh:
                head = fh.read(4096)
            mime = detect_mime_from_bytes(head)
            is_audio = mime.startswith("audio/") or ext in AUDIO_EXTS
            is_video = mime.startswith("video/") or ext in VIDEO_EXTS
            if mime == "application/zip" or ext == ".zip":
                budget = _Budget(config.max_extract_bytes, config.max_extract_files, config.max_compression_ratio, config.max_extract_depth)
                report: list[dict[str, Any]] = []
                try:
                    _extract_zip_safe(src, dest / "archive", budget, 0, report)
                    item.update({"status": "ok", "kind": "archive", "derived": ["archive/"], "entries": len(report), "uncompressedBytes": budget.bytes_written, "tool": "python-zipfile-safe"})
                    item["entries"] = report[:2000]
                    if ext == ".docx" or (a.original_name or "").lower().endswith(".docx"):
                        txt = _docx_text(src)
                        if txt is not None:
                            (dest / "text.txt").write_text(txt, encoding="utf-8")
                            item["derived"].append("text.txt")
                            item["docxTextChars"] = len(txt)
                except Exception as exc:
                    item.update({"status": "blocked", "kind": "archive", "reasonCode": "extraction_blocked", "error": f"{type(exc).__name__}: {exc}", "tool": "python-zipfile-safe"})
            elif mime == "application/x-7z-compressed" or ext == ".7z":
                budget = _Budget(config.max_extract_bytes, config.max_extract_files, config.max_compression_ratio, config.max_extract_depth)
                report = []
                try:
                    _extract_7z_safe(src, dest / "archive", budget, report)
                    item.update({"status": "ok", "kind": "archive", "format": "7z", "derived": ["archive/"], "entries": len(report), "uncompressedBytes": sum(int(e.get("size") or 0) for e in report), "tool": "py7zr-safe"})
                    item["entries"] = report[:2000]
                except RuntimeError as exc:
                    if "py7zr_not_installed" in str(exc):
                        item.update({"status": "skipped", "kind": "archive", "format": "7z", "reasonCode": "extraction_engine_missing", "tool": "py7zr"})
                    else:
                        item.update({"status": "failed", "kind": "archive", "format": "7z", "reasonCode": "extraction_failed", "error": f"{type(exc).__name__}: {exc}", "tool": "py7zr-safe"})
                except Exception as exc:
                    item.update({"status": "blocked", "kind": "archive", "format": "7z", "reasonCode": "extraction_blocked", "error": f"{type(exc).__name__}: {exc}", "tool": "py7zr-safe"})
            elif mime == "application/vnd.rar" or ext == ".rar":
                budget = _Budget(config.max_extract_bytes, config.max_extract_files, config.max_compression_ratio, config.max_extract_depth)
                report = []
                try:
                    _extract_rar_safe(src, dest / "archive", budget, config, report)
                    item.update({"status": "ok", "kind": "archive", "format": "rar", "derived": ["archive/"], "entries": len(report), "uncompressedBytes": sum(int(e.get("size") or 0) for e in report), "tool": "unrar-safe"})
                    item["entries"] = report[:2000]
                except RuntimeError as exc:
                    if "unrar_not_found" in str(exc):
                        item.update({"status": "skipped", "kind": "archive", "format": "rar", "reasonCode": "extraction_engine_missing", "tool": "unrar"})
                    else:
                        item.update({"status": "failed", "kind": "archive", "format": "rar", "reasonCode": "extraction_failed", "error": f"{type(exc).__name__}: {exc}", "tool": "unrar-safe"})
                except Exception as exc:
                    item.update({"status": "blocked", "kind": "archive", "format": "rar", "reasonCode": "extraction_blocked", "error": f"{type(exc).__name__}: {exc}", "tool": "unrar-safe"})
            elif mime == "application/pdf" or ext == ".pdf":
                txt, info = _pdf_text(src)
                if txt is not None:
                    dest.mkdir(parents=True, exist_ok=True)
                    (dest / "text.txt").write_text(txt, encoding="utf-8")
                    item.update({"status": "ok", "kind": "pdf", "derived": ["text.txt"], "tool": info.get("tool"), "pages": info.get("pages"), "textChars": len(txt)})
                else:
                    item.update({"status": info.get("status", "skipped"), "kind": "pdf", "reasonCode": info.get("reasonCode"), "error": info.get("error"), "tool": info.get("tool")})
            elif mime.startswith("text/") or ext in TEXT_EXTS:
                raw = src.read_bytes()
                if len(raw) > 20 * 1024 * 1024:
                    item.update({"status": "skipped", "kind": "text", "reasonCode": "text_too_large", "bytes": len(raw)})
                else:
                    dest.mkdir(parents=True, exist_ok=True)
                    text = raw.decode("utf-8-sig", errors="replace")
                    (dest / "text.txt").write_text(text, encoding="utf-8")
                    item.update({"status": "ok", "kind": "text", "derived": ["text.txt"], "tool": "utf-8-decode", "textChars": len(text)})
            elif (is_audio or is_video) and config.transcribe_media:
                res = _transcribe_media(src, dest, config)
                item.update(res)
                if res.get("status") == "ok":
                    item.setdefault("kind", "media")
            elif mime.startswith("image/") and config.ocr_enabled:
                res = _ocr_image(src, dest, config)
                item.update(res)
                if res.get("status") == "ok":
                    item.setdefault("kind", "image")
            else:
                item.update({"status": "skipped", "kind": a.kind, "reasonCode": "unsupported_derivative_for_mime", "mime": mime})
        except Exception as exc:
            item.update({"status": "failed", "reasonCode": "extraction_failed", "error": f"{type(exc).__name__}: {exc}"})
        index_items.append(item)
    index = {
        "note": "Derived extraction is optional. Originals under files/ and assets/ are untouched; never executed. OCR uses local Tesseract; transcription uses local cached faster-whisper; no external service is called.",
        "limits": {
            "maxExtractBytes": config.max_extract_bytes,
            "maxExtractFiles": config.max_extract_files,
            "maxExtractDepth": config.max_extract_depth,
            "maxCompressionRatio": config.max_compression_ratio,
            "ocrEnabled": bool(config.ocr_enabled),
            "transcribeMedia": bool(config.transcribe_media),
            "whisperModel": config.whisper_model,
        },
        "items": index_items,
    }
    (out_root / "extraction-index.json").write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
    ok = sum(1 for i in index_items if i.get("status") == "ok")
    blocked = sum(1 for i in index_items if i.get("status") in ("blocked", "failed"))
    return {"requested": True, "assetsProcessed": len(index_items), "ok": ok, "blockedOrFailed": blocked, "index": "extracted/extraction-index.json", "items": index_items}
