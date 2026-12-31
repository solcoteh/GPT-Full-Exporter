#!/usr/bin/env python3
"""Offline, no-network Core API demo using the synthetic local fixture.

Run from anywhere:
  python examples/offline_synthetic_demo.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.pipeline import export_share, result_for_cli, scan_share, scan_to_json
from gpt_full_exporter.verification import verify_archive
from tests.helpers import MockServer

SID = "11111111-2222-3333-4444-555555555555"
URL = f"https://chatgpt.com/share/{SID}"


def main() -> int:
    with MockServer() as server, tempfile.TemporaryDirectory() as tmp:
        server.install_fixture(SID)
        config = ExportConfig(
            output_root=Path(tmp) / "exports",
            archive_name="synthetic-demo",
            formats=("json", "md", "html", "txt", "zip"),
            api_base=server.base_url,
            allow_private_network=True,
            browser_fallback=False,
            concurrency=2,
            retries=1,
            timeout=8.0,
        ).validated()
        outcome = scan_share(URL, config)
        try:
            inventory = scan_to_json(outcome)
        finally:
            outcome.http.close()
        print("scan assets:", inventory["discovery"]["assets"])
        result = export_share(URL, config, emit=False)
        safe = result_for_cli(result)
        print(json.dumps({
            "status": safe["status"],
            "counts": {k: safe["counts"][k] for k in (
                "assetsTotal", "assetsSelected", "assetsVerified", "assetsUnavailable",
                "assetsReferenceOnly", "assetsExcludedByUser",
            )},
        }, ensure_ascii=False, indent=2))
        print("folder verify:", verify_archive(result["exportDir"])["ok"])
        print("zip verify:", verify_archive(result["zipPath"])["ok"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
