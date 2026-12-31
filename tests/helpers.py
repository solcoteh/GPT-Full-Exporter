"""Local mock HTTP server and synthetic share fixture for tests (no live network)."""
from __future__ import annotations

import base64
import hashlib
import json
import socket
import threading
import time
import zipfile
from collections import Counter, defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from typing import Any, Optional
from urllib.parse import parse_qs, urlsplit

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)
WEBP_DUMMY = b"RIFF" + (60).to_bytes(4, "little") + b"WEBP" + b"VP8 " + b"\x00" * 56
JPEG_DUMMY = b"\xff\xd8\xff\xe0" + b"\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00" + b"\xff\xd9"
PDF_A = b"%PDF-1.4\n" + (b"P" * 400_000) + b"\n%%EOF\n"
PDF_B = b"%PDF-1.4\n" + (b"Q" * 200_000) + b"\n%%EOF\n"


def make_docx_bytes(text: str = "Hello from synthetic docx") -> bytes:
    bio = BytesIO()
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", "<?xml version='1.0'?><Types/>")
        zf.writestr("word/document.xml", f"<w:document><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>")
    return bio.getvalue()


def make_synthetic_fixture(base_url: str, sid: str = "11111111-2222-3333-4444-555555555555") -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (raw share JSON, server state additions).

    Includes uploaded/generated files, duplicate names, Windows-reserved names,
    execution output image, web media widgets/search results, inline data URL,
    sandbox links (matched + unmatched), hidden/preamble/unknown nodes and a branch.
    """
    inline_bytes = PNG_1X1
    inline_url = "data:image/png;base64," + base64.b64encode(inline_bytes).decode("ascii")
    files = {
        "file_up_pdf": {"name": "report.pdf", "mime": "application/pdf", "data": PDF_A},
        "file_up_img": {"name": "image.webp", "mime": "image/webp", "data": WEBP_DUMMY},
        "file_up_doc1": {"name": "doc.pdf", "mime": "application/pdf", "data": PDF_A + b"%1"},
        "file_up_doc2": {"name": "doc.pdf", "mime": "application/pdf", "data": PDF_B},
        "file_up_blocked": {"name": "blocked.txt", "mime": "text/plain", "data": b"blocked by source safety check"},
        "file_up_missing": {"name": "missing.png", "mime": "image/png", "data": PNG_1X1},
        "file_up_weird": {"name": "weird:name?.txt", "mime": "text/plain", "data": b"weird filename"},
        "file_up_reserved": {"name": "CON.txt", "mime": "text/plain", "data": b"reserved windows name"},
        "file_gen_docx": {"name": "proposal.docx", "mime": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "data": make_docx_bytes()},
        "file_exec_img": {"name": "code_output_image", "mime": "image/png", "data": PNG_1X1 + b"exec"},
    }
    media = {
        "pic.png": (PNG_1X1, "image/png"),
        "thumb.webp": (WEBP_DUMMY, "image/webp"),
        "full.jpg": (JPEG_DUMMY, "image/jpeg"),
        "thumb2.jpg": (JPEG_DUMMY + b"2", "image/jpeg"),
        "search.png": (PNG_1X1 + b"search", "image/png"),
    }
    file_modes = {
        "file_up_blocked": {"error_code": "safety_check_failed"},
        "file_up_missing": {"http": 404},
    }
    mapping: dict[str, Any] = {}

    def node(nid: Optional[str], parent: Optional[str], msg: Optional[dict[str, Any]], children: Optional[list[str]] = None) -> None:
        mapping[nid or "client-created-root"] = {"id": nid or "client-created-root", "parent": parent, "children": children or [], "message": msg}

    def msg(mid: str, role: str, content: dict[str, Any], *, name: Optional[str] = None, recipient: str = "all", hidden: bool = False, md: Optional[dict[str, Any]] = None, ts: float = 1.0) -> dict[str, Any]:
        metadata = dict(md or {})
        if hidden:
            metadata["is_visually_hidden_from_conversation"] = True
        return {
            "id": mid, "author": {"role": role, "name": name}, "create_time": ts, "update_time": ts,
            "content": content, "metadata": metadata, "recipient": recipient, "status": "finished_successfully",
        }

    # Graph definition (mapping + children built below)
    edges = [
        ("client-created-root", None),
        ("u1", "client-created-root"),
        ("th1", "u1"),
        ("rec1", "th1"),
        ("hidden1", "rec1"),
        ("preamble1", "hidden1"),
        ("tool1", "preamble1"),
        ("unknown1", "tool1"),
        ("meta1", "unknown1"),
        ("a1", "meta1"),
        ("u2", "a1"),
        ("a2", "u2"),
        ("alt1", "u1"),
    ]
    children: dict[str, list[str]] = defaultdict(list)
    for nid, parent in edges:
        if parent:
            children[parent].append(nid)
    path = ["client-created-root", "u1", "th1", "rec1", "hidden1", "preamble1", "tool1", "unknown1", "meta1", "a1", "u2", "a2"]
    node("client-created-root", None, None, children["client-created-root"])
    attachments_u1 = [
        {"id": "file_up_pdf", "name": "report.pdf", "mime_type": "application/pdf", "size": len(PDF_A), "source": "local"},
        {"id": "file_up_img", "name": "image.webp", "mime_type": "image/webp", "size": len(WEBP_DUMMY), "source": "local", "width": 1, "height": 1},
        {"id": "file_up_doc1", "name": "doc.pdf", "mime_type": "application/pdf", "size": len(PDF_A) + 2, "source": "local"},
        {"id": "file_up_doc2", "name": "doc.pdf", "mime_type": "application/pdf", "size": len(PDF_B), "source": "local"},
        {"id": "file_up_blocked", "name": "blocked.txt", "mime_type": "text/plain", "size": len(b"blocked by source safety check"), "source": "local"},
        {"id": "file_up_missing", "name": "missing.png", "mime_type": "image/png", "size": len(PNG_1X1), "source": "local"},
        {"id": "file_up_weird", "name": "weird:name?.txt", "mime_type": "text/plain", "size": len(b"weird filename"), "source": "local"},
        {"id": "file_up_reserved", "name": "CON.txt", "mime_type": "text/plain", "size": len(b"reserved windows name"), "source": "local"},
    ]
    node("u1", "client-created-root", msg("m-u1", "user", {"content_type": "text", "parts": ["Hello world 👋\nSecond line with **bold** and `code`."]}, md={"attachments": attachments_u1, "content_references": []}, ts=1.0), children["u1"])
    node("th1", "u1", msg("m-th1", "assistant", {"content_type": "thoughts", "thoughts": [{"summary": "Thinking **hard**", "content": "Thinking **hard**"}]}, ts=2.0), children["th1"])
    node("rec1", "th1", msg("m-rec1", "assistant", {"content_type": "reasoning_recap", "content": "Worked for 2s"}, ts=3.0), children["rec1"])
    node("hidden1", "rec1", msg("m-hidden1", "assistant", {"content_type": "text", "parts": ["internal hidden message"]}, hidden=True, ts=4.0), children["hidden1"])
    node("preamble1", "hidden1", msg("m-preamble1", "assistant", {"content_type": "text", "parts": ["transient preamble"]}, md={"is_thinking_preamble_message": True}, ts=4.5), children["preamble1"])
    exec_msg = msg("m-tool1", "tool", {"content_type": "execution_output", "text": "plot generated"}, name="python", ts=5.0,
                   md={"aggregate_result": {"status": "success", "messages": [{"message_type": "image", "image_url": "file-service://file_exec_img", "width": 1, "height": 1}]}})
    node("tool1", "preamble1", exec_msg, children["tool1"])
    node("unknown1", "tool1", msg("m-unknown1", "assistant", {"content_type": "mystery_card", "foo": "bar", "note": "unknown content preserved"}, ts=5.5), children["unknown1"])
    node("meta1", "unknown1", msg("m-meta1", "assistant", {"content_type": "model_editable_context", "model_set_context": "x"}, hidden=True, ts=5.8), children["meta1"])
    a1_parts = [
        f"Here is the proposal: [proposal.docx](sandbox:/workspace/out/proposal.docx)\n\n![web shot]({base_url}/media/pic.png)\n\nInline: ![inline]({inline_url})\n\nLink: https://example.com/page\n\nUnknown widget below."
    ]
    node("a1", "meta1", msg("m-a1", "assistant", {"content_type": "text", "parts": a1_parts}, ts=6.0, md={
        "content_references": [
            {"type": "file", "name": "proposal.docx", "id": "file_gen_docx", "source": "my_files", "matched_text": "proposal.docx"},
            {"type": "grouped_webpages", "matched_text": "cite", "items": [{"url": "https://example.org/article", "title": "Article", "thumbnail_url": f"{base_url}/media/thumb.webp"}]},
        ],
        "model_dil_v2": {"appData": {"opGenui": {"componentResults": {"comp-1": {"componentName": "AsyncImageGroup", "state": {"images": [
            {"url": "https://source.example/page", "content_url": f"{base_url}/media/full.jpg", "thumbnail_url": f"{base_url}/media/thumb.jpg", "original_content_url": "https://source.example/orig.png", "title": "Widget image", "image_search_query": "test query"}
        ]}}}}}},
        "search_result_groups": [{"type": "search", "entries": [{"url": "https://example.com/result", "title": "Search result", "thumbnail_url": f"{base_url}/media/search.png"}]}],
    }), children["a1"])
    u2_atts = [
        {"id": "file_up_img", "name": "image.webp", "mime_type": "image/webp", "size": len(WEBP_DUMMY), "source": "local", "width": 1, "height": 1},
    ]
    node("u2", "a1", msg("m-u2", "user", {"content_type": "multimodal_text", "parts": [
        {"content_type": "image_asset_pointer", "asset_pointer": f"sediment://file_up_img?shared_conversation_id={sid}", "width": 1, "height": 1, "size_bytes": len(WEBP_DUMMY)},
        "Look at this image and web result",
    ]}, md={"attachments": u2_atts}, ts=7.0), children["u2"])
    node("a2", "u2", msg("m-a2", "assistant", {"content_type": "text", "parts": ["Done with sandbox missing [missing.zip](sandbox:/scratch/unknown/missing.zip) and [other](sandbox:/scratch/unknown/other.bin)."]}, ts=8.0), children["a2"])
    node("alt1", "u1", msg("m-alt1", "assistant", {"content_type": "text", "parts": ["Alternative branch answer"]}, ts=9.0), children["alt1"])
    raw = {
        "title": "Synthetic Share test",
        "conversation_id": sid,
        "current_node": "a2",
        "default_model_slug": "synthetic-model",
        "create_time": 1700000000.0,
        "update_time": 1700000100.0,
        "is_public": True,
        "mapping": mapping,
        "linear_conversation": [{"id": nid} for nid in path],
    }
    # /media/thumb.jpg is referenced by the widget; ensure the mock server has it.
    media["thumb.jpg"] = (JPEG_DUMMY + b"thumb", "image/jpeg")
    state_extra = {"files": files, "media": media, "file_modes": file_modes, "sid": sid}
    return raw, state_extra


class MockState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.api_responses: dict[str, Any] = {}      # sid -> bytes | callable | tuple(status, bytes, ctype)
        self.page_responses: dict[str, Any] = {}     # sid -> bytes | callable
        self.files: dict[str, dict[str, Any]] = {}
        self.file_modes: dict[str, dict[str, Any]] = {}
        self.declared_sizes: dict[str, int] = {}
        self.cdn_behaviors: dict[str, dict[str, Any]] = {}
        self.media: dict[str, tuple[bytes, str]] = {}
        self.counts: Counter[str] = Counter()
        self.requests: list[dict[str, Any]] = []
        self.range_headers: dict[str, list[Optional[str]]] = defaultdict(list)
        self.cdn_requests: Counter[str] = Counter()
        self.file_requests: Counter[str] = Counter()
        self.dropped: set[str] = set()
        self.server: Optional["MockServer"] = None


class _QuietThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64
    allow_reuse_address = True

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001
        # Dropped test connections (e.g. range-resume tests) are expected; keep test output clean.
        import sys as _sys
        exc = _sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
            return
        super().handle_error(request, client_address)


class MockServer:
    def __init__(self) -> None:
        self.state = MockState()
        self._httpd = _QuietThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.mock_state = self.state  # type: ignore[attr-defined]
        self.base_url = f"http://127.0.0.1:{self._httpd.server_address[1]}"
        self.state.server = self
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self) -> "MockServer":
        self._thread.start()
        return self

    def stop(self) -> None:
        try:
            self._httpd.shutdown()
            self._httpd.server_close()
        except Exception:
            pass

    def __enter__(self) -> "MockServer":
        return self.start()

    def __exit__(self, *exc: Any) -> None:
        self.stop()

    def install_fixture(self, sid: str = "11111111-2222-3333-4444-555555555555") -> tuple[dict[str, Any], bytes]:
        raw, extra = make_synthetic_fixture(self.base_url, sid)
        raw_bytes = json.dumps(raw, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        with self.state.lock:
            self.state.files.update(extra["files"])
            self.state.media.update(extra["media"])
            self.state.file_modes.update(extra["file_modes"])
            self.state.api_responses[sid] = raw_bytes
            self.state.page_responses[sid] = b"<html><body>synthetic share shell</body></html>"
        return raw, raw_bytes


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "MockShare/1.0"

    def log_message(self, fmt: str, *args: Any) -> None:  # silence test server logs
        return

    @property
    def st(self) -> MockState:
        return self.server.mock_state  # type: ignore[attr-defined]

    def _send(self, status: int, body: bytes, ctype: str = "application/json", extra_headers: Optional[dict[str, str]] = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        try:
            self.wfile.write(body)
            self.wfile.flush()
        except Exception:
            pass

    def _json(self, status: int, obj: Any, extra_headers: Optional[dict[str, str]] = None) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json", extra_headers)

    def do_GET(self) -> None:
        parsed = urlsplit(self.path)
        path = parsed.path
        headers = {k.lower(): v for k, v in self.headers.items()}
        # One request per connection for the mock server avoids rare Windows loopback keep-alive resets.
        self.close_connection = True
        with self.st.lock:
            self.st.requests.append({"path": path, "headers": {k: v for k, v in headers.items() if k not in ("authorization", "cookie")}, "hasCookie": "cookie" in headers, "hasAuthorization": "authorization" in headers})
        # API share
        if path.startswith("/backend-api/share/"):
            sid = path[len("/backend-api/share/"):].split("/")[0]
            with self.st.lock:
                self.st.counts["share_api"] += 1
                resp = self.st.api_responses.get(sid)
            if callable(resp):
                resp = resp(self, headers)
            if resp is None:
                self._json(404, {"detail": "Share not found"})
                return
            if isinstance(resp, tuple):
                status, body, ctype = resp
                self._send(status, body, ctype)
                return
            self._send(200, resp, "application/json")
            return
        # public share page
        if path.startswith("/share/"):
            sid = path[len("/share/"):].split("/")[0]
            with self.st.lock:
                self.st.counts["share_page"] += 1
                resp = self.st.page_responses.get(sid)
            if callable(resp):
                resp = resp(self, headers)
            if resp is None:
                resp = b"<html><body>synthetic share shell</body></html>"
            if isinstance(resp, tuple):
                status, pbody, pctype, *rest = resp
                self._send(int(status), pbody, pctype, extra_headers=rest[0] if rest else None)
                return
            self._send(200, resp, "text/html; charset=utf-8")
            return
        # anonymous share file resolver
        if path.startswith("/backend-anon/share/") and "/file/" in path:
            rest = path[len("/backend-anon/share/"):]
            sid, fid = rest.split("/file/", 1)
            with self.st.lock:
                self.st.counts["file_api"] += 1
                self.st.file_requests[fid] += 1
                mode = dict(self.st.file_modes.get(fid, {}))
                f = self.st.files.get(fid)
                declared = self.st.declared_sizes.get(fid)
            allowed = mode.get("allowed_on_request")
            req_no = self.st.file_requests[fid]
            if allowed and req_no not in allowed:
                # behave as if file not found until allowed request number
                self._json(404, {"detail": {"code": "shared_conversation_inaccessible"}})
                return
            if mode.get("status_once") and req_no == 1:
                self._json(int(mode["status_once"]), {"status": "error"}, extra_headers={"Retry-After": "0"})
                return
            if mode.get("error_code"):
                self._json(200, {"status": "error", "error_code": mode["error_code"], "error_type": "GetDownloadLinkError", "error_message": None})
                return
            if mode.get("http"):
                self._json(int(mode["http"]), {"detail": {"code": "shared_conversation_inaccessible"}})
                return
            if not f:
                self._json(404, {"detail": {"code": "shared_conversation_inaccessible"}})
                return
            url = f"{self.st.server.base_url}/cdn/{fid}?sig=SECRET_SIGNATURE&token=SECRET_TOKEN"
            self._json(200, {
                "status": "success",
                "download_url": url,
                "file_name": f["name"],
                "mime_type": f["mime"],
                "file_size_bytes": declared if declared is not None else len(f["data"]),
            })
            return
        # CDN file bytes
        if path.startswith("/cdn/"):
            fid = path[len("/cdn/"):].split("/")[0]
            with self.st.lock:
                self.st.counts["cdn"] += 1
                self.st.cdn_requests[fid] += 1
                f = self.st.files.get(fid)
                beh = dict(self.st.cdn_behaviors.get(fid, {}))
                range_hdr = headers.get("range")
                self.st.range_headers[fid].append(range_hdr)
            if not f:
                self._send(404, b"not found", "text/plain")
                return
            if beh.get("status_once") and self.st.cdn_requests[fid] == 1:
                self._send(int(beh["status_once"]), b"temporary failure", "text/plain", {"Retry-After": "0"})
                return
            if beh.get("html_error"):
                self._send(200, b"<!DOCTYPE html><html><body>Login error page</body></html>", "text/html")
                return
            data = beh.get("serve_data", f["data"])
            ctype = beh.get("content_type", f["mime"] or "application/octet-stream")
            etag = f'"{beh.get("etag", "etag-" + fid)}"'
            total = len(data)
            # simulate dropped connection once (for Range resume tests)
            if beh.get("drop_once_after") is not None and fid not in self.st.dropped:
                self.st.dropped.add(fid)
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(total))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("ETag", etag)
                self.send_header("Last-Modified", "Wed, 01 Jan 2025 00:00:00 GMT")
                self.end_headers()
                try:
                    self.wfile.write(data[: int(beh["drop_once_after"])])
                    self.wfile.flush()
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except Exception:
                        pass
                    self.connection.close()
                except Exception:
                    pass
                self.close_connection = True
                return
            if range_hdr and not beh.get("no_range"):
                try:
                    assert range_hdr.startswith("bytes=")
                    start_s = range_hdr[6:].split("-", 1)[0]
                    start = int(start_s) if start_s else 0
                    if start >= total:
                        self._send(416, b"", "text/plain", {"Content-Range": f"bytes */{total}"})
                        return
                    part = data[start:]
                    self.send_response(206)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(part)))
                    self.send_header("Content-Range", f"bytes {start}-{total - 1}/{total}")
                    self.send_header("Accept-Ranges", "bytes")
                    self.send_header("ETag", etag)
                    self.send_header("Last-Modified", "Wed, 01 Jan 2025 00:00:00 GMT")
                    self.end_headers()
                    self.wfile.write(part)
                    self.wfile.flush()
                    return
                except Exception:
                    pass
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(total))
            self.send_header("Accept-Ranges", "bytes" if not beh.get("no_range") else "none")
            self.send_header("ETag", etag)
            self.send_header("Last-Modified", "Wed, 01 Jan 2025 00:00:00 GMT")
            self.end_headers()
            try:
                self.wfile.write(data)
                self.wfile.flush()
            except Exception:
                pass
            return
        # media files
        if path.startswith("/media/"):
            name = path[len("/media/"):]
            with self.st.lock:
                self.st.counts["media"] += 1
                item = self.st.media.get(name)
            if not item:
                self._send(404, b"not found", "text/plain")
                return
            data, ctype = item
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("ETag", f'"media-{name}"')
            self.end_headers()
            try:
                self.wfile.write(data)
                self.wfile.flush()
            except Exception:
                pass
            return
        self._send(404, b"not found", "text/plain")
