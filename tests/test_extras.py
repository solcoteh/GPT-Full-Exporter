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
