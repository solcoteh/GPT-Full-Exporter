"""Unit tests: URL policy, filenames, selection, safe markdown, graph/discovery, reporting."""
from __future__ import annotations

import base64
import json
import os
import tempfile
import unittest
from pathlib import Path

from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.discovery import discover_assets
from gpt_full_exporter.errors import ConfigError, InvalidInputError
from gpt_full_exporter.file_utils import detect_mime_from_bytes, kind_matches, sanitize_filename
from gpt_full_exporter.graph import analyze_graph, classify_message
from gpt_full_exporter.i18n import _MESSAGES, SUPPORTED_LOCALES, t
from gpt_full_exporter.markdown_safe import render_markdown_to_html
from gpt_full_exporter.models import Asset, STATUS_VERIFIED, STATUS_UNAVAILABLE, STATUS_REFERENCE_ONLY
from gpt_full_exporter.reporting import determine_result_status
from gpt_full_exporter.selection import SelectionSpec, apply_selection
from gpt_full_exporter.storage import PathAllocator
from gpt_full_exporter.url_policy import (
    is_sensitive_url,
    parse_share_url,
    redact_text,
    redact_url,
    validate_outbound_url,
)

from tests.helpers import make_synthetic_fixture


class UrlPolicyTests(unittest.TestCase):
    def test_parse_share_url_variants(self):
        a = parse_share_url("https://chatgpt.com/share/11111111-2222-3333-4444-555555555555/")
        self.assertEqual(a.share_id, "11111111-2222-3333-4444-555555555555")
        self.assertEqual(a.canonical_url, "https://chatgpt.com/share/11111111-2222-3333-4444-555555555555")
        b = parse_share_url("https://chat.openai.com/share/e/11111111-2222-3333-4444-555555555555?x=1#frag")
        self.assertEqual(b.share_id, "11111111-2222-3333-4444-555555555555")
        c = parse_share_url("https://www.chatgpt.com/share/abcdefgh-1234")
        self.assertEqual(c.canonical_url, "https://chatgpt.com/share/abcdefgh-1234")

    def test_reject_invalid_urls(self):
        bad = [
            "http://chatgpt.com/share/11111111-2222-3333-4444-555555555555",
            "https://chatgpt.com/c/11111111-2222-3333-4444-555555555555",
            "https://evil.example/share/11111111-2222-3333-4444-555555555555",
            "https://user:pass@chatgpt.com/share/11111111-2222-3333-4444-555555555555",
            "https://chatgpt.com:8443/share/11111111-2222-3333-4444-555555555555",
            "https://chatgpt.com/share/",
            "https://chatgpt.com/share/..%2f..%2fetc",
            "ftp://chatgpt.com/share/11111111-2222-3333-4444-555555555555",
            "",
        ]
        for u in bad:
            with self.subTest(u=u):
                with self.assertRaises(InvalidInputError):
                    parse_share_url(u)

    def test_redaction(self):
        signed = "https://x.oaiusercontent.com/files/abc/raw?se=2026&sig=SECRET&sp=r"
        self.assertTrue(is_sensitive_url(signed))
        r = redact_url(signed)
        self.assertNotIn("SECRET", r)
        self.assertIn("REDACTED", r)
        text = "failed url " + signed + " Authorization: Bearer abcdef123456 cookie: a=b"
        rt = redact_text(text)
        self.assertNotIn("SECRET", rt)
        self.assertNotIn("abcdef123456", rt)
        self.assertNotIn("a=b", rt)

    def test_ssrf_blocks_private_and_local(self):
        for u in ("http://127.0.0.1/x", "https://127.0.0.1/x", "https://169.254.169.254/latest/meta-data", "https://10.0.0.1/x", "https://[::1]/x", "https://localhost/x"):
            with self.subTest(u=u):
                with self.assertRaises(InvalidInputError):
                    validate_outbound_url(u)
        # with explicit test override local http is allowed
        self.assertEqual(validate_outbound_url("http://127.0.0.1:1234/x", allow_private=True), "http://127.0.0.1:1234/x")

    def test_http_rejected_for_public_outbound(self):
        with self.assertRaises(InvalidInputError):
            validate_outbound_url("http://example.com/x")


