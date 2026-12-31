"""PyInstaller entry point for the CLI executable."""
from __future__ import annotations

import sys

from gpt_full_exporter.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
