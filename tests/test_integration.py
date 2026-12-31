"""Integration tests using a real local HTTP mock server and synthetic share data."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
import zipfile
from dataclasses import replace
from pathlib import Path

from gpt_full_exporter.archive import sha256_file
from gpt_full_exporter.config import ExportConfig
from gpt_full_exporter.content_extract import extract_contents
from gpt_full_exporter.errors import SourceUnavailableError
from gpt_full_exporter.events import EventEmitter
from gpt_full_exporter.http_client import HttpClient
from gpt_full_exporter.models import Asset, STATUS_VERIFIED
from gpt_full_exporter.pipeline import batch_export, export_share, resume_export, scan_share
from gpt_full_exporter.selection import SelectionSpec, ViewSpec
from gpt_full_exporter.verification import verify_archive

from tests.helpers import MockServer, make_synthetic_fixture

SID = "11111111-2222-3333-4444-555555555555"
SHARE_URL = f"https://chatgpt.com/share/{SID}"


class IntegrationBase(unittest.TestCase):
    def setUp(self):
        self.srv = MockServer().start()
        self.raw, self.raw_bytes = self.srv.install_fixture(SID)
        self.tmp = tempfile.TemporaryDirectory()
        self.out_root = Path(self.tmp.name) / "exports"

    def tearDown(self):
        self.srv.stop()
        self.tmp.cleanup()

    def cfg(self, **kw) -> ExportConfig:
        base = dict(
            output_root=self.out_root,
            formats=("json", "md", "html", "txt", "zip"),
            api_base=self.srv.base_url,
            allow_private_network=True,
            browser_fallback=False,
            concurrency=3,
            retries=2,
            timeout=8.0,
            request_delay=0.0,
        )
        base.update(kw)
        return ExportConfig(**base).validated()

    @staticmethod
    def asset_by_source(manifest: dict, fid: str) -> dict:
        m = [a for a in manifest["assets"] if a.get("sourceId") == fid]
        assert len(m) == 1, (fid, [(a["assetId"], a.get("sourceId")) for a in manifest["assets"]])
        return m[0]

    @staticmethod
    def assets_by_name(manifest: dict, name: str) -> list[dict]:
        return [a for a in manifest["assets"] if (a.get("originalName") == name or name in (a.get("names") or []))]


class ScanAndExportTests(IntegrationBase):
    def test_scan_does_not_download_assets(self):
        cfg = self.cfg()
        outcome = scan_share(SHARE_URL, cfg)
        try:
            self.assertEqual(len(outcome.discovery.assets), 18)
            self.assertEqual(self.srv.state.counts["cdn"], 0)
            self.assertEqual(self.srv.state.counts["file_api"], 0)
            self.assertEqual(outcome.acq.method, "structured_public_api")
            self.assertEqual(outcome.acq.raw_bytes, self.raw_bytes)
            self.assertTrue(outcome.acq.raw_exact_server_bytes)
            self.assertEqual(outcome.graph.counts["totalNodes"], 13)
            # raw root should be canonical client-created-root when oai-did is a domain cookie
            self.assertIn("client-created-root", outcome.acq.raw["mapping"])
        finally:
            outcome.http.close()

    def test_full_export_verify_and_contents(self):
        cfg = self.cfg(archive_name="full-test")
        res = export_share(SHARE_URL, cfg)
        self.assertEqual(res["exitCode"], 2)
        self.assertEqual(res["status"], "partial")
        self.assertFalse(res["ok"])
        export_dir = Path(res["exportDir"])
        self.assertEqual(export_dir.name, "full-test")
        self.assertTrue(Path(res["zipPath"]).exists())
        # independent verifier
        v = verify_archive(export_dir)
        self.assertTrue(v["ok"], v["errors"][:5])
        vz = verify_archive(res["zipPath"])
        self.assertTrue(vz["ok"], vz["errors"][:5])
        # counts
        c = res["counts"]
        self.assertEqual(c["assetsTotal"], 18)
        self.assertEqual(c["assetsSelected"], 18)
        self.assertEqual(c["assetsVerified"], 14, [a["assetId"] for a in res["manifest"]["assets"] if a["status"] == "verified"])
        self.assertEqual(c["assetsUnavailable"], 2)
        self.assertEqual(c["assetsReferenceOnly"], 2)
        self.assertEqual(res["formats"].get("json"), "ok")
        self.assertEqual(res["formats"].get("md"), "ok")
        self.assertEqual(res["formats"].get("html"), "ok")
        self.assertEqual(res["formats"].get("txt"), "ok")
        self.assertNotIn("pdf", res["formats"])
        # manifest / assets
        manifest = json.loads((export_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["schemaVersion"], "gpt-full-exporter.manifest.v1")
        self.assertEqual(len(manifest["assets"]), 18)
        for fid in ("file_up_pdf", "file_up_img", "file_up_doc1", "file_up_doc2", "file_up_weird", "file_up_reserved", "file_gen_docx", "file_exec_img"):
            a = self.asset_by_source(manifest, fid)
            self.assertEqual(a["status"], "verified", (fid, a))
            p = export_dir / a["storagePath"]
            self.assertTrue(p.exists(), a["storagePath"])
            self.assertEqual(sha256_file(p), a["sha256"])
            self.assertEqual(p.stat().st_size, a["sizeActual"])
        blocked = self.asset_by_source(manifest, "file_up_blocked")
        self.assertEqual(blocked["status"], "unavailable")
        self.assertEqual(blocked["reasonCode"], "source_safety_check_failed")
        self.assertFalse(blocked.get("storagePath"))
        missing = self.asset_by_source(manifest, "file_up_missing")
        self.assertEqual(missing["status"], "unavailable")
        self.assertEqual(missing["reasonCode"], "file_not_found")
        # duplicate name collisions kept separate and safe
        docs = [a for a in manifest["assets"] if a.get("sourceId") in ("file_up_doc1", "file_up_doc2")]
        self.assertEqual(len({a["storagePath"] for a in docs}), 2)
        self.assertTrue(any("(2)" in a["storagePath"] for a in docs))
        weird = self.asset_by_source(manifest, "file_up_weird")
        self.assertEqual(weird["storagePath"], "files/uploaded/weird_name_.txt")
        reserved = self.asset_by_source(manifest, "file_up_reserved")
        self.assertEqual(reserved["storagePath"], "files/uploaded/_CON.txt")
        # sandbox mapping
        docx = self.asset_by_source(manifest, "file_gen_docx")
        self.assertEqual(docx["storagePath"], "files/generated/proposal.docx")
        self.assertTrue(any(r.get("source") == "sandbox" for r in docx["references"]))
        refonly = [a for a in manifest["assets"] if a["status"] == "reference_only"]
        self.assertEqual({a["originalName"] for a in refonly}, {"missing.zip", "other.bin"})
        self.assertTrue(all(a["reasonCode"] == "sandbox_path_without_file_id" for a in refonly))
        # web media 5, inline 1
        web = [a for a in manifest["assets"] if a["category"] == "web_media"]
        self.assertEqual(len(web), 5)
        self.assertTrue(all(a["status"] == "verified" for a in web))
        self.assertEqual(sum(1 for a in manifest["assets"] if a["category"] == "inline"), 1)
        # raw snapshot exact and page snapshot kept (small)
        self.assertEqual((export_dir / "raw" / "share-response.json").read_bytes(), self.raw_bytes)
        self.assertTrue((export_dir / "raw" / "page.html").exists())
        self.assertIn("pageHtml", manifest["raw"])
        # rendered files
        vis = (export_dir / "conversation.visible.md").read_text(encoding="utf-8")
        full = (export_dir / "conversation.md").read_text(encoding="utf-8")
        html = (export_dir / "conversation.html").read_text(encoding="utf-8")
        self.assertIn("Hello world", vis)
        self.assertIn("files/generated/proposal.docx", vis)
        self.assertIn("![web shot](assets/external-media/images/", vis)
        self.assertIn("Inline: ![inline](assets/inline/", vis)
        self.assertIn("blocked.txt", vis)
        self.assertIn("source_safety_check_failed", vis)
        self.assertNotIn("internal hidden message", vis)
        self.assertNotIn("transient preamble", vis)
        self.assertNotIn("Alternative branch answer", vis)
        self.assertIn("internal hidden message", full)
        self.assertIn("transient preamble", full)
        self.assertIn("Alternative branch answer", full)
        self.assertIn("unknown content preserved", full)
        self.assertIn("Thinking", full)
        self.assertNotIn("<script", html.lower())
        self.assertNotIn("SECRET", vis + full + html)
        # no signed/cookie secrets in any text artifact outside raw page? raw page is source page (no secrets)
        for p in export_dir.rglob("*"):
            if p.is_file() and p.suffix.lower() in (".json", ".md", ".txt", ".html", ".log", ".sha256"):
                txt = p.read_text(encoding="utf-8", errors="ignore")
                self.assertNotIn("SECRET_SIGNATURE", txt, str(p))
                self.assertNotIn("SECRET_TOKEN", txt, str(p))
        # ZIP contents match folder and exclude internal state
        with zipfile.ZipFile(res["zipPath"]) as zf:
            names = set(zf.namelist())
            self.assertIn("checksums.sha256", names)
            self.assertIn("verification.json", names)
            self.assertFalse(any(n.startswith(".state/") or n.startswith(".work/") for n in names))
        # normalized JSON exact content for all graph nodes
        conv = json.loads((export_dir / "conversation.json").read_text(encoding="utf-8"))
        self.assertEqual(conv["conversation"]["counts"]["totalNodes"], 13)
        self.assertEqual(conv["nodes"]["unknown1"]["content"]["foo"], "bar")
        self.assertEqual(conv["nodes"]["a1"]["content"], self.raw["mapping"]["a1"]["message"]["content"])
        self.assertEqual(conv["nodes"]["client-created-root"]["content"], None)
        # known-byte coverage counts only verified assets that have a declared size in the denominator.
        report = json.loads((export_dir / "report.json").read_text(encoding="utf-8"))
        known_assets = [a for a in manifest["assets"] if a.get("sizeDeclared") is not None]
        expected_known_cov = sum(a["sizeActual"] for a in known_assets if a["status"] == "verified") / sum(a["sizeDeclared"] for a in known_assets)
        self.assertAlmostEqual(report["coverage"]["knownByteCoverage"], round(expected_known_cov, 6), places=6)
        self.assertLessEqual(report["coverage"]["knownByteCoverage"], 1.0)
        # Provider cookie is sent to the provider file endpoint, never to external/CDN hosts.
        file_api_requests = [r for r in self.srv.state.requests if r["path"].startswith("/backend-anon/")]
        external_requests = [r for r in self.srv.state.requests if r["path"].startswith(("/cdn/", "/media/"))]
        self.assertTrue(file_api_requests and external_requests)
        self.assertTrue(all(r.get("hasCookie") for r in file_api_requests))
        self.assertTrue(all((not r.get("hasCookie")) and (not r.get("hasAuthorization")) for r in external_requests))

    def test_share_page_redirect_loop_is_bounded(self):
        self.srv.state.page_responses[SID] = (302, b"", "text/plain", {"Location": f"/share/{SID}"})
        http = HttpClient(self.cfg())
        try:
            with self.assertRaises(SourceUnavailableError) as ctx:
                http.fetch_share_page(SHARE_URL)
            self.assertIn("redirect", ctx.exception.message.lower())
        finally:
            http.close()
        # The mock server must not have been hammered in a redirect loop.
        page_hits = [r for r in self.srv.state.requests if r["path"] == f"/share/{SID}"]
        self.assertEqual(len(page_hits), 1)

    def test_zero_byte_unknown_extension_end_to_end(self):
        raw = json.loads(json.dumps(self.raw))
        raw["mapping"]["u1"]["message"]["metadata"]["attachments"].append({
            "id": "file_zero_unknown", "name": "payload.zzz", "mime_type": "application/octet-stream", "size": 0, "source": "local",
        })
        self.srv.state.api_responses[SID] = json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.srv.state.files["file_zero_unknown"] = {"name": "payload.zzz", "mime": "application/octet-stream", "data": b""}
        res = export_share(SHARE_URL, self.cfg(archive_name="zero-unknown", formats=("json", "md", "zip"), concurrency=3))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        a = self.asset_by_source(manifest, "file_zero_unknown")
        self.assertEqual(a["status"], "verified")
        self.assertEqual(a["sizeActual"], 0)
        self.assertEqual(a["sizeVerified"], True)
        self.assertEqual(a["sha256"], hashlib.sha256(b"").hexdigest())
        self.assertTrue(a["storagePath"].endswith("payload.zzz"))
        self.assertEqual((Path(res["exportDir"]) / a["storagePath"]).read_bytes(), b"")
        self.assertEqual(res["counts"]["assetsTotal"], 19)
        self.assertEqual(res["counts"]["assetsVerified"], 15)
        self.assertTrue(verify_archive(res["exportDir"])["ok"])
        self.assertTrue(verify_archive(res["zipPath"])["ok"])
        # Explicit "Other" selection downloads only unrecognized/unknown files (and is complete for that scope).
        res_other = export_share(SHARE_URL, self.cfg(archive_name="other-only", formats=("json", "md", "zip")), selection=SelectionSpec(include_types=("other",), exclude_ids=("other.bin",)))
        manifest_other = json.loads((Path(res_other["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        selected = [a for a in manifest_other["assets"] if a["status"] != "excluded_by_user"]
        self.assertEqual([a["sourceId"] for a in selected], ["file_zero_unknown"])
        self.assertEqual(selected[0]["status"], "verified")
        self.assertEqual(res_other["status"], "complete_within_discovered_scope")
        self.assertEqual(res_other["exitCode"], 0)
        self.assertEqual(res_other["counts"]["assetsExcludedByUser"], 18)
        self.assertTrue(verify_archive(res_other["exportDir"])["ok"])

    def test_html_embedded_state_fallback(self):
        embedded = {"loaderData": {"routes/share.$shareId.($action)": {"serverResponse": {"data": self.raw}}}}
        page = ("<html><body><script type='application/json' id='state'>" + json.dumps(embedded, ensure_ascii=False) + "</script></body></html>").encode("utf-8")
        self.srv.state.api_responses[SID] = (404, b'{"detail":"not found"}', "application/json")
        self.srv.state.page_responses[SID] = page
        cfg = self.cfg(archive_name="html-fallback")
        res = export_share(SHARE_URL, cfg)
        self.assertEqual(res["manifest"]["raw"]["acquisitionMethod"], "html_embedded_state")
        self.assertFalse(res["manifest"]["raw"]["exactServerBytes"])
        export_dir = Path(res["exportDir"])
        raw_export = json.loads((export_dir / "raw" / "share-response.json").read_text(encoding="utf-8"))
        self.assertEqual(raw_export["conversation_id"], SID)
        self.assertEqual(raw_export["mapping"]["a2"]["message"]["id"], "m-a2")
        self.assertTrue(verify_archive(export_dir)["ok"])
        self.assertTrue(verify_archive(res["zipPath"])["ok"])
        self.assertEqual(res["counts"]["assetsTotal"], 18)

    def test_large_app_shell_page_snapshot_omitted(self):
        self.srv.state.page_responses[SID] = b"<html><body>" + (b"x" * 1_100_000) + b"</body></html>"
        res = export_share(SHARE_URL, self.cfg(archive_name="large-shell", formats=("json", "md")))
        export_dir = Path(res["exportDir"])
        self.assertFalse((export_dir / "raw" / "page.html").exists())
        self.assertNotIn("pageHtml", res["manifest"]["raw"])
        self.assertTrue(any(w.get("code") == "page_snapshot_omitted" for w in res["warnings"]))
        self.assertTrue(any(a.get("method") == "page_snapshot_omitted" for a in res["report"]["acquisition"]["attempts"]))
        self.assertTrue(verify_archive(export_dir)["ok"])

    def test_html_embedded_state_keeps_large_page_when_it_is_the_source(self):
        embedded = {"loaderData": {"routes/share.$shareId.($action)": {"serverResponse": {"data": self.raw}}}}
        page = b"<html><body>" + (b"x" * 1_100_000) + b"<script type='application/json'>" + json.dumps(embedded, ensure_ascii=False).encode("utf-8") + b"</script></body></html>"
        self.srv.state.api_responses[SID] = (404, b'{"detail":"not found"}', "application/json")
        self.srv.state.page_responses[SID] = page
        res = export_share(SHARE_URL, self.cfg(archive_name="html-large", formats=("json",)))
        self.assertEqual(res["manifest"]["raw"]["acquisitionMethod"], "html_embedded_state")
        self.assertTrue((Path(res["exportDir"]) / "raw" / "page.html").exists())


class DownloadBehaviourTests(IntegrationBase):
    def test_range_resume_after_dropped_connection(self):
        self.srv.state.cdn_behaviors["file_up_pdf"] = {"drop_once_after": 150_000}
        res = export_share(SHARE_URL, self.cfg(archive_name="range-resume", formats=("json", "md"), retries=2, concurrency=1))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        a = self.asset_by_source(manifest, "file_up_pdf")
        self.assertEqual(a["status"], "verified")
        self.assertTrue(a["download"].get("resumed"))
        ranges = self.srv.state.range_headers["file_up_pdf"]
        self.assertIsNone(ranges[0])
        self.assertTrue(str(ranges[1]).startswith("bytes="))
        self.assertGreaterEqual(int(str(ranges[1]).split("=")[1].split("-")[0]), 65536)
        self.assertEqual(sha256_file(Path(res["exportDir"]) / a["storagePath"]), hashlib.sha256(self.srv.state.files["file_up_pdf"]["data"]).hexdigest())

    def test_server_without_range_restarts_from_zero(self):
        self.srv.state.cdn_behaviors["file_up_doc2"] = {"drop_once_after": 100_000, "no_range": True}
        res = export_share(SHARE_URL, self.cfg(archive_name="no-range", formats=("json", "md"), retries=2, concurrency=1))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        a = self.asset_by_source(manifest, "file_up_doc2")
        self.assertEqual(a["status"], "verified")
        self.assertFalse(a["download"].get("resumed"))
        ranges = self.srv.state.range_headers["file_up_doc2"]
        self.assertTrue(str(ranges[1]).startswith("bytes="))
        self.assertEqual(sha256_file(Path(res["exportDir"]) / a["storagePath"]), hashlib.sha256(self.srv.state.files["file_up_doc2"]["data"]).hexdigest())

    def test_rate_limited_resolver_retry(self):
        self.srv.state.file_modes["file_up_pdf"] = {"status_once": 429}
        res = export_share(SHARE_URL, self.cfg(archive_name="retry-429", formats=("json", "md"), retries=2))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        a = self.asset_by_source(manifest, "file_up_pdf")
        self.assertEqual(a["status"], "verified")
        self.assertGreaterEqual(self.srv.state.file_requests["file_up_pdf"], 2)

    def test_size_mismatch_and_html_error_page(self):
        html_doc = b"<!DOCTYPE html><html><body>Login error page</body></html>"

        def pad_html(total: int) -> bytes:
            # Pad the error page to the declared asset size so only content validation can catch it.
            return html_doc[:-7] + (b" " * max(0, total - len(html_doc))) + b"</html>"

        self.srv.state.declared_sizes["file_up_pdf"] = len(self.srv.state.files["file_up_pdf"]["data"])
        self.srv.state.cdn_behaviors["file_up_pdf"] = {"serve_data": pad_html(len(self.srv.state.files["file_up_pdf"]["data"]))}
        html_bytes = pad_html(len(self.srv.state.files["file_up_img"]["data"]))
        self.srv.state.cdn_behaviors["file_up_img"] = {"serve_data": html_bytes, "content_type": "text/html"}
        res = export_share(SHARE_URL, self.cfg(archive_name="bad-bytes", formats=("json", "md", "zip"), retries=1))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        pdf = self.asset_by_source(manifest, "file_up_pdf")
        img = self.asset_by_source(manifest, "file_up_img")
        self.assertEqual(pdf["status"], "failed")
        # A document-kind asset must reject an HTML login/error page of the right length.
        self.assertEqual(pdf["reasonCode"], "content_type_mismatch")
        self.assertFalse(pdf.get("storagePath"))
        self.assertEqual(img["status"], "failed")
        self.assertEqual(img["reasonCode"], "html_page_instead_of_file")
        self.assertFalse(img.get("storagePath"))
        self.assertTrue(verify_archive(res["exportDir"])["ok"])
        self.assertTrue(verify_archive(res["zipPath"])["ok"])

    def test_pdf_size_mismatch_fails_cleanly(self):
        self.srv.state.declared_sizes["file_up_pdf"] = len(self.srv.state.files["file_up_pdf"]["data"])
        self.srv.state.cdn_behaviors["file_up_pdf"] = {"serve_data": self.srv.state.files["file_up_pdf"]["data"][:-5]}
        res = export_share(SHARE_URL, self.cfg(archive_name="size-mismatch", formats=("json", "md"), retries=1, concurrency=1))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        pdf = self.asset_by_source(manifest, "file_up_pdf")
        self.assertEqual(pdf["status"], "failed")
        self.assertEqual(pdf["reasonCode"], "size_mismatch")
        self.assertTrue(pdf["retryable"])
        self.assertFalse(pdf.get("storagePath"))
        self.assertTrue(verify_archive(res["exportDir"])["ok"])

    def test_transient_5xx_retried_on_resolver_and_cdn(self):
        self.srv.state.file_modes["file_up_pdf"] = {"status_once": 503}
        self.srv.state.cdn_behaviors["file_up_pdf"] = {"status_once": 503}
        res = export_share(SHARE_URL, self.cfg(archive_name="retry-5xx", formats=("json", "md"), retries=2, concurrency=2))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        a = self.asset_by_source(manifest, "file_up_pdf")
        self.assertEqual(a["status"], "verified")
        self.assertGreaterEqual(self.srv.state.file_requests["file_up_pdf"], 2)
        self.assertGreaterEqual(self.srv.state.cdn_requests["file_up_pdf"], 2)
        self.assertEqual(a["download"]["attempts"], 2)

    def test_http_error_statuses_are_recorded_per_asset(self):
        self.srv.state.file_modes["file_up_pdf"] = {"http": 401}
        self.srv.state.file_modes["file_up_img"] = {"http": 403}
        self.srv.state.file_modes["file_up_doc1"] = {"http": 410}
        self.srv.state.file_modes["file_up_doc2"] = {"http": 500}
        res = export_share(SHARE_URL, self.cfg(archive_name="http-errors", formats=("json", "md"), retries=1, concurrency=4))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        expect = {
            "file_up_pdf": ("unavailable", "auth_required", False),
            "file_up_img": ("unavailable", "auth_required", False),
            "file_up_doc1": ("unavailable", "file_not_found", False),
            "file_up_doc2": ("failed", "network_error", True),
        }
        for fid, (status, code, retryable) in expect.items():
            a = self.asset_by_source(manifest, fid)
            self.assertEqual(a["status"], status, fid)
            self.assertEqual(a["reasonCode"], code, fid)
            self.assertEqual(a["retryable"], retryable, fid)
            self.assertFalse(a.get("storagePath"))
        self.assertEqual(res["status"], "partial")
        self.assertTrue(verify_archive(res["exportDir"])["ok"])

    def test_source_internal_error_maps_to_retryable_unavailable(self):
        self.srv.state.file_modes["file_up_pdf"] = {"error_code": "internal_error"}
        res = export_share(SHARE_URL, self.cfg(archive_name="internal-error", formats=("json", "md")))
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        a = self.asset_by_source(manifest, "file_up_pdf")
        self.assertEqual(a["status"], "unavailable")
        self.assertEqual(a["reasonCode"], "source_internal_error")
        self.assertTrue(a["retryable"])
        self.assertTrue(verify_archive(res["exportDir"])["ok"])

    def test_resume_after_moving_export_directory(self):
        self.srv.state.cdn_behaviors["file_up_doc2"] = {"html_error": True}
        cfg = self.cfg(archive_name="movable", formats=("json", "md", "zip"), retries=1)
        res1 = export_share(SHARE_URL, cfg)
        original = Path(res1["exportDir"])
        self.assertEqual(self.asset_by_source(json.loads((original / "manifest.json").read_text(encoding="utf-8")), "file_up_doc2")["status"], "failed")
        # Simulate a user moving the archive folder: state.json still records the old absolute exportDir.
        moved_root = Path(self.tmp.name) / "moved"
        moved_root.mkdir()
        moved = moved_root / "movable-relocated"
        shutil.move(str(original), str(moved))
        self.srv.state.cdn_behaviors["file_up_doc2"] = {}
        res2 = resume_export(moved / ".state" / "state.json", config_overrides=cfg)
        self.assertEqual(Path(res2["exportDir"]).resolve(), moved.resolve())
        self.assertEqual(res2["counts"]["assetsVerified"], 14)
        self.assertFalse(original.exists())
        m2 = json.loads((moved / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(self.asset_by_source(m2, "file_up_doc2")["status"], "verified")
        self.assertTrue(verify_archive(moved)["ok"])
        self.assertTrue(verify_archive(res2["zipPath"])["ok"])
        state = json.loads((moved / ".state" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(Path(state["exportDir"]).resolve(), moved.resolve())

    def test_resume_retries_failed_and_retryable_unavailable(self):
        self.srv.state.file_modes["file_up_pdf"] = {"error_code": "internal_error"}
        self.srv.state.cdn_behaviors["file_up_doc2"] = {"html_error": True}
        cfg = self.cfg(archive_name="resume-retry", formats=("json", "md"), retries=1)
        res1 = export_share(SHARE_URL, cfg)
        d = Path(res1["exportDir"])
        m1 = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(self.asset_by_source(m1, "file_up_pdf")["status"], "unavailable")
        self.assertEqual(self.asset_by_source(m1, "file_up_doc2")["status"], "failed")
        # Fix the mock source: pdf is now served, doc2 is valid again.
        self.srv.state.file_modes["file_up_pdf"] = {}
        self.srv.state.cdn_behaviors["file_up_doc2"] = {}
        # Resume without --retry-failed: failed doc2 is retried, retryable-unavailable pdf is not.
        res2 = resume_export(d / ".state" / "state.json", config_overrides=cfg)
        m2 = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(self.asset_by_source(m2, "file_up_doc2")["status"], "verified")
        self.assertEqual(self.asset_by_source(m2, "file_up_pdf")["status"], "unavailable")
        self.assertFalse(res2["cancelled"])
        # Resume with retry_failed_on_resume: retryable unavailable is now fetched and verified.
        cfg2 = replace(cfg, retry_failed_on_resume=True)
        res3 = resume_export(d / ".state" / "state.json", config_overrides=cfg2)
        m3 = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(self.asset_by_source(m3, "file_up_pdf")["status"], "verified")
        self.assertEqual(res3["counts"]["assetsVerified"], 14)
        self.assertTrue(verify_archive(d)["ok"])


class SelectionBatchCancelTests(IntegrationBase):
    def test_selection_exclusion_can_complete_selected_scope(self):
        spec = SelectionSpec(exclude_ids=("blocked.txt", "missing.png", "missing.zip", "other.bin"))
        res = export_share(SHARE_URL, self.cfg(archive_name="selected-complete", formats=("json", "md", "zip"), concurrency=4), selection=spec)
        self.assertEqual(res["status"], "complete_within_discovered_scope")
        self.assertEqual(res["exitCode"], 0)
        self.assertTrue(res["ok"])
        self.assertIn("excluded_by_user_scope", res["resultReasons"])
        c = res["counts"]
        self.assertEqual(c["assetsExcludedByUser"], 4)
        self.assertEqual(c["assetsSelected"], 14)
        self.assertEqual(c["assetsVerified"], 14)
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        for name in ("blocked.txt", "missing.png", "missing.zip", "other.bin"):
            matches = self.assets_by_name(manifest, name)
            self.assertTrue(matches, name)
            for a in matches:
                self.assertEqual(a["status"], "excluded_by_user", (name, a))
                self.assertFalse(a.get("storagePath"))
        # excluded assets must not have been requested from CDN/file API
        self.assertEqual(self.srv.state.cdn_requests.get("file_up_blocked", 0) + self.srv.state.cdn_requests.get("file_up_missing", 0), 0)
        self.assertTrue(verify_archive(res["exportDir"])["ok"])
        self.assertTrue(verify_archive(res["zipPath"])["ok"])
        report = json.loads((Path(res["exportDir"]) / "report.json").read_text(encoding="utf-8"))
        self.assertIn("excluded_by_user", [x.get("code") for x in report["limitations"]])
        self.assertEqual(report["selection"]["spec"]["excluded"], 4)

    def test_include_type_filter(self):
        spec = SelectionSpec(include_types=("web_media",))
        res = export_share(SHARE_URL, self.cfg(archive_name="images-only", formats=("json", "md")), selection=spec)
        manifest = json.loads((Path(res["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
        selected = [a for a in manifest["assets"] if a["status"] != "excluded_by_user"]
        self.assertEqual(len(selected), 5)
        self.assertTrue(all(a["category"] == "web_media" and a["status"] == "verified" for a in selected), [(a["assetId"], a["category"], a["status"], a.get("reasonCode"), a.get("reason"), (a.get("download") or {}).get("attempts"), (a.get("download") or {}).get("httpStatus"), (a.get("download") or {}).get("error")) for a in selected])
        self.assertEqual(res["counts"]["assetsExcludedByUser"], 13)
        self.assertEqual(res["status"], "complete_within_discovered_scope")
        self.assertEqual(self.srv.state.file_requests.get("file_up_pdf", 0), 0)

    def test_view_selection_include_branch_filters_only_rendered_views(self):
        res = export_share(SHARE_URL, self.cfg(archive_name="view-branch", formats=("json", "md", "html", "txt", "zip")), view=ViewSpec(include_nodes=("alt1",)))
        d = Path(res["exportDir"])
        vis = (d / "conversation.visible.md").read_text(encoding="utf-8")
        full = (d / "conversation.md").read_text(encoding="utf-8")
        txt = (d / "conversation.txt").read_text(encoding="utf-8")
        html = (d / "conversation.html").read_text(encoding="utf-8")
        # Path root -> u1 -> alt1 is selected: u1 (ancestor) and alt1 render; a2/other branch is not rendered.
        self.assertIn("Alternative branch answer", vis)
        self.assertIn("Hello world", vis)
        self.assertNotIn("Done with sandbox", vis)
        self.assertNotIn("Done with sandbox", full)
        self.assertIn("View selection applied", vis)
        self.assertIn("View selection applied", full)
        self.assertIn("View selection applied", html)
        self.assertNotIn("Done with sandbox", html)
        self.assertIn("Alternative branch answer", txt)
        # Normalized JSON and manifest inventory remain complete.
        conv = json.loads((d / "conversation.json").read_text(encoding="utf-8"))
        self.assertEqual(conv["conversation"]["counts"]["totalNodes"], 13)
        self.assertIn("a2", conv["nodes"])
        self.assertIn("alt1", conv["nodes"])
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["assets"]), 18)
        self.assertTrue(manifest["selection"]["view"]["filtered"])
        self.assertEqual(manifest["selection"]["view"]["includeNodeIds"], ["alt1"])
        self.assertEqual(set(manifest["selection"]["view"]["activeNodeIds"]), {"client-created-root", "u1", "alt1"})
        report = json.loads((d / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(report["selection"]["view"]["filtered"])
        self.assertTrue(verify_archive(d)["ok"])
        self.assertTrue(verify_archive(res["zipPath"])["ok"])

    def test_view_selection_exclude_subtree_and_unknown_warning(self):
        res = export_share(SHARE_URL, self.cfg(archive_name="view-exclude", formats=("json", "md", "html")), view=ViewSpec(exclude_nodes=("u2",)))
        d = Path(res["exportDir"])
        vis = (d / "conversation.visible.md").read_text(encoding="utf-8")
        full = (d / "conversation.md").read_text(encoding="utf-8")
        self.assertIn("Hello world", vis)
        self.assertNotIn("Look at this image and web result", vis)
        self.assertNotIn("Done with sandbox", vis)
        self.assertNotIn("Done with sandbox", full)
        # alt1 is not excluded, so it remains in the extended (non-visible) data.
        self.assertIn("Alternative branch answer", full)
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertIn("a2", manifest["selection"]["view"]["removedSubtreeNodeIds"])
        self.assertEqual(manifest["selection"]["view"]["activeNodeCount"], 11)
        self.assertTrue(verify_archive(d)["ok"])
        # Unknown tokens must be reported, not silently ignored; include-only invalid => nothing rendered as visible.
        res2 = export_share(SHARE_URL, self.cfg(archive_name="view-unknown", formats=("json", "md")), view=ViewSpec(include_nodes=("no-such-node",)))
        d2 = Path(res2["exportDir"])
        report = json.loads((d2 / "report.json").read_text(encoding="utf-8"))
        self.assertTrue(any(w.get("code") == "view_node_not_found" for w in report["warnings"]))
        manifest2 = json.loads((d2 / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest2["selection"]["view"]["filtered"])
        self.assertEqual(manifest2["selection"]["view"]["activeNodeCount"], 0)
        self.assertNotIn("Hello world", (d2 / "conversation.visible.md").read_text(encoding="utf-8"))
        self.assertTrue(verify_archive(d2)["ok"])

    def test_resume_keeps_view_selection(self):
        cfg = self.cfg(archive_name="view-resume", formats=("json", "md"))
        res1 = export_share(SHARE_URL, cfg, view=ViewSpec(include_nodes=("alt1",)))
        d = Path(res1["exportDir"])
        res2 = resume_export(d / ".state" / "state.json", config_overrides=cfg)
        vis = (d / "conversation.visible.md").read_text(encoding="utf-8")
        self.assertIn("Alternative branch answer", vis)
        self.assertNotIn("Done with sandbox", vis)
        manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["selection"]["view"]["includeNodeIds"], ["alt1"])
        self.assertTrue(res2.get("resumed"))

    def test_pause_event_holds_export_until_resumed(self):
        pause = threading.Event()
        pause.set()
        holder: dict = {}

        def run() -> None:
            try:
                holder["res"] = export_share(SHARE_URL, self.cfg(archive_name="pause-resume", formats=("json", "md"), concurrency=1), pause_event=pause)
            except Exception as exc:  # pragma: no cover
                holder["err"] = exc

        th = threading.Thread(target=run, daemon=True)
        th.start()
        # Wait until the export directory/state exists, then confirm work is held while paused.
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if self.out_root.exists() and any(self.out_root.iterdir()):
                break
            time.sleep(0.05)
        time.sleep(0.5)
        self.assertTrue(th.is_alive(), "export finished while pause_event was set")
        self.assertNotIn("res", holder)
        pause.clear()
        th.join(timeout=25)
        self.assertFalse(th.is_alive())
        self.assertNotIn("err", holder)
        res = holder["res"]
        self.assertEqual(res["counts"]["assetsVerified"], 14)
        self.assertTrue(verify_archive(res["exportDir"])["ok"] )

    def test_cancel_and_resume(self):
        cancel = threading.Event()
        em = EventEmitter("cancel-test")
        def on_event(ev):
            if ev.get("type") == "asset_verified":
                cancel.set()
        em.callback = on_event
        cfg = self.cfg(archive_name="cancel-resume", formats=("json", "md", "zip"), concurrency=1, retries=1)
        res1 = export_share(SHARE_URL, cfg, emitter=em, cancel_event=cancel)
        self.assertTrue(res1["cancelled"])
        self.assertEqual(res1["exitCode"], 130)
        self.assertEqual(res1["status"], "partial")
        state_path = Path(res1["statePath"])
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(state["phase"], "cancelled")
        self.assertTrue(verify_archive(res1["exportDir"])["ok"])
        # Resume and finish
        res2 = resume_export(state_path, config_overrides=cfg)
        self.assertTrue(res2["resumed"])
        self.assertFalse(res2["cancelled"])
        self.assertEqual(res2["counts"]["assetsVerified"], 14)
        state2 = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(state2["phase"], "completed")
        self.assertTrue(verify_archive(res2["exportDir"])["ok"])
        self.assertTrue(verify_archive(res2["zipPath"])["ok"])

    def test_batch_with_duplicate_invalid_and_two_shares(self):
        sid2 = "22222222-2222-3333-4444-555555555555"
        raw2, extra2 = make_synthetic_fixture(self.srv.base_url, sid2)
        self.srv.state.api_responses[sid2] = json.dumps(raw2, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        self.srv.state.page_responses[sid2] = b"<html><body>second share</body></html>"
        links_file = Path(self.tmp.name) / "links.txt"
        links_file.write_text(
            "# comment line\n" + SHARE_URL + "\n\n" + SHARE_URL + "/\nnot-a-url\n" + f"https://chatgpt.com/share/{sid2}\n",
            encoding="utf-8",
        )
        cfg = self.cfg(formats=("json", "md"))
        res = batch_export(links_file, cfg)
        s = res["summary"]
        self.assertEqual(s["total"], 4)
        self.assertEqual(s["partialOrUnavailable"], 2)
        self.assertEqual(s["invalid"], 1)
        self.assertEqual(s["skippedDuplicate"], 1)
        self.assertEqual(s["failed"], 0)
        self.assertEqual(res["exitCode"], 2)
        exported = [it for it in res["items"] if it.get("status") == "partial"]
        self.assertEqual(len(exported), 2)
        self.assertNotEqual(exported[0]["exportDir"], exported[1]["exportDir"])
        sids = set()
        for it in exported:
            self.assertTrue(Path(it["exportDir"]).exists())
            m = json.loads((Path(it["exportDir"]) / "manifest.json").read_text(encoding="utf-8"))
            sids.add(m["source"]["shareId"])
            self.assertTrue(verify_archive(it["exportDir"])["ok"])
        self.assertEqual(sids, {SID, sid2})

    def test_verify_detects_tampering(self):
        res = export_share(SHARE_URL, self.cfg(archive_name="tamper", formats=("json", "md")))
        d = Path(res["exportDir"])
        self.assertTrue(verify_archive(d)["ok"])
        with tempfile.TemporaryDirectory() as td:
            cp = Path(td) / "copy"
            shutil.copytree(d, cp)
            # Tamper with a verified asset
            m = json.loads((cp / "manifest.json").read_text(encoding="utf-8"))
            a = self.asset_by_source(m, "file_up_pdf")
            target = cp / a["storagePath"]
            target.write_bytes(target.read_bytes() + b"TAMPER")
            v = verify_archive(cp)
            self.assertFalse(v["ok"])
            codes = {e["code"] for e in v["errors"]}
            self.assertIn("asset_size_mismatch", codes)
            self.assertIn("checksum_mismatch", codes)
            # Tamper with markdown local link
            shutil.rmtree(cp)
            shutil.copytree(d, cp)
            md = cp / "conversation.visible.md"
            md.write_text(md.read_text(encoding="utf-8") + "\n[broken](files/uploaded/does-not-exist.bin)\n", encoding="utf-8")
            # recompute checksums so only link check fails
            from gpt_full_exporter.archive import write_checksums
            write_checksums(cp)
            v2 = verify_archive(cp)
            self.assertFalse(v2["ok"])
            self.assertTrue(any(e["code"] == "broken_local_link" for e in v2["errors"]))
            # Raw snapshot content must be checked against the manifest's raw size/sha256.
            shutil.rmtree(cp)
            shutil.copytree(d, cp)
            raw = cp / "raw" / "share-response.json"
            raw.write_bytes(raw.read_bytes() + b" ")
            v3 = verify_archive(cp)
            self.assertFalse(v3["ok"])
            codes3 = {e["code"] for e in v3["errors"]}
            self.assertIn("raw_size_mismatch", codes3)
            self.assertIn("raw_sha_mismatch", codes3)

    def test_optional_extraction_docx_and_zip_slip_blocked(self):
        res = export_share(SHARE_URL, self.cfg(archive_name="extract", formats=("json", "zip"), extract_contents=True, concurrency=4))
        d = Path(res["exportDir"])
        idx = json.loads((d / "extracted" / "extraction-index.json").read_text(encoding="utf-8"))
        docx_item = next(i for i in idx["items"] if i.get("originalName") == "proposal.docx")
        self.assertEqual(docx_item["status"], "ok")
        self.assertTrue((d / "extracted" / docx_item["assetId"] / "text.txt").exists())
        self.assertIn("Hello from synthetic docx", (d / "extracted" / docx_item["assetId"] / "text.txt").read_text(encoding="utf-8"))
        self.assertTrue(verify_archive(d)["ok"])
        self.assertTrue(verify_archive(res["zipPath"])["ok"])
        # Evil zip must be blocked and never write outside extracted/<assetId>
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "files" / "uploaded").mkdir(parents=True)
            evil = root / "files" / "uploaded" / "evil.zip"
            with zipfile.ZipFile(evil, "w") as zf:
                zf.writestr("../evil.txt", "pwned")
                zf.writestr("ok.txt", "safe")
            a = Asset(asset_id="asset-9999", identity="file:evil", source_id="file_evil", category="uploaded", kind="archive", original_name="evil.zip", status=STATUS_VERIFIED, storage_path="files/uploaded/evil.zip")
            a.sha256 = sha256_file(evil); a.size_actual = evil.stat().st_size
            info = extract_contents(root, [a], self.cfg(extract_contents=True))
            item = info["items"][0]
            self.assertEqual(item["status"], "blocked")
            self.assertEqual(item["reasonCode"], "extraction_blocked")
            self.assertFalse((root / "evil.txt").exists())
            self.assertFalse((root / "extracted" / "evil.txt").exists())
            # Zip bomb: highly compressible >1 MiB entry with ratio above the configured limit.
            bomb = root / "files" / "uploaded" / "bomb.zip"
            with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("bomb.txt", "A" * 2_000_000)
            b = Asset(asset_id="asset-9998", identity="file:bomb", source_id="file_bomb", category="uploaded", kind="archive", original_name="bomb.zip", status=STATUS_VERIFIED, storage_path="files/uploaded/bomb.zip")
            b.sha256 = sha256_file(bomb); b.size_actual = bomb.stat().st_size
            info2 = extract_contents(root, [b], self.cfg(extract_contents=True))
            item2 = info2["items"][0]
            self.assertEqual(item2["status"], "blocked")
            self.assertIn("compression_ratio", item2.get("error", ""))
            self.assertFalse((root / "extracted" / "asset-9998" / "archive").exists())


if __name__ == "__main__":
    unittest.main()
