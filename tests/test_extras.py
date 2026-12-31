"""Optional local extraction tests: 7z, RAR, OCR (skip cleanly when tools are absent)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from gpt_full_exporter.archive import sha256_file
from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.content_extract import extract_contents, _find_tesseract, _find_unrar, _find_ffmpeg
from gpt_full_exporter.models import Asset, STATUS_VERIFIED


def _asset(asset_id: str, name: str, storage: str, kind: str) -> Asset:
    return Asset(asset_id=asset_id, identity=f"file:{asset_id}", source_id=asset_id, category="uploaded", kind=kind, original_name=name, status=STATUS_VERIFIED, storage_path=storage)


def _stamp(root: Path, assets: list[Asset]) -> None:
    for a in assets:
        p = root / a.storage_path
        a.sha256 = sha256_file(p)
        a.size_actual = p.stat().st_size


class SevenZipExtractionTests(unittest.TestCase):
    def test_7z_extracts_safely_and_reports_entries(self):
        try:
            import py7zr
        except Exception:
            self.skipTest("py7zr not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            src = root / "hello.txt"; src.write_text("hello 7z", encoding="utf-8")
            arc = up / "sample.7z"
            with py7zr.SevenZipFile(arc, "w") as zf:
                zf.write(src, "hello.txt")
            a = _asset("asset-0001", "sample.7z", "files/uploaded/sample.7z", "archive")
            _stamp(root, [a])
            info = extract_contents(root, [a], ExportConfig(extract_contents=True).validated())
            item = info["items"][0]
            self.assertEqual(item["status"], "ok", item)
            self.assertEqual(item.get("format"), "7z")
            self.assertEqual((root / "extracted" / "asset-0001" / "archive" / "hello.txt").read_text(encoding="utf-8"), "hello 7z")
            self.assertTrue((root / "extracted" / "extraction-index.json").exists())

    def test_7z_compression_bomb_is_blocked(self):
        try:
            import py7zr
        except Exception:
            self.skipTest("py7zr not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            src = root / "zeros.bin"; src.write_bytes(b"\0" * (2 * 1024 * 1024))
            arc = up / "bomb.7z"
            with py7zr.SevenZipFile(arc, "w") as zf:
                zf.write(src, "zeros.bin")
            a = _asset("asset-0002", "bomb.7z", "files/uploaded/bomb.7z", "archive")
            _stamp(root, [a])
            cfg = ExportConfig(extract_contents=True, max_compression_ratio=100).validated()
            info = extract_contents(root, [a], cfg)
            item = info["items"][0]
            self.assertEqual(item["status"], "blocked", item)
            self.assertIn("suspicious_compression_ratio", item.get("error", ""))
            self.assertFalse((root / "extracted" / "asset-0002" / "archive").exists())


class TarAndCompressedExtractionTests(unittest.TestCase):
    def test_tar_gz_zip_nested_and_single_compressed_formats(self):
        import io as _io
        import tarfile, gzip, bz2, lzma, zipfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True); stage = root / "stage"; stage.mkdir()
            inner_zip = stage / "inner.zip"
            with zipfile.ZipFile(inner_zip, "w") as zf:
                zf.writestr("inner.txt", "hello nested zip")
            a_txt = stage / "a.txt"; a_txt.write_text("hello tar", encoding="utf-8")
            tgz = up / "bundle.tar.gz"
            with tarfile.open(tgz, "w:gz") as tf:
                tf.add(a_txt, arcname="a.txt")
                tf.add(inner_zip, arcname="inner.zip")
            data = b"hello compressed world\n" * 100
            (up / "note.txt.gz").write_bytes(gzip.compress(data))
            (up / "note.txt.bz2").write_bytes(bz2.compress(data))
            (up / "note.txt.xz").write_bytes(lzma.compress(data))
            txz = up / "bundle.tar.xz"
            with tarfile.open(txz, "w:xz") as tf:
                tf.add(a_txt, arcname="sub/a.txt")
            names = [("bundle.tar.gz", "archive"), ("note.txt.gz", "archive"), ("note.txt.bz2", "archive"), ("note.txt.xz", "archive"), ("bundle.tar.xz", "archive")]
            assets = []
            for i, (name, kind) in enumerate(names, 1):
                a = _asset(f"asset-{i:04d}", name, f"files/uploaded/{name}", kind)
                assets.append(a)
            _stamp(root, assets)
            cfg = ExportConfig(extract_contents=True, max_extract_depth=3).validated()
            info = extract_contents(root, assets, cfg)
            self.assertEqual(info["blockedOrFailed"], 0, info)
            self.assertTrue(all(it["status"] == "ok" for it in info["items"]), info["items"])
            ext = root / "extracted"
            self.assertEqual((ext / "asset-0001" / "archive" / "a.txt").read_text(encoding="utf-8"), "hello tar")
            self.assertEqual((ext / "asset-0001" / "archive" / "inner.zip.extracted" / "inner.txt").read_text(encoding="utf-8"), "hello nested zip")
            for aid in ("asset-0002", "asset-0003", "asset-0004"):
                self.assertEqual((ext / aid / "archive" / "note.txt").read_bytes(), data)
            self.assertEqual((ext / "asset-0005" / "archive" / "sub" / "a.txt").read_text(encoding="utf-8"), "hello tar")

    def test_tar_path_traversal_symlink_and_bomb_blocked(self):
        import io as _io
        import tarfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            # path traversal
            bad = up / "evil.tar"
            with tarfile.open(bad, "w") as tf:
                ti = tarfile.TarInfo("../evil.txt"); payload = b"pwn"; ti.size = len(payload)
                tf.addfile(ti, _io.BytesIO(payload))
            # symlink
            sym = up / "sym.tar"
            with tarfile.open(sym, "w") as tf:
                ti = tarfile.TarInfo("link"); ti.type = tarfile.SYMTYPE; ti.linkname = "/etc/passwd"
                tf.addfile(ti)
            # compression bomb
            zeros = root / "zeros.bin"; zeros.write_bytes(b"\0" * (2 * 1024 * 1024))
            bomb = up / "bomb.tar.gz"
            with tarfile.open(bomb, "w:gz") as tf:
                tf.add(zeros, arcname="zeros.bin")
            assets = []
            for i, name in enumerate(("evil.tar", "sym.tar", "bomb.tar.gz"), 1):
                a = _asset(f"asset-{i:04d}", name, f"files/uploaded/{name}", "archive")
                assets.append(a)
            _stamp(root, assets)
            cfg = ExportConfig(extract_contents=True, max_compression_ratio=100).validated()
            info = extract_contents(root, assets, cfg)
            by_id = {it["assetId"]: it for it in info["items"]}
            self.assertEqual(by_id["asset-0001"]["status"], "blocked")
            self.assertIn("unsafe_archive_path", by_id["asset-0001"]["error"])
            self.assertEqual(by_id["asset-0002"]["status"], "blocked")
            self.assertIn("symlink_entry_blocked", by_id["asset-0002"]["error"])
            self.assertEqual(by_id["asset-0003"]["status"], "blocked")
            self.assertIn("suspicious_compression_ratio", by_id["asset-0003"]["error"])
            self.assertFalse((root / "evil.txt").exists())
            self.assertFalse((root / "extracted" / "asset-0001" / "archive").exists())

    def test_nested_7z_inside_zip_is_extracted_recursively(self):
        try:
            import py7zr
        except Exception:
            self.skipTest("py7zr not installed")
        import zipfile
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True); stage = root / "stage"; stage.mkdir()
            src = stage / "deep.txt"; src.write_text("deep nested 7z", encoding="utf-8")
            inner = stage / "inner.7z"
            with py7zr.SevenZipFile(inner, "w") as zf:
                zf.write(src, "deep.txt")
            outer = up / "outer.zip"
            with zipfile.ZipFile(outer, "w") as zf:
                zf.write(inner, "inner.7z")
            a = _asset("asset-0001", "outer.zip", "files/uploaded/outer.zip", "archive")
            _stamp(root, [a])
            info = extract_contents(root, [a], ExportConfig(extract_contents=True, max_extract_depth=3).validated())
            self.assertEqual(info["items"][0]["status"], "ok", info["items"][0])
            self.assertEqual((root / "extracted" / "asset-0001" / "archive" / "inner.7z.extracted" / "deep.txt").read_text(encoding="utf-8"), "deep nested 7z")


class RarExtractionTests(unittest.TestCase):
    @staticmethod
    def _find_winrar() -> str | None:
        for c in (r"C:\Program Files\WinRAR\WinRAR.exe", r"C:\Program Files (x86)\WinRAR\WinRAR.exe", shutil.which("rar"), shutil.which("WinRAR.exe")):
            if c and Path(c).is_file():
                return str(c)
        return None

    def test_rar_extracts_with_local_unrar_when_available(self):
        unrar = _find_unrar(ExportConfig())
        winrar = self._find_winrar()
        if not unrar or not winrar:
            self.skipTest("local RAR tools (WinRAR/UnRAR) not available")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            src = root / "hello.txt"; src.write_text("hello rar", encoding="utf-8")
            arc = up / "sample.rar"
            proc = subprocess.run([winrar, "a", "-ep1", "-inul", str(arc), str(src)], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            if not arc.exists():
                self.skipTest(f"could not create RAR fixture (rc={proc.returncode})")
            a = _asset("asset-0001", "sample.rar", "files/uploaded/sample.rar", "archive")
            _stamp(root, [a])
            info = extract_contents(root, [a], ExportConfig(extract_contents=True).validated())
            item = info["items"][0]
            self.assertEqual(item["status"], "ok", item)
            self.assertEqual(item.get("format"), "rar")
            self.assertEqual((root / "extracted" / "asset-0001" / "archive" / "hello.txt").read_text(encoding="utf-8"), "hello rar")


class OcrExtractionTests(unittest.TestCase):
    def test_ocr_image_using_local_tesseract_when_available(self):
        if not _find_tesseract(ExportConfig()):
            self.skipTest("local Tesseract not available")
        try:
            from PIL import Image, ImageDraw, ImageFont
        except Exception:
            self.skipTest("Pillow not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            img = Image.new("RGB", (800, 180), "white")
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 60)
            except Exception:
                font = ImageFont.load_default()
            draw.text((20, 50), "HELLO WORLD 123", fill="black", font=font)
            p = up / "ocr.png"; img.save(p)
            a = _asset("asset-0001", "ocr.png", "files/uploaded/ocr.png", "image")
            _stamp(root, [a])
            cfg = ExportConfig(extract_contents=True, ocr_enabled=True).validated()
            info = extract_contents(root, [a], cfg)
            item = info["items"][0]
            self.assertEqual(item["status"], "ok", item)
            self.assertIn("ocr.txt", item["derived"])
            text = (root / "extracted" / "asset-0001" / "ocr.txt").read_text(encoding="utf-8")
            self.assertIn("HELLO", text.upper())
            self.assertIn("123", text)

    def test_pdf_scanned_page_ocr_when_available(self):
        if not _find_tesseract(ExportConfig()):
            self.skipTest("local Tesseract not available")
        try:
            from PIL import Image, ImageDraw, ImageFont
            import pymupdf  # noqa: F401
        except Exception:
            self.skipTest("Pillow/PyMuPDF not installed")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            img = Image.new("RGB", (900, 240), "white")
            draw = ImageDraw.Draw(img)
            try:
                font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 64)
            except Exception:
                font = ImageFont.load_default()
            draw.text((30, 70), "PDF OCR 456", fill="black", font=font)
            pdf = up / "scan.pdf"; img.save(pdf, "PDF", resolution=150)
            a = _asset("asset-0001", "scan.pdf", "files/uploaded/scan.pdf", "document")
            _stamp(root, [a])
            cfg = ExportConfig(extract_contents=True, ocr_enabled=True).validated()
            info = extract_contents(root, [a], cfg)
            item = info["items"][0]
            self.assertEqual(item["status"], "ok", item)
            self.assertIn("ocr.txt", item["derived"])
            self.assertEqual(item.get("ocrPages"), 1)
            ocr = (root / "extracted" / "asset-0001" / "ocr.txt").read_text(encoding="utf-8")
            self.assertIn("PDF OCR 456", ocr.upper())

    def test_ocr_flag_off_keeps_image_skipped(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            p = up / "fake.png"; p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 32)
            a = _asset("asset-0001", "fake.png", "files/uploaded/fake.png", "image")
            _stamp(root, [a])
            info = extract_contents(root, [a], ExportConfig(extract_contents=True).validated())
            item = info["items"][0]
            self.assertEqual(item["status"], "skipped")
            self.assertEqual(item["reasonCode"], "unsupported_derivative_for_mime")

    def test_audio_is_skipped_unless_transcribe_flag_enabled(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            wav = up / "tone.wav"
            # Valid minimal 8kHz mono 16-bit WAV (1 sample)
            import wave
            with wave.open(str(wav), "wb") as wf:
                wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(8000); wf.writeframes(b"\x00\x00" * 800)
            a = _asset("asset-0001", "tone.wav", "files/uploaded/tone.wav", "audio")
            _stamp(root, [a])
            info = extract_contents(root, [a], ExportConfig(extract_contents=True, transcribe_media=False).validated())
            item = info["items"][0]
            self.assertEqual(item["status"], "skipped")
            self.assertEqual(item["reasonCode"], "unsupported_derivative_for_mime")


class TranscriptionExtractionTests(unittest.TestCase):
    def test_transcribe_speech_wav_with_cached_whisper_model(self):
        try:
            import faster_whisper  # noqa: F401
        except Exception:
            self.skipTest("faster-whisper not installed")
        cache = Path.home() / ".cache" / "huggingface" / "hub" / "models--Systran--faster-whisper-small"
        if os.name != "nt" or not cache.exists() or not shutil.which("powershell"):
            self.skipTest("cached faster-whisper small model / Windows SAPI not available")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td); up = root / "files" / "uploaded"; up.mkdir(parents=True)
            wav = up / "speech.wav"
            script = (
                "Add-Type -AssemblyName System.Speech; "
                "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                f"$s.SetOutputToWaveFile('{str(wav)}'); "
                "$s.Speak('Hello, this is a local transcription test. The quick brown fox jumps over the lazy dog.'); "
                "$s.Dispose()"
            )
            proc = subprocess.run(["powershell", "-NoProfile", "-Command", script], stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
            if proc.returncode != 0 or not wav.exists():
                self.skipTest("could not synthesize speech WAV")
            a = _asset("asset-0001", "speech.wav", "files/uploaded/speech.wav", "audio")
            _stamp(root, [a])
            cfg = ExportConfig(extract_contents=True, transcribe_media=True, whisper_model="small").validated()
            info = extract_contents(root, [a], cfg)
            item = info["items"][0]
            self.assertEqual(item["status"], "ok", item)
            self.assertIn("transcript.txt", item["derived"])
            text = (root / "extracted" / "asset-0001" / "transcript.txt").read_text(encoding="utf-8").lower()
            self.assertIn("hello", text)
            self.assertIn("quick brown fox", text)
            meta = json.loads((root / "extracted" / "asset-0001" / "transcript.json").read_text(encoding="utf-8"))
            self.assertTrue(meta.get("segments"))
            self.assertEqual(meta.get("language"), "en")


if __name__ == "__main__":
    unittest.main()
