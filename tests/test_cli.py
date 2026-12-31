"""Offline CLI contract tests (in-process entry point, no live network)."""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from gpt_full_exporter import __version__
from gpt_full_exporter.cli import main as cli_main
from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.pipeline import export_share

from tests.helpers import MockServer

SID = "11111111-2222-3333-4444-555555555555"
SHARE_URL = f"https://chatgpt.com/share/{SID}"


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = cli_main(argv)
    return rc, out.getvalue(), err.getvalue()


class CliContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.srv = MockServer().start()
        cls.raw, cls.raw_bytes = cls.srv.install_fixture(SID)
        cfg = ExportConfig(
            output_root=Path(cls.tmp.name) / "exports",
            formats=("json", "md", "html", "txt", "zip"),
            api_base=cls.srv.base_url,
            allow_private_network=True,
            browser_fallback=False,
            concurrency=2,
            retries=1,
            timeout=8.0,
        ).validated()
        cls.export = export_share(SHARE_URL, cfg, emit=False)
        cls.export_dir = Path(cls.export["exportDir"])
        cls.zip_path = Path(cls.export["zipPath"])

    @classmethod
    def tearDownClass(cls):
        cls.srv.stop()
        cls.tmp.cleanup()

    def test_version_and_help(self):
        rc, out, _ = run_cli(["--version"])
        self.assertEqual(rc, 0)
        self.assertIn(__version__, out)
        rc, out, _ = run_cli(["--help"])
        self.assertEqual(rc, 0)
        for token in ("scan", "export", "batch", "resume", "verify", "Exit codes"):
            self.assertIn(token, out)

    def test_missing_command_and_bad_option_return_exit_3(self):
        rc, _, err = run_cli([])
        self.assertEqual(rc, 3)
        self.assertIn("error[", err)
        rc, _, err = run_cli(["export", SHARE_URL, "--formats", "exe"])
        self.assertEqual(rc, 3)
        self.assertIn("Unsupported format", err)
        rc, _, err = run_cli(["export", SHARE_URL, "--concurrency", "99"])
        self.assertEqual(rc, 3)

    def test_invalid_share_url_returns_exit_3_and_json_error(self):
        rc, out, err = run_cli(["export", "https://example.com/share/not-a-valid-share", "--json"])
        self.assertEqual(rc, 3)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["exitCode"], 3)
        self.assertEqual(payload["error"]["code"], "unsupported_url")
        self.assertIn("error[", err)

    def test_interactive_requires_tty(self):
        class FakeStdin:
            def isatty(self) -> bool:
                return False
        old = os.sys.stdin
        os.sys.stdin = FakeStdin()  # type: ignore[assignment]
        try:
            rc, _, err = run_cli(["export", SHARE_URL, "--interactive"])
        finally:
            os.sys.stdin = old
        self.assertEqual(rc, 3)
        self.assertIn("--interactive requires a TTY", err)

    def test_verify_cli_folder_and_zip(self):
        rc, out, _ = run_cli(["verify", str(self.export_dir), "--json"])
        self.assertEqual(rc, 0, out)
        v = json.loads(out)
        self.assertTrue(v["ok"])
        self.assertEqual(v["stats"]["assetsVerified"], 14)
        self.assertEqual(v["stats"]["assetsChecked"], 18)
        rc, out, _ = run_cli(["verify", str(self.zip_path), "--json"])
        self.assertEqual(rc, 0, out)
        vz = json.loads(out)
        self.assertTrue(vz["ok"])
        self.assertGreater(vz["stats"]["zipEntries"], 15)
        # English-only product: --locale is no longer a CLI option.
        rc, out, err = run_cli(["verify", str(self.export_dir), "--locale", "fa"])
        self.assertEqual(rc, 3)

    def test_verify_cli_detects_tampering(self):
        with tempfile.TemporaryDirectory() as td:
            copy = Path(td) / "tampered"
            shutil.copytree(self.export_dir, copy)
            target = copy / "files" / "uploaded" / "report.pdf"
            target.write_bytes(target.read_bytes() + b"X")
            rc, out, _ = run_cli(["verify", str(copy), "--json"])
            self.assertEqual(rc, 2)
            v = json.loads(out)
            self.assertFalse(v["ok"])
            codes = {e["code"] for e in v["errors"]}
            self.assertIn("checksum_mismatch", codes)
            self.assertIn("asset_size_mismatch", codes)

    def test_verify_cli_missing_target_is_not_ok(self):
        rc, out, _ = run_cli(["verify", str(Path(self.tmp.name) / "does-not-exist"), "--json"])
        self.assertEqual(rc, 2)
        v = json.loads(out)
        self.assertFalse(v["ok"])
        self.assertTrue(v["errors"])


if __name__ == "__main__":
    unittest.main()