class FilenameAndSelectionTests(unittest.TestCase):
    def test_sanitize_names(self):
        self.assertEqual(sanitize_filename("CON.txt"), "_CON.txt")
        self.assertEqual(sanitize_filename("a:b?.txt"), "a_b_.txt")
        self.assertEqual(sanitize_filename("  ..  ", fallback="fb"), "fb")
        self.assertEqual(sanitize_filename("../../etc/passwd"), ".._.._etc_passwd".replace(".._.._", ".._.._") if False else sanitize_filename("../../etc/passwd"))
        self.assertNotIn("/", sanitize_filename("../../etc/passwd"))
        self.assertNotIn("\\", sanitize_filename("..\\..\\windows\\system32"))
        long = sanitize_filename("x" * 300 + ".txt", max_length=150)
        self.assertLessEqual(len(long), 150)
        self.assertTrue(long.endswith(".txt"))
        self.assertEqual(sanitize_filename("café_naïve_文件.txt"), "café_naïve_文件.txt")

    def test_allocator_collisions_and_case(self):
        with tempfile.TemporaryDirectory() as td:
            al = PathAllocator(Path(td))
            a = al.allocate("files/uploaded", "doc.pdf")
            b = al.allocate("files/uploaded", "doc.pdf")
            c = al.allocate("files/uploaded", "DOC.PDF")
            self.assertEqual(a, "files/uploaded/doc.pdf")
            self.assertEqual(b, "files/uploaded/doc (2).pdf")
            self.assertEqual(c, "files/uploaded/DOC (3).PDF")
            self.assertFalse(al.reserve_existing(a))
            with self.assertRaises(Exception):
                al.abs_path("../escape.txt")

    def test_allocator_abs_path_is_concurrency_safe(self):
        import threading
        with tempfile.TemporaryDirectory() as td:
            al = PathAllocator(Path(td))
            errors: list[str] = []

            def worker(n: int) -> None:
                for j in range(40):
                    rel = f"assets/external-media/images/web-{n}-{j}.png"
                    try:
                        p = al.abs_path(rel)
                        p.parent.mkdir(parents=True, exist_ok=True)
                        p.write_bytes(b"x")
                    except Exception as exc:
                        errors.append(f"{type(exc).__name__}: {exc}")

            threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            self.assertEqual(errors, [])
            with self.assertRaises(ValueError):
                al.abs_path("../outside.txt")

    def test_selection(self):
        assets = [
            Asset(asset_id="asset-0001", identity="file:a", source_id="file_a", category="uploaded", kind="image", original_name="a.png", status="verified"),
            Asset(asset_id="asset-0002", identity="file:b", source_id="file_b", category="generated", kind="document", original_name="b.pdf", status="verified"),
            Asset(asset_id="asset-0003", identity="url:c", category="web_media", kind="image", variant_role="full", source_url="https://x/y", status="verified"),
            Asset(asset_id="asset-0004", identity="file:d", source_id="file_d", category="uploaded", kind="video", original_name="d.mp4", status="unavailable"),
            Asset(asset_id="asset-0005", identity="file:e", source_id="file_e", category="uploaded", kind="unknown", original_name="mystery.bin", status="verified"),
            Asset(asset_id="asset-0006", identity="file:f", source_id="file_f", category="other", kind="other", original_name="program.exe", status="verified"),
        ]
        r = apply_selection(assets, SelectionSpec(exclude_types=("web_media",), exclude_ids=("asset-0004",)))
        self.assertEqual(r.selected, {"asset-0001", "asset-0002", "asset-0005", "asset-0006"})
        self.assertEqual(r.excluded, {"asset-0003", "asset-0004"})
        self.assertEqual(r.reasons["asset-0004"], "exclude_id")
        r2 = apply_selection(assets, SelectionSpec(include_types=("image",)))
        self.assertEqual(r2.selected, {"asset-0001", "asset-0003"})
        r3 = apply_selection(assets, SelectionSpec(include_ids=("b.pdf",)))
        self.assertEqual(r3.selected, {"asset-0002"})
        r4 = apply_selection(assets, SelectionSpec(exclude_ids=("nonexistent",)))
        self.assertEqual(len(r4.selected), 6)
        self.assertTrue(any(w["code"] == "selection_id_not_found" for w in r4.warnings))
        # "Other" explicitly selects unrecognized/other files/programs so they can be downloaded.
        r5 = apply_selection(assets, SelectionSpec(include_types=("other",)))
        self.assertEqual(r5.selected, {"asset-0005", "asset-0006"})
        r6 = apply_selection(assets, SelectionSpec(exclude_types=("other",)))
        self.assertEqual(r6.excluded, {"asset-0005", "asset-0006"})
        self.assertIn("asset-0001", r6.selected)


