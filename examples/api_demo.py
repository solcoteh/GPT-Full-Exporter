#!/usr/bin/env python3
"""Runnable Core API example against a real public Share URL (no CLI imports).

Usage:
  python examples/api_demo.py "https://chatgpt.com/share/<share-id>" --output ./exports [--proxy socks5h://127.0.0.1:10808]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Allow running from a source checkout without installation.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.events import EventEmitter
from gpt_full_exporter.pipeline import export_share, result_for_cli, scan_share, scan_to_json
from gpt_full_exporter.verification import verify_archive


def main() -> int:
    ap = argparse.ArgumentParser(description="GPT-Full-Exporter Core API demo")
    ap.add_argument("share_url")
    ap.add_argument("--output", default="./exports")
    ap.add_argument("--name", default="api-demo")
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--formats", default="json,md,html,txt,zip")
    args = ap.parse_args()

    config = ExportConfig(
        output_root=Path(args.output),
        archive_name=args.name,
        formats=tuple(x.strip() for x in args.formats.split(",") if x.strip()),
        proxy=args.proxy,
        timeout=60.0,
    ).validated()

    # 1) Scan only: no asset bodies are downloaded.
    outcome = scan_share(args.share_url, config)
    try:
        inventory = scan_to_json(outcome)
    finally:
        outcome.http.close()
    print(json.dumps({
        "step": "scan",
        "title": inventory["source"]["title"],
        "assets": inventory["discovery"]["assets"],
        "rawBytes": inventory["acquisition"]["rawBytes"],
    }, ensure_ascii=False, indent=2))

    # 2) Full export; progress events are delivered to a callback (console-free contract).
    run_id = "api-demo"
    emitter = EventEmitter(run_id, callback=lambda ev: None)
    result = export_share(args.share_url, config, emitter=emitter, emit=True)
    cli_safe = result_for_cli(result)
    print(json.dumps({
        "step": "export",
        "status": cli_safe["status"],
        "counts": cli_safe["counts"],
        "exportDir": cli_safe["exportDir"],
        "zipPath": cli_safe.get("zipPath"),
        "eventsSeen": len(emitter.snapshot()),
    }, ensure_ascii=False, indent=2))

    # 3) Independent offline verification of folder and ZIP.
    folder_verification = verify_archive(result["exportDir"])
    zip_verification = verify_archive(result["zipPath"]) if result.get("zipPath") else None
    print(json.dumps({
        "step": "verify",
        "folderOk": folder_verification["ok"],
        "zipOk": zip_verification["ok"] if zip_verification else None,
    }, ensure_ascii=False, indent=2))
    return int(result.get("exitCode", 0))


if __name__ == "__main__":
    raise SystemExit(main())
