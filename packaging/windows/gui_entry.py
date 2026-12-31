"""PyInstaller entry point for the modern desktop GUI executable."""
from __future__ import annotations

import sys

from gpt_full_exporter.gui import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