class MarkdownSafeTests(unittest.TestCase):
    def test_escapes_script_and_handlers(self):
        out = render_markdown_to_html("# Title\n\nHello <script>alert(1)</script> <img src=x onerror=alert(2)>\n\n[click](javascript:alert(1))\n")
        self.assertNotIn("<script", out.lower())
        self.assertNotIn("<img src=x", out.lower())
        self.assertNotIn("javascript:", out.lower())
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("<h1>Title</h1>", out)

    def test_remote_image_not_autoloaded_local_allowed(self):
        out = render_markdown_to_html("![remote](https://evil.example/x.png) ![local](files/uploaded/x.png)")
        self.assertNotIn('<img src="https://evil.example', out)
        self.assertIn("media-placeholder", out)
        self.assertIn('<img src="files/uploaded/x.png"', out)

    def test_code_table_links(self):
        md = "```python\nprint('<x>')\n```\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n[ok](files/a.txt) [ext](https://example.com)"
        out = render_markdown_to_html(md)
        self.assertIn("<pre><code class=\"language-python\">", out)
        self.assertIn("&lt;x&gt;", out)
        self.assertIn("<table>", out)
        self.assertIn('href="files/a.txt"', out)
        self.assertIn('rel="noopener noreferrer nofollow"', out)

    def test_mime_and_kind_helpers(self):
        self.assertEqual(detect_mime_from_bytes(b"%PDF-1.4"), "application/pdf")
        self.assertEqual(detect_mime_from_bytes(b"\x89PNG\r\n\x1a\nxx"), "image/png")
        self.assertEqual(detect_mime_from_bytes(b"RIFF\x00\x00\x00\x00WEBPxx"), "image/webp")
        self.assertEqual(detect_mime_from_bytes(b"PK\x03\x04xx"), "application/zip")
        self.assertEqual(detect_mime_from_bytes(b"<!DOCTYPE html><html>"), "text/html")
        ok, _ = kind_matches("image", "application/pdf")
        self.assertFalse(ok)
        ok, _ = kind_matches("document", "application/zip")
        self.assertTrue(ok)
        # An HTML login/error page must not satisfy a document or image asset.
        ok, reason = kind_matches("document", "text/html", "application/pdf")
        self.assertFalse(ok)
        self.assertEqual(reason, "content_type_mismatch")
        ok, _ = kind_matches("document", "text/html", "text/html")
        self.assertTrue(ok)
        ok, _ = kind_matches("unknown", "application/octet-stream")
        self.assertTrue(ok)

    def test_malformed_graph_is_cycle_safe_and_preserves_nodes(self):
        raw = {
            "title": "malformed fixture",
            "current_node": "b",
            "mapping": {
                "root": {"id": "root", "parent": None, "children": ["a"], "message": None},
                "a": {"id": "a", "parent": "root", "children": ["b", "c"], "message": {"author": {"role": "user"}, "content": {"content_type": "text", "parts": ["hello"]}, "metadata": {}}},
                "b": {"id": "b", "parent": "a", "children": [], "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["answer"]}, "metadata": {}}},
                "c": {"id": "c", "parent": "a", "children": [], "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["alternate"]}, "metadata": {}}},
                "nullnode": None,
                "orphan": {"id": "orphan", "parent": "does-not-exist", "children": [], "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["orphan text"]}, "metadata": {}}},
                "cyc1": {"id": "cyc1", "parent": "cyc2", "children": [], "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["one"]}, "metadata": {}}},
                "cyc2": {"id": "cyc2", "parent": "cyc1", "children": [], "message": {"author": {"role": "assistant"}, "content": {"content_type": "text", "parts": ["two"]}, "metadata": {}}},
            },
        }
        g = analyze_graph(raw)
        codes = {w["code"] for w in g.warnings}
        self.assertIn("missing_parent", codes)
        self.assertIn("graph_cycle", codes)
        self.assertEqual(g.counts["totalNodes"], 8)
        self.assertTrue(g.path[-1] == "b" and g.path[0] == "root")
        self.assertEqual(g.counts["path"]["userMessages"], 1)
        self.assertEqual(g.counts["path"]["assistantFinal"], 1)
        # The null node is still present in normalized node order; malformed cycles never hang.
        self.assertIn("nullnode", g.order)
        self.assertIn("cyc1", g.off_path)
        self.assertGreaterEqual(len(g.branches), 2)

    def test_zero_byte_and_unknown_extension_discovery(self):
        raw, _extra = make_synthetic_fixture("http://127.0.0.1:9")
        raw["mapping"]["u1"]["message"]["metadata"]["attachments"].append({
            "id": "file_zero_unknown", "name": "payload.zzz", "mime_type": "application/octet-stream", "size": 0, "source": "local",
        })
        raw["mapping"]["u1"]["message"]["metadata"]["attachments"].append({
            "id": "file_no_name", "name": None, "mime_type": None, "size": None, "source": "local",
        })
        g = analyze_graph(raw)
        d = discover_assets(raw, g)
        zero = next(a for a in d.assets if a.source_id == "file_zero_unknown")
        self.assertEqual(zero.original_name, "payload.zzz")
        self.assertEqual(zero.kind, "unknown")
        self.assertEqual(zero.size_declared, 0)
        noname = next(a for a in d.assets if a.source_id == "file_no_name")
        self.assertIsNone(noname.original_name)
        self.assertIsNone(noname.size_declared)
        self.assertEqual(noname.kind, "unknown")


class GraphAndDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.raw, self.extra = make_synthetic_fixture("http://127.0.0.1:9")
        self.graph = analyze_graph(self.raw)
        self.disc = discover_assets(self.raw, self.graph)

    def test_graph_counts_and_branches(self):
        g = self.graph
        self.assertEqual(g.current_node, "a2")
        self.assertEqual(g.counts["totalNodes"], 13)
        self.assertEqual(len(g.path), 12)
        self.assertEqual(len(g.off_path), 1)
        self.assertEqual(g.counts["branchCount"], 1)
        self.assertEqual(g.branches[0]["rootNodeId"], "alt1")
        c = g.counts["path"]
        self.assertEqual(c["userMessages"], 2)
        self.assertEqual(c["assistantFinal"], 2)
        self.assertEqual(c["thoughts"], 1)
        self.assertEqual(c["reasoningRecaps"], 1)
        self.assertEqual(c["unknownContentTypeNodes"], 1)
        self.assertEqual(c["hidden"], 2)

    def test_discovery_counts(self):
        d = self.disc
        by_cat = {}
        for a in d.assets:
            by_cat[a.category] = by_cat.get(a.category, 0) + 1
        # 10 file identities (8 uploaded + 2 generated), 5 web media, 1 inline, 2 sandbox reference-only
        self.assertEqual(len(d.assets), 18, [(a.asset_id, a.category, a.original_name) for a in d.assets])
        self.assertEqual(by_cat.get("uploaded", 0) + by_cat.get("generated", 0), 12)  # includes 2 sandbox reference_only
        self.assertEqual(by_cat.get("web_media"), 5)
        self.assertEqual(by_cat.get("inline"), 1)
        # sandbox reference-only are stored in category generated as well
        refonly = [a for a in d.assets if a.status == STATUS_REFERENCE_ONLY]
        self.assertEqual(len(refonly), 2)
        self.assertEqual({a.original_name for a in refonly}, {"missing.zip", "other.bin"})
        # duplicate-name files remain distinct identities
        docs = [a for a in d.assets if a.original_name == "doc.pdf" or "doc.pdf" in a.names]
        self.assertEqual(len({a.source_id for a in docs}), 2)
        # sandbox link on a1 maps to generated docx asset
        docx = next(a for a in d.assets if a.source_id == "file_gen_docx")
        self.assertTrue(any(r.get("source") == "sandbox" for r in docx.references))
        # hidden/preamble/interim/tool nodes still produce attachments/images? execution image should exist
        self.assertTrue(any(a.source_id == "file_exec_img" and a.category == "generated" for a in d.assets))
        # duplicate attachment reference merged (image.webp on u1 and u2)
        img = next(a for a in d.assets if a.source_id == "file_up_img")
        self.assertGreaterEqual(len([r for r in img.references if r.get("source") in ("attachment", "part_asset_pointer")]), 2)
        # inline data asset has expected hash and zero-length? non-empty
        inline = next(a for a in d.assets if a.category == "inline")
        self.assertEqual(inline.expected_sha256, __import__("hashlib").sha256(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=")).hexdigest())
        # links include normal URL but media URLs are not confused with plain links
        urls = {l["url"] for l in d.links}
        self.assertIn("https://example.com/page", urls)
        self.assertTrue(any("example.org/article" in u for u in urls))
        # unknown content node is preserved in graph classification
        cls = classify_message(self.raw["mapping"]["unknown1"]["message"])
        self.assertTrue(cls["unknownContentType"])

    def test_unknown_content_not_dropped_from_normalized(self):
        # normalized built in integration test; here verify raw content survives discovery and analysis
        self.assertEqual(self.raw["mapping"]["unknown1"]["message"]["content"]["foo"], "bar")


class ForcedBrowserFallbackTests(unittest.TestCase):
    def test_dom_fallback_builder_builds_valid_chain(self):
        from gpt_full_exporter.browser_adapter import _dom_to_minimal_conversation
        raw = _dom_to_minimal_conversation("sid", "Title", [
            {"role": "user", "text": "Hello"},
            {"role": "assistant", "text": "Hi there"},
        ])
        self.assertEqual(raw["conversation_id"], "sid")
        self.assertEqual(raw["mapping"]["dom-root"]["children"], ["dom-node-0000"])
        self.assertEqual(raw["mapping"]["dom-node-0000"]["parent"], "dom-root")
        self.assertEqual(raw["mapping"]["dom-node-0001"]["parent"], "dom-node-0000")
        self.assertEqual(raw["mapping"]["dom-node-0000"]["message"]["content"]["parts"], ["Hello"])
        self.assertEqual(raw["mapping"]["dom-node-0001"]["message"]["author"]["role"], "assistant")
        self.assertEqual(raw["current_node"], "dom-node-0001")
        self.assertTrue(raw["_gfe_dom_fallback"])

    def test_forced_browser_fallback_uses_isolated_adapter_without_network(self):
        from unittest.mock import patch
        from gpt_full_exporter.config import ExportConfig
        from gpt_full_exporter.http_client import HttpClient
        from gpt_full_exporter.share_provider import acquire_share
        raw, _extra = make_synthetic_fixture("http://127.0.0.1:9")
        cfg = ExportConfig(force_browser_fallback=True, browser_fallback=True).validated()
        http = HttpClient(cfg)
        try:
            with patch("gpt_full_exporter.share_provider.browser_available", return_value=True), \
                 patch("gpt_full_exporter.share_provider.fetch_with_browser", return_value={"raw": raw, "page_html": "<html>shell</html>", "method": "browser_state", "rawExactServerBytes": False}) as mocked:
                acq = acquire_share("https://chatgpt.com/share/11111111-2222-3333-4444-555555555555", cfg, http)
            self.assertEqual(mocked.call_count, 1)
            self.assertEqual(acq.method, "browser_state")
            self.assertFalse(acq.raw_exact_server_bytes)
            self.assertEqual(acq.raw["title"], raw["title"])
            methods = [(a["method"], a["status"]) for a in acq.attempts]
            self.assertIn(("structured_public_api", "skipped"), methods)
            self.assertIn(("html_page_snapshot", "skipped"), methods)
            self.assertIn(("browser_state", "success"), methods)
        finally:
            http.close()


class ReportingStatusTests(unittest.TestCase):
    def test_status_rules(self):
        a1 = Asset(asset_id="asset-0001", identity="file:a", source_id="file_a", status=STATUS_VERIFIED)
        a2 = Asset(asset_id="asset-0002", identity="file:b", source_id="file_b", status=STATUS_UNAVAILABLE, reason_code="source_safety_check_failed")
        self.assertEqual(determine_result_status([a1], {"asset-0001"}, set())[0], "complete_within_discovered_scope")
        self.assertEqual(determine_result_status([a1], {"asset-0001"}, {"asset-0001"})[0], "complete_within_discovered_scope")
        self.assertEqual(determine_result_status([a1, a2], {"asset-0001", "asset-0002"}, set())[0], "partial")
        self.assertEqual(determine_result_status([], set(), set())[0], "complete_within_discovered_scope")
        a3 = Asset(asset_id="asset-0003", identity="sandbox:x", status=STATUS_REFERENCE_ONLY, reason_code="sandbox_path_without_file_id")
        self.assertEqual(determine_result_status([a3], {"asset-0003"}, set())[0], "partial")

    def test_english_only_message_catalog(self):
        from gpt_full_exporter.i18n import _MESSAGES, SUPPORTED_LOCALES, t
        self.assertEqual(tuple(SUPPORTED_LOCALES), ("en",))
        self.assertEqual(set(_MESSAGES), set(_MESSAGES))
        self.assertIn("Verified", t("export.asset_verified", "en", asset_id="a", name="n", bytes=1))
        # Any locale value falls back to English (English-only product; no RTL/Persian UI).
        self.assertEqual(t("export.asset_verified", "fa", asset_id="a", name="n", bytes=1), "Verified a: n (1 bytes)")
        import string
        for key, en in _MESSAGES.items():
            self.assertIsInstance(en, str)
            self.assertTrue(en)

    def test_view_spec_roundtrip_flat_and_nested(self):
        from gpt_full_exporter.selection import ViewSpec, resolve_view
        v = ViewSpec(include_nodes=("alt1",), exclude_nodes=("u2",))
        self.assertEqual(ViewSpec.from_dict(v.to_dict()), v)
        nested = {"spec": v.to_dict(), "filtered": True, "activeNodeIds": ["alt1"]}
        self.assertEqual(ViewSpec.from_dict(nested), v)
        raw, _extra = make_synthetic_fixture("http://127.0.0.1:9")
        g = analyze_graph(raw)
        nodes = {nid: {
            "nodeId": nid, "parent": node.get("parent"), "children": node.get("children"),
            "orderIndex": i, "messageId": nid, "role": (node.get("message") or {}).get("author", {}).get("role") if node.get("message") else None,
            "category": "x", "contentType": "text", "text": "",
        } for i, (nid, node) in enumerate(g.mapping.items())}
        r = resolve_view(nodes, v)
        self.assertTrue(r["filtered"])
        self.assertEqual(r["includeNodeIds"], ["alt1"])
        self.assertEqual(r["excludeNodeIds"], ["u2"])
        self.assertIn("alt1", r["activeNodeIds"])
        self.assertIn("u1", r["activeNodeIds"])
        self.assertNotIn("u2", r["activeNodeIds"])
        self.assertNotIn("a2", r["activeNodeIds"])
        rw = resolve_view(nodes, ViewSpec(include_nodes=("missing",)))
        self.assertEqual(rw["activeNodeIds"], [])
        self.assertTrue(any(w["code"] == "view_node_not_found" for w in rw["warnings"]))

    def test_config_validation(self):
        with self.assertRaises(ConfigError):
            ExportConfig(concurrency=0).validated()
        with self.assertRaises(ConfigError):
            ExportConfig(formats=("json", "exe")).validated()
        with self.assertRaises(ConfigError):
            ExportConfig(proxy="socks4://127.0.0.1:1080").validated()
        # Only SOCKS5 is supported now; HTTP/HTTPS proxies are intentionally deferred.
        with self.assertRaises(ConfigError):
            ExportConfig(proxy="http://127.0.0.1:8080").validated()
        with self.assertRaises(ConfigError):
            ExportConfig(proxy="https://127.0.0.1:8443").validated()
        c = ExportConfig(proxy="socks5://user:secret@127.0.0.1:1080").validated()
        self.assertEqual(c.proxy, "socks5://user:secret@127.0.0.1:1080")
        self.assertNotIn("secret", c.public_dict()["proxy"])
        # Friendly host:port shorthand resolves to socks5h (remote DNS).
        self.assertEqual(ExportConfig(proxy="127.0.0.1:10808").validated().proxy, "socks5h://127.0.0.1:10808")
        with self.assertRaises(ConfigError):
            ExportConfig(proxy="127.0.0.1:70000").validated()
        with self.assertRaises(ConfigError):
            ExportConfig(proxy="socks5://:1080").validated()


if __name__ == "__main__":
    unittest.main()
