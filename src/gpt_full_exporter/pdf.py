"""Optional local PDF rendering from the generated offline HTML (no external services)."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from .config import ExportConfig

logger = logging.getLogger("gpt_full_exporter.pdf")


def generate_pdf(html_path: Path, pdf_path: Path, config: ExportConfig) -> dict[str, Any]:
    """Render offline HTML to PDF using a locally installed browser via Playwright.

    Returns {"ok": bool, "engine": str|None, "errorCode": str|None, "error": str|None, "bytes": int|None}
    PDF output is optional and never blocks the rest of an export.
    """
    html_path = Path(html_path)
    pdf_path = Path(pdf_path)
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        return {"ok": False, "engine": None, "errorCode": "pdf_engine_unavailable", "error": f"Playwright is not installed ({type(exc).__name__})", "bytes": None}
    last_err: Optional[str] = None
    try:
        with sync_playwright() as p:
            browser = None
            engine = None
            channels = [config.pdf_engine] if config.pdf_engine else ["msedge", "chrome", None]
            for channel in channels:
                if channel is None or channel == "chromium":
                    kwargs: dict[str, Any] = {"headless": True, "args": ["--no-sandbox"]}
                    engine = "chromium"
                else:
                    kwargs = {"headless": True, "args": ["--no-sandbox"], "channel": channel}
                    engine = channel
                if config.proxy:
                    kwargs["proxy"] = {"server": config.proxy.replace("socks5h://", "socks5://")}
                try:
                    browser = p.chromium.launch(**kwargs)
                    break
                except Exception as exc:
                    last_err = f"{engine}: {type(exc).__name__}"
                    browser = None
                    continue
            if browser is None:
                return {"ok": False, "engine": None, "errorCode": "pdf_engine_unavailable", "error": f"No browser available for PDF rendering ({last_err})", "bytes": None}
            try:
                context = browser.new_context(locale="en-US")
                page = context.new_page()
                # Block any network request: PDF must be reproducible fully offline.
                def _route(route):
                    url = route.request.url
                    if url.startswith(("file:", "data:", "about:")):
                        route.continue_()
                    else:
                        route.abort()
                page.route("**/*", _route)
                page.goto(html_path.resolve().as_uri(), wait_until="load", timeout=int(config.timeout * 1000))
                page.pdf(path=str(pdf_path), format="A4", print_background=True, margin={"top": "12mm", "bottom": "12mm", "left": "10mm", "right": "10mm"})
                data = pdf_path.read_bytes()[:8] if pdf_path.exists() else b""
                if not pdf_path.exists() or not data.startswith(b"%PDF-") or pdf_path.stat().st_size < 500:
                    return {"ok": False, "engine": engine, "errorCode": "pdf_engine_unavailable", "error": "Generated file is not a valid PDF", "bytes": None}
                return {"ok": True, "engine": engine, "errorCode": None, "error": None, "bytes": pdf_path.stat().st_size}
            finally:
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return {"ok": False, "engine": None, "errorCode": "pdf_engine_unavailable", "error": f"{type(exc).__name__}: {exc}", "bytes": None}
