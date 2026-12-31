"""Optional Playwright browser adapter (fallback only).

The primary acquisition path uses the public share JSON endpoint and the
public HTML snapshot. This adapter is used only when both fail. It opens the
share as a normal guest in an isolated browser context, never reuses a user's
profile/cookies and only performs normal page loads / same-origin public GETs.
"""
from __future__ import annotations

import json
import logging
import threading
from typing import Any, Optional
from urllib.parse import urlsplit

from .config import ExportConfig
from .errors import ERR_BROWSER_UNAVAILABLE, SourceUnavailableError

logger = logging.getLogger("gpt_full_exporter.browser")


def browser_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
        return True
    except Exception:
        return False


def _dom_to_minimal_conversation(share_id: str, title: str, messages: list[dict[str, str]]) -> dict[str, Any]:
    """Build a minimal mapping-compatible conversation from DOM text (limited fallback)."""
    mapping: dict[str, Any] = {
        "dom-root": {"id": "dom-root", "parent": None, "children": [], "message": None}
    }
    parent = "dom-root"
    mapping["dom-root"]["children"].append("dom-node-0")
    for i, item in enumerate(messages):
        nid = f"dom-node-{i:04d}"
        role = item.get("role") or "assistant"
        text = item.get("text") or ""
        parent_next = f"dom-node-{i + 1:04d}" if i + 1 < len(messages) else None
        mapping[nid] = {
            "id": nid,
            "parent": parent,
            "children": [parent_next] if parent_next else [],
            "message": {
                "id": f"dom-message-{i:04d}",
                "author": {"role": role, "name": None},
                "create_time": None,
                "update_time": None,
                "content": {"content_type": "text", "parts": [text]},
                "metadata": {},
                "recipient": "all",
            },
        }
        parent = nid
    mapping["dom-node-0"]["parent"] = "dom-root"
    return {
        "title": title,
        "conversation_id": share_id,
        "current_node": parent,
        "mapping": mapping,
        "_gfe_dom_fallback": True,
    }


def fetch_with_browser(share_url: str, share_id: str, config: ExportConfig, cancel_event: Optional[threading.Event] = None) -> dict[str, Any]:
    """Try to load the share in a guest browser context.

    Returns {"raw": dict, "page_html": str|None, "method": "browser_state"|"dom_fallback"}.
    Raises SourceUnavailableError on failure.
    """
    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:
        raise SourceUnavailableError(ERR_BROWSER_UNAVAILABLE, "Playwright is not installed; browser fallback unavailable", retryable=False) from exc
    if cancel_event is not None and cancel_event.is_set():
        raise SourceUnavailableError("cancelled", "Cancelled", retryable=False)
    launch_args = ["--no-sandbox"]
    proxy = None
    if config.proxy:
        proxy = {"server": config.proxy.replace("socks5h://", "socks5://")}
    last_error: Optional[Exception] = None
    with sync_playwright() as p:
        browser = None
        for channel in ("msedge", "chrome", None):
            try:
                kwargs: dict[str, Any] = {"headless": True, "args": launch_args}
                if channel:
                    kwargs["channel"] = channel
                if proxy:
                    kwargs["proxy"] = proxy
                browser = p.chromium.launch(**kwargs)
                break
            except Exception as exc:
                last_error = exc
                continue
        if browser is None:
            raise SourceUnavailableError(ERR_BROWSER_UNAVAILABLE, f"No Chromium-based browser available for fallback: {type(last_error).__name__ if last_error else 'unknown'}", retryable=False)
        try:
            ctx = browser.new_context(locale="en-US", viewport={"width": 1400, "height": 1000}, user_agent=config.user_agent)
            page = ctx.new_page()
            page.goto(share_url, wait_until="domcontentloaded", timeout=int(config.timeout * 1000))
            page.wait_for_timeout(4000)
            html = page.content()
            # 1) same-origin public share JSON fetch from the guest page context
            try:
                payload = page.evaluate(
                    """async (sid) => {
                        try {
                            const r = await fetch('/backend-api/share/' + encodeURIComponent(sid), {credentials: 'include', headers: {Accept: 'application/json'}});
                            if (!r.ok) return null;
                            const j = await r.json();
                            return j && j.mapping ? j : null;
                        } catch (e) { return null; }
                    }""",
                    share_id,
                )
                if isinstance(payload, dict) and isinstance(payload.get("mapping"), dict):
                    return {"raw": payload, "page_html": html, "method": "browser_state", "rawExactServerBytes": False}
            except Exception:
                pass
            # 2) DOM fallback: collect visible message blocks in document order (limited).
            try:
                title = page.title() or share_id
                items = page.evaluate(
                    """() => {
                        const out = [];
                        const selectors = ['[data-message-author-role]', 'article', '[data-testid^="conversation-turn"]'];
                        const seen = new Set();
                        for (const sel of selectors) {
                            for (const el of document.querySelectorAll(sel)) {
                                if (seen.has(el)) continue;
                                const text = (el.innerText || '').trim();
                                if (!text) continue;
                                seen.add(el);
                                let role = el.getAttribute('data-message-author-role');
                                if (!role) {
                                    const low = text.toLowerCase();
                                    role = (low.startsWith('you said') || low.startsWith('user')) ? 'user' : 'assistant';
                                }
                                out.push({role, text});
                            }
                            if (out.length) break;
                        }
                        return out;
                    }"""
                )
                if isinstance(items, list) and items:
                    raw = _dom_to_minimal_conversation(share_id, title, items)
                    return {"raw": raw, "page_html": html, "method": "dom_fallback", "rawExactServerBytes": False}
            except Exception:
                pass
            raise SourceUnavailableError("browser_fallback_failed", "Browser loaded the share but exposed no usable conversation data", retryable=True)
        finally:
            try:
                browser.close()
            except Exception:
                pass
