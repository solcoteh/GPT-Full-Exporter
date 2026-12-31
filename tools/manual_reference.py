#!/usr/bin/env python3
"""Independent manual reference extraction + differential comparison for public Shares.

This tool intentionally does NOT import gpt_full_exporter. It independently:
  1. fetches the public Share JSON,
  2. walks the conversation graph and extracts message text/nodes,
  3. discovers file ids, sandbox links, web-media URLs and inline data URLs,
  4. resolves and downloads files/media independently into a reference folder,
  5. compares a real exporter archive row-by-row against this manual reference.

Usage:
  python tools/manual_reference.py --links .private/live/links.txt \
      --out .private/manual-reference --proxy 127.0.0.1:10808 \
      --compare-export-root .private/final-exports
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import os
import re
import sys
import time
import uuid
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote, urlsplit, urlunsplit

import requests

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
FILE_PTR_RE = re.compile(r"^(?:file-service|sediment|file)://([A-Za-z0-9_-]+)")
FILE_ID_RE = re.compile(r"^file_[0-9a-f]{24,}$")
GENERIC_FILE_ID_RE = re.compile(r"\bfile_[0-9a-f]{24,}\b")
SANDBOX_RE = re.compile(r"sandbox:(?://[^\s/)\"']+)?(/[^\s)\"'<>]+)")
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(<[^>\n]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)")
HTML_IMAGE_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"']", re.I)
DATA_URL_RE = re.compile(r"data:([a-zA-Z0-9.+/-]+);base64,([A-Za-z0-9+/=\s]+)")
SENSITIVE_Q = {"sig", "signature", "token", "key", "se", "sp", "sv", "sr", "expires", "expire", "auth", "authorization", "session", "s", "x-amz-signature", "x-amz-credential", "x-amz-security-token"}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def safe_name(name: Optional[str], fallback: str = "file") -> str:
    s = str(name or fallback)
    s = s.replace("\\", "/").split("/")[-1]
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", s).strip(" .")
    return s[:150] or fallback


def canonical_url(u: str) -> str:
    p = urlsplit(u.strip())
    scheme = p.scheme.lower()
    host = (p.hostname or "").lower()
    port = p.port
    netloc = host + (f":{port}" if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)) else "")
    return urlunsplit((scheme, netloc, p.path or "/", p.query, ""))


def redact_url(u: str) -> str:
    try:
        p = urlsplit(u)
    except Exception:
        return "<invalid>"
    host = p.hostname or ""
    netloc = host + (f":{p.port}" if p.port else "")
    q = p.query
    keys = {k.lower() for k, _ in (x.split("=", 1) for x in q.split("&") if x)} if q else set()
    if keys & SENSITIVE_Q or "oaiusercontent.com" in host:
        q = "REDACTED" if q else ""
    return urlunsplit((p.scheme, netloc, p.path, q, ""))


def make_session(proxy: Optional[str], chatgpt: bool) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    if proxy:
        p = proxy if "://" in proxy else "socks5h://" + proxy
        s.proxies = {"http": p, "https": p}
    if chatgpt:
        s.cookies.set("oai-did", str(uuid.uuid4()), domain=".chatgpt.com", path="/")
    return s


def retry_call(fn, attempts: int = 4):
    last = None
    for i in range(1, attempts + 1):
        try:
            return fn()
        except Exception as exc:
            last = exc
            if i < attempts:
                time.sleep(min(6.0, 0.7 * (2 ** (i - 1))))
    raise last  # type: ignore[misc]


# ---------------------------------------------------------------- graph / text
def message_text(msg: dict[str, Any]) -> str:
    c = msg.get("content") if isinstance(msg.get("content"), dict) else {}
    ct = c.get("content_type")
    chunks: list[str] = []
    if ct in ("text", "multimodal_text"):
        for p in c.get("parts") or []:
            if isinstance(p, str):
                chunks.append(p)
            elif isinstance(p, dict) and isinstance(p.get("text"), str) and p["text"]:
                chunks.append(p["text"])
        if not chunks and isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct == "thoughts":
        for t in c.get("thoughts") or []:
            if isinstance(t, dict):
                s = str(t.get("summary") or "").strip()
                b = str(t.get("content") or "").strip()
                if s and b and s != b:
                    chunks.append(f"{s}\n{b}")
                elif b:
                    chunks.append(b)
                elif s:
                    chunks.append(s)
            elif isinstance(t, str) and t:
                chunks.append(t)
        if not chunks and isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct in ("reasoning_recap", "code", "execution_output"):
        if isinstance(c.get("content"), str):
            chunks.append(c["content"])
        if isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct == "tether_quote":
        for k in ("title", "url", "text"):
            if isinstance(c.get(k), str) and c[k]:
                chunks.append(c[k])
    elif ct == "tether_browsing_display":
        for k in ("result", "summary", "title"):
            if isinstance(c.get(k), str) and c[k]:
                chunks.append(c[k])
    else:
        for k in ("text", "content"):
            if isinstance(c.get(k), str) and c[k]:
                chunks.append(c[k])
        for p in c.get("parts") or []:
            if isinstance(p, str):
                chunks.append(p)
    return "\n".join(chunks)


def extract_graph(raw: dict[str, Any]) -> dict[str, Any]:
    mp = raw.get("mapping") or {}
    mapping = {str(k): (v if isinstance(v, dict) else {}) for k, v in mp.items()}
    cur = str(raw.get("current_node")) if raw.get("current_node") is not None else None
    path: list[str] = []
    seen: set[str] = set()
    nid = cur
    while nid and nid in mapping and nid not in seen:
        seen.add(nid); path.append(nid); nid = mapping[nid].get("parent")
        nid = str(nid) if nid is not None else None
    path.reverse()
    records = []
    visible = []
    for nid, node in mapping.items():
        msg = node.get("message")
        if not isinstance(msg, dict):
            records.append({"nodeId": nid, "hasMessage": False, "parent": node.get("parent")})
            continue
        md = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
        c = msg.get("content") if isinstance(msg.get("content"), dict) else {}
        role = (msg.get("author") or {}).get("role") if isinstance(msg.get("author"), dict) else None
        ct = c.get("content_type")
        text = message_text(msg)
        hidden = bool(md.get("is_visually_hidden_from_conversation"))
        preamble = bool(md.get("is_thinking_preamble_message"))
        rec = {
            "nodeId": nid, "hasMessage": True, "parent": node.get("parent"), "role": role, "contentType": ct,
            "content": c, "text": text, "hidden": hidden, "isPreamble": preamble, "recipient": msg.get("recipient"),
            "status": msg.get("status"), "messageId": msg.get("id"), "createTime": msg.get("create_time"),
        }
        records.append(rec)
        if nid in seen and role in ("user", "assistant") and not hidden and not preamble and msg.get("recipient") in (None, "all") and ct in ("text", "multimodal_text"):
            has_image = any(isinstance(p, dict) and p.get("content_type") == "image_asset_pointer" for p in (c.get("parts") or []))
            if text.strip() or has_image:
                visible.append({"nodeId": nid, "role": role, "text": text, "contentType": ct})
    return {
        "totalNodes": len(mapping), "currentNode": cur, "currentPath": path, "pathLength": len(path),
        "offPathNodes": len(mapping) - len(path), "records": records, "visibleMessages": visible,
    }


# ---------------------------------------------------------------- discovery
def discover(raw: dict[str, Any], graph: dict[str, Any], share_id: str) -> dict[str, Any]:
    files: dict[str, dict[str, Any]] = {}
    web: dict[str, dict[str, Any]] = {}
    inline: dict[str, dict[str, Any]] = {}
    sandbox_links: list[dict[str, Any]] = []
    name_to_ids: dict[str, set[str]] = defaultdict(set)
    mapping = raw.get("mapping") or {}

    def add_file(fid: str, *, name: Optional[str] = None, mime: Optional[str] = None, size: Any = None, source: str, node: str):
        if not isinstance(fid, str) or not FILE_ID_RE.match(fid):
            return
        rec = files.setdefault(fid, {"sourceId": fid, "names": [], "mimes": [], "sizes": [], "sources": set(), "nodes": set()})
        if name and name not in rec["names"]:
            rec["names"].append(str(name)); name_to_ids[str(name)].add(fid)
        if mime and mime not in rec["mimes"]:
            rec["mimes"].append(str(mime))
        if isinstance(size, (int, float)):
            rec["sizes"].append(int(size))
        rec["sources"].add(source); rec["nodes"].add(node)

    def add_web(u: str, *, source: str, node: str, role: str = "image", label: Optional[str] = None):
        if not isinstance(u, str):
            return
        u = u.strip()
        if not u.startswith(("http://", "https://")):
            return
        cu = canonical_url(u)
        rec = web.setdefault(cu, {"url": cu, "roles": set(), "sources": set(), "nodes": set(), "labels": []})
        rec["roles"].add(role); rec["sources"].add(source); rec["nodes"].add(node)
        if label and str(label) not in rec["labels"] and len(rec["labels"]) < 8:
            rec["labels"].append(str(label)[:120])

    def add_inline_from_url(data_url: str, node: str):
        m = re.match(r"^data:([^;,]+)?(;base64)?,(.*)$", data_url, re.S)
        if not m:
            return
        mime = m.group(1) or "application/octet-stream"; is_b64 = bool(m.group(2)); payload = m.group(3)
        try:
            raw_b = base64.b64decode(re.sub(r"\s+", "", payload)) if is_b64 else unquote(payload).encode("utf-8")
        except Exception:
            return
        sha = sha256_bytes(raw_b)
        rec = inline.setdefault(sha, {"sha256": sha, "bytes": len(raw_b), "mime": mime, "nodes": set(), "data": raw_b})
        rec["nodes"].add(node)

    media_keys = {"thumbnail_url", "image_url", "content_url"}

    def walk_media(obj: Any, node: str, source: str):
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k in media_keys and isinstance(v, str) and v.startswith(("http://", "https://")):
                    role = "thumbnail" if "thumbnail" in k else ("full" if k == "content_url" else "image")
                    add_web(v, source=source + ":" + k, node=node, role=role)
                elif isinstance(v, (dict, list)):
                    walk_media(v, node, source)
        elif isinstance(obj, list):
            for v in obj:
                walk_media(v, node, source)

    for nid, node in mapping.items():
        msg = node.get("message") or {}
        md = msg.get("metadata") or {}
        c = msg.get("content") or {}
        # attachments
        for a in md.get("attachments") or []:
            if isinstance(a, dict):
                add_file(a.get("id") or a.get("file_id") or "", name=a.get("name") or a.get("file_name"), mime=a.get("mime_type"), size=a.get("size") if a.get("size") is not None else a.get("size_bytes"), source="attachment", node=nid)
        # content references
        for ref in md.get("content_references") or []:
            if not isinstance(ref, dict):
                continue
            if ref.get("type") == "file" and ref.get("id"):
                add_file(ref.get("id"), name=ref.get("name") or ref.get("matched_text"), source="content_reference", node=nid)
            walk_media(ref, nid, f"content_ref:{ref.get('type')}")
        # parts: pointers, media urls, text markdown/html images, data URLs, sandbox links
        for p in c.get("parts") or []:
            if isinstance(p, dict):
                ap = p.get("asset_pointer")
                if isinstance(ap, str):
                    m = FILE_PTR_RE.match(ap)
                    if m:
                        add_file(m.group(1), mime=p.get("mime_type"), size=p.get("size_bytes") or p.get("size"), source="asset_pointer", node=nid)
                for key in ("image_url", "url", "src"):
                    v = p.get(key)
                    if isinstance(v, str) and v.startswith(("http://", "https://")) and (key == "image_url" or p.get("content_type") in ("image", "input_image", "image_url", "video", "audio")):
                        add_web(v, source=f"part:{key}", node=nid, role=str(p.get("content_type") or "image"))
                    elif isinstance(v, str) and v.startswith("data:"):
                        add_inline_from_url(v, nid)
            elif isinstance(p, str):
                for m in MD_IMAGE_RE.finditer(p):
                    t = m.group(2).strip().strip("<>")
                    if t.startswith(("http://", "https://")):
                        add_web(t, source="markdown_image", node=nid, role="image", label=m.group(1))
                    elif t.startswith("data:"):
                        add_inline_from_url(t, nid)
                for m in HTML_IMAGE_RE.finditer(p):
                    t = m.group(1).strip()
                    if t.startswith(("http://", "https://")):
                        add_web(t, source="html_image", node=nid, role="image")
                    elif t.startswith("data:"):
                        add_inline_from_url(t, nid)
                for m in DATA_URL_RE.finditer(p):
                    add_inline_from_url(m.group(0), nid)
                for m in SANDBOX_RE.finditer(p):
                    sb = m.group(0).rstrip(".,;:")
                    sandbox_links.append({"nodeId": nid, "sandboxUrl": sb, "name": os.path.basename(sb.split("?", 1)[0])})
        # execution output images
        agg = md.get("aggregate_result")
        if isinstance(agg, dict):
            for im in agg.get("messages") or []:
                if isinstance(im, dict) and isinstance(im.get("image_url"), str):
                    iu = im["image_url"]
                    m = FILE_PTR_RE.match(iu)
                    if m:
                        add_file(m.group(1), name="code_output_image", mime="image/png", source="execution_output_image", node=nid)
                    elif iu.startswith(("http://", "https://")):
                        add_web(iu, source="execution_output_image", node=nid, role="image")
        # search result thumbnails
        for grp in md.get("search_result_groups") or []:
            if isinstance(grp, dict):
                for e in grp.get("entries") or []:
                    if isinstance(e, dict) and isinstance(e.get("thumbnail_url"), str):
                        add_web(e["thumbnail_url"], source="search_result_thumbnail", node=nid, role="search_thumbnail", label=e.get("title"))
        # generated image widgets
        mdil = md.get("model_dil_v2")
        if isinstance(mdil, dict):
            ad = mdil.get("appData")
            if isinstance(ad, dict):
                containers = []
                if isinstance((ad.get("opGenui") or {}).get("componentResults"), dict):
                    containers.append(ad["opGenui"]["componentResults"])
                for k, v in ad.items():
                    if k != "opGenui" and isinstance(v, dict) and isinstance(v.get("componentResults"), dict):
                        containers.append(v["componentResults"])
                for comps in containers:
                    for cid, cr in comps.items():
                        if not isinstance(cr, dict):
                            continue
                        st = cr.get("state")
                        if not isinstance(st, dict):
                            continue
                        imgs = st.get("images") if isinstance(st.get("images"), list) else ([st["image"]] if isinstance(st.get("image"), dict) else [])
                        for im in imgs:
                            if not isinstance(im, dict):
                                continue
                            if not any(isinstance(im.get(k), str) and im[k].startswith(("http://", "https://")) for k in ("content_url", "thumbnail_url", "image_url")):
                                continue
                            for k, role in (("content_url", "full"), ("thumbnail_url", "thumbnail"), ("image_url", "image")):
                                if isinstance(im.get(k), str) and im[k].startswith(("http://", "https://")):
                                    add_web(im[k], source="widget:" + k, node=nid, role=role, label=im.get("title"))
        # generic top-level metadata image fields (rare)
        for k in ("thumbnail_url", "image_url"):
            if isinstance(md.get(k), str) and md.get(k).startswith(("http://", "https://")):
                add_web(md[k], source="metadata:" + k, node=nid, role="thumbnail" if "thumbnail" in k else "image")

    # Generic safety-net for any real file_<hex> id appearing anywhere in raw JSON.
    raw_text = json.dumps(raw, ensure_ascii=False)
    for fid in set(GENERIC_FILE_ID_RE.findall(raw_text)):
        if fid not in files:
            add_file(fid, source="generic_scan", node="")

    # Sandbox name resolution / reference-only links
    sandbox_refs = []
    seen_sb = set()
    for sb in sandbox_links:
        key = (sb["nodeId"], sb["sandboxUrl"])
        if key in seen_sb:
            continue
        seen_sb.add(key)
        ids = name_to_ids.get(sb["name"], set())
        sandbox_refs.append({**sb, "matchedFileIds": sorted(ids), "referenceOnly": len(ids) == 0})

    for rec in files.values():
        rec["sources"] = sorted(rec["sources"]); rec["nodes"] = sorted(n for n in rec["nodes"] if n)
    for rec in web.values():
        rec["roles"] = sorted(rec["roles"]); rec["sources"] = sorted(rec["sources"]); rec["nodes"] = sorted(n for n in rec["nodes"] if n)
    for rec in inline.values():
        rec["nodes"] = sorted(n for n in rec["nodes"] if n)
    return {"files": files, "web": web, "inline": inline, "sandboxLinks": sandbox_refs}


# ---------------------------------------------------------------- download
def resolve_file(sess: requests.Session, sid: str, fid: str, share_url: str) -> dict[str, Any]:
    url = f"https://chatgpt.com/backend-anon/share/{sid}/file/{fid}"
    try:
        r = retry_call(lambda: sess.get(url, headers={"Accept": "application/json", "Referer": share_url}, timeout=40))
    except Exception as exc:
        return {"status": "failed", "reasonCode": "network_error", "error": type(exc).__name__}
    if r.status_code in (404, 410):
        return {"status": "unavailable", "reasonCode": "file_not_found", "httpStatus": r.status_code}
    if r.status_code in (401, 403):
        return {"status": "unavailable", "reasonCode": "auth_required", "httpStatus": r.status_code}
    if r.status_code != 200:
        return {"status": "failed", "reasonCode": f"http_{r.status_code}", "httpStatus": r.status_code}
    try:
        j = r.json()
    except Exception:
        return {"status": "failed", "reasonCode": "invalid_json", "httpStatus": 200}
    if j.get("status") == "success" and j.get("download_url"):
        return {"status": "success", "downloadUrl": j["download_url"], "name": j.get("file_name"), "mime": j.get("mime_type"), "size": j.get("file_size_bytes"), "httpStatus": 200}
    code = str(j.get("error_code") or "error")
    mapping = {"safety_check_failed": "source_safety_check_failed", "internal_error": "source_internal_error", "not_found": "file_not_found", "shared_conversation_inaccessible": "file_not_found"}
    return {"status": "unavailable", "reasonCode": mapping.get(code, code), "httpStatus": 200}


def download_url(url: str, dest: Path, sess: requests.Session, expected_size: Optional[int] = None) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    last = None
    for attempt in range(1, 4):
        try:
            r = sess.get(url, stream=True, timeout=(20, 120))
            if r.status_code != 200:
                last = f"http_{r.status_code}"
                r.close()
                if r.status_code in (401, 403, 404, 410):
                    return {"ok": False, "reasonCode": last, "httpStatus": r.status_code}
                time.sleep(1.0)
                continue
            h = hashlib.sha256(); n = 0
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(128 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk); h.update(chunk); n += len(chunk)
            r.close()
            if expected_size is not None and n != expected_size:
                last = f"size_mismatch:{expected_size}!={n}"
                continue
            os.replace(tmp, dest)
            return {"ok": True, "bytes": n, "sha256": h.hexdigest(), "reasonCode": None}
        except Exception as exc:
            last = f"{type(exc).__name__}"
            time.sleep(min(5.0, 1.2 * attempt))
    return {"ok": False, "reasonCode": last or "download_failed"}


def extract_share(url: str, out_root: Path, proxy: Optional[str]) -> dict[str, Any]:
    sid = url.rstrip("/").split("/")[-1]
    share_url = f"https://chatgpt.com/share/{sid}"
    d = out_root / sid
    d.mkdir(parents=True, exist_ok=True)
    chat = make_session(proxy, chatgpt=True)
    ext = make_session(proxy, chatgpt=False)
    raw_bytes = b""
    def fetch_raw():
        nonlocal raw_bytes
        r = chat.get(f"https://chatgpt.com/backend-api/share/{sid}", headers={"Accept": "application/json", "Referer": share_url}, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        raw_bytes = r.content
        return r
    retry_call(fetch_raw)
    (d / "raw-share.json").write_bytes(raw_bytes)
    raw = json.loads(raw_bytes.decode("utf-8"))
    graph = extract_graph(raw)
    (d / "manual-graph.json").write_text(json.dumps(graph, ensure_ascii=False, indent=2), encoding="utf-8")
    disc = discover(raw, graph, sid)
    # files: resolve + download
    files_out: dict[str, Any] = {}
    local = {}
    def get_chat():
        if "c" not in local:
            local["c"] = make_session(proxy, chatgpt=True)
        return local["c"]
    def get_ext():
        if "e" not in local:
            local["e"] = make_session(proxy, chatgpt=False)
        return local["e"]
    def process_file(fid: str, rec: dict[str, Any]) -> dict[str, Any]:
        res = resolve_file(get_chat(), sid, fid, share_url)
        item: dict[str, Any] = {
            "sourceId": fid, "names": list(rec["names"]), "mimes": list(rec["mimes"]), "declaredSizes": list(rec["sizes"]),
            "sources": rec["sources"], "nodes": rec["nodes"], "status": res["status"], "reasonCode": res.get("reasonCode"),
            "httpStatus": res.get("httpStatus"), "name": res.get("name"), "mime": res.get("mime"), "size": res.get("size"),
        }
        if res["status"] == "success":
            display_name = (rec["names"][0] if rec["names"] else None) or res.get("name") or fid
            dest = d / "reference-files" / fid / safe_name(display_name, fid)
            expected = res.get("size") if res.get("size") is not None else (rec["sizes"][0] if rec["sizes"] else None)
            dl = download_url(res["downloadUrl"], dest, get_ext(), expected_size=expected)
            if dl["ok"]:
                item.update({"status": "verified", "bytes": dl["bytes"], "sha256": dl["sha256"], "path": dest.relative_to(out_root).as_posix()})
            else:
                item.update({"status": "unavailable", "reasonCode": dl.get("reasonCode") or "download_failed"})
        return item
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(process_file, fid, rec): fid for fid, rec in disc["files"].items()}
        for fut in as_completed(futs):
            it = fut.result(); files_out[it["sourceId"]] = it
    # web media download
    web_out: dict[str, Any] = {}
    def process_web(cu: str, rec: dict[str, Any]) -> dict[str, Any]:
        dest = d / "reference-web" / (hashlib.sha256(cu.encode()).hexdigest()[:16] + ".bin")
        dl = download_url(cu, dest, get_ext())
        item = {"url": cu, "roles": rec["roles"], "sources": rec["sources"], "nodes": rec["nodes"], "status": "verified" if dl["ok"] else "unavailable"}
        if dl["ok"]:
            item.update({"bytes": dl["bytes"], "sha256": dl["sha256"], "path": dest.relative_to(out_root).as_posix()})
        else:
            item["reasonCode"] = dl.get("reasonCode")
        return item
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(process_web, cu, rec): cu for cu, rec in disc["web"].items()}
        for fut in as_completed(futs):
            it = fut.result(); web_out[it["url"]] = it
    # inline files
    inline_out = []
    for sha, rec in sorted(disc["inline"].items()):
        dest = d / "reference-inline" / (sha[:16] + ".bin")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(rec["data"])
        inline_out.append({"sha256": sha, "bytes": rec["bytes"], "mime": rec["mime"], "nodes": rec["nodes"], "path": dest.relative_to(out_root).as_posix()})
    inventory = {
        "schemaVersion": "manual-reference.v1",
        "extractedAt": utc_now(), "shareId": sid, "shareUrl": share_url, "title": raw.get("title"),
        "raw": {"bytes": len(raw_bytes), "sha256": sha256_bytes(raw_bytes), "path": (d / "raw-share.json").relative_to(out_root).as_posix()},
        "graph": {"totalNodes": graph["totalNodes"], "pathLength": graph["pathLength"], "offPathNodes": graph["offPathNodes"], "currentNode": graph["currentNode"],
                  "visibleMessages": len(graph["visibleMessages"]), "contentTypes": dict(Counter(r.get("contentType") for r in graph["records"] if r.get("hasMessage")))},
        "files": [files_out[k] for k in sorted(files_out)],
        "webMedia": [web_out[k] for k in sorted(web_out)],
        "inline": inline_out,
        "sandboxLinks": disc["sandboxLinks"],
    }
    (d / "manual-inventory.json").write_text(json.dumps(inventory, ensure_ascii=False, indent=2), encoding="utf-8")
    return inventory


# ---------------------------------------------------------------- comparison helpers
def canon_text(s: str) -> str:
    s = re.sub(r"\s*_\(file status:.*?\)_", "", s)
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"![\1](X)", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"[\1](X)", s)
    return re.sub(r"\s+", " ", s).strip()


def load_export(export_root: Path, sid: str) -> Optional[Path]:
    found = []
    for d in export_root.iterdir():
        mf = d / "manifest.json"
        if not d.is_dir() or not mf.exists():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            if (m.get("source") or {}).get("shareId") == sid:
                found.append((mf.stat().st_mtime, d))
        except Exception:
            continue
    return sorted(found)[-1][1] if found else None


def compare_export(inv: dict[str, Any], manual_root: Path, exp_dir: Optional[Path]) -> dict[str, Any]:
    sid = inv["shareId"]
    mismatches: list[dict[str, Any]] = []
    res: dict[str, Any] = {"shareId": sid, "title": inv.get("title"), "exportDir": str(exp_dir) if exp_dir else None, "mismatches": mismatches, "status": "fail"}
    if exp_dir is None:
        mismatches.append({"check": "export_found", "detail": "no export directory found for share id"})
        return res
    manifest = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    report = json.loads((exp_dir / "report.json").read_text(encoding="utf-8"))
    conv = json.loads((exp_dir / "conversation.json").read_text(encoding="utf-8"))
    ref_raw = json.loads((manual_root / sid / "raw-share.json").read_text(encoding="utf-8"))
    exp_raw_path = exp_dir / "raw" / "share-response.json"
    exp_raw = json.loads(exp_raw_path.read_text(encoding="utf-8"))
    # raw snapshot self-consistency and semantic equality
    actual_raw_sha = sha256_file(exp_raw_path); actual_raw_bytes = exp_raw_path.stat().st_size
    raw_ok = manifest.get("raw", {}).get("sha256") == actual_raw_sha and manifest.get("raw", {}).get("bytes") == actual_raw_bytes
    def msg_nodes(obj):
        out = {}
        for nid, node in (obj.get("mapping") or {}).items():
            if isinstance(node, dict) and isinstance(node.get("message"), dict):
                m = node["message"]
                out[str(nid)] = {"role": (m.get("author") or {}).get("role"), "content": m.get("content")}
        return out
    rn, en = msg_nodes(ref_raw), msg_nodes(exp_raw)
    semantic_ok = set(rn) == set(en) and all(rn[k] == en[k] for k in rn) and ref_raw.get("conversation_id") == exp_raw.get("conversation_id") and ref_raw.get("current_node") == exp_raw.get("current_node")
    if not raw_ok:
        mismatches.append({"check": "raw_snapshot_consistency", "expectedBytes": manifest.get("raw", {}).get("bytes"), "actualBytes": actual_raw_bytes, "expectedSha": manifest.get("raw", {}).get("sha256"), "actualSha": actual_raw_sha})
    if not semantic_ok:
        mismatches.append({"check": "raw_snapshot_semantic", "missingNodes": sorted(set(rn) - set(en))[:5], "extraNodes": sorted(set(en) - set(rn))[:5], "contentDiff": [k for k in set(rn) & set(en) if rn[k] != en[k]][:5]})
    # conversation structure + normalized content
    conv_nodes = conv.get("nodes") or {}
    raw_mp = {str(k): (v if isinstance(v, dict) else {}) for k, v in (ref_raw.get("mapping") or {}).items()}
    ref_msg_ids = {nid for nid, n in raw_mp.items() if isinstance(n.get("message"), dict)}
    exp_msg_ids = {nid for nid, n in conv_nodes.items() if isinstance(n.get("content"), dict)}
    missing_msg = sorted(ref_msg_ids - exp_msg_ids); extra_msg = sorted(exp_msg_ids - ref_msg_ids)
    content_diff = []
    for nid in sorted(ref_msg_ids & exp_msg_ids):
        if (raw_mp[nid].get("message") or {}).get("content") != (conv_nodes[nid] or {}).get("content"):
            content_diff.append(nid)
    path = []
    seen = set(); cur = ref_raw.get("current_node"); cur = str(cur) if cur is not None else None
    while cur and cur in raw_mp and cur not in seen:
        seen.add(cur); path.append(cur); cur = raw_mp[cur].get("parent"); cur = str(cur) if cur is not None else None
    path.reverse()
    conv_counts = (conv.get("conversation") or {}).get("counts") or {}
    struct_ok = (len(raw_mp) == conv_counts.get("totalNodes") == len(conv_nodes) and len(path) == conv_counts.get("currentPathNodes") and not missing_msg and not extra_msg and not content_diff)
    if not struct_ok:
        mismatches.append({"check": "conversation_structure", "refNodes": len(raw_mp), "expNodes": len(conv_nodes), "refPath": len(path), "expPathCount": conv_counts.get("currentPathNodes"), "missingMsg": missing_msg[:5], "extraMsg": extra_msg[:5], "contentDiff": content_diff[:5]})
    # visible + full markdown text presence
    vis_md = (exp_dir / "conversation.visible.md").read_text(encoding="utf-8", errors="replace") if (exp_dir / "conversation.visible.md").exists() else ""
    full_md = (exp_dir / "conversation.md").read_text(encoding="utf-8", errors="replace") if (exp_dir / "conversation.md").exists() else ""
    vis_c, full_c = canon_text(vis_md), canon_text(full_md)
    graph = extract_graph(ref_raw)
    missing_vis = []
    for vm in graph["visibleMessages"]:
        c = canon_text(vm["text"])
        if not c:
            continue
        chunks = [c[:110], c[-70:]] if len(c) >= 160 else [c[:max(20, len(c) // 2)]]
        for ch in chunks:
            if ch and ch not in vis_c:
                missing_vis.append({"nodeId": vm["nodeId"], "chunk": ch[:80]}); break
    # full md: check every message text + thought/tool text
    missing_full = []
    for rec in graph["records"]:
        if not rec.get("hasMessage"):
            continue
        c = canon_text(rec.get("text") or "")
        if not c:
            continue
        ch = c[:120] if len(c) >= 40 else c
        if ch and ch not in full_c:
            missing_full.append({"nodeId": rec["nodeId"], "contentType": rec.get("contentType"), "chunk": ch[:80]})
    if missing_vis:
        mismatches.append({"check": "visible_markdown_text", "missingCount": len(missing_vis), "sample": missing_vis[:5]})
    if missing_full:
        mismatches.append({"check": "full_markdown_text", "missingCount": len(missing_full), "sample": missing_full[:5]})
    # files
    man_assets = manifest.get("assets") or []
    by_fid = {a.get("sourceId"): a for a in man_assets if a.get("sourceId")}
    file_rows = []
    for f in inv["files"]:
        a = by_fid.get(f["sourceId"])
        row = {"sourceId": f["sourceId"], "name": f["names"][0] if f["names"] else f.get("name"), "refStatus": f["status"], "refBytes": f.get("bytes"), "refSha256": f.get("sha256"), "expStatus": a.get("status") if a else None, "expBytes": a.get("sizeActual") if a else None, "expSha256": a.get("sha256") if a else None, "result": "matched"}
        if a is None:
            row["result"] = "missing_in_export"; mismatches.append({"check": "file_missing_in_manifest", "sourceId": f["sourceId"], "name": row["name"]}); file_rows.append(row); continue
        # name check (allow endpoint-resolved name too)
        if row["name"]:
            exp_names = set([a.get("originalName")] + list(a.get("names") or []) + [a.get("resolvedName") if a.get("resolvedName") else None])
            if row["name"] not in exp_names and (not a.get("originalName")):
                row["result"] = "name_mismatch"; mismatches.append({"check": "file_name_mismatch", "sourceId": f["sourceId"], "expected": row["name"], "actual": a.get("originalName")})
        if f["status"] == "verified":
            sp = a.get("storagePath"); p = (exp_dir / sp) if sp else None
            ok = (a.get("status") == "verified" and a.get("sizeActual") == f["bytes"] and a.get("sha256") == f["sha256"] and a.get("mimeDetected") and p is not None and p.exists() and sha256_file(p) == f["sha256"])
            if not ok:
                row["result"] = "mismatch"; mismatches.append({"check": "file_content_mismatch", "sourceId": f["sourceId"], "expected": {"status": "verified", "bytes": f["bytes"], "sha256": f["sha256"]}, "actual": {"status": a.get("status"), "bytes": a.get("sizeActual"), "sha256": a.get("sha256"), "storagePath": sp}})
        else:
            ok = a.get("status") == "unavailable" and not a.get("storagePath")
            if ok:
                row["result"] = "unavailable_at_source"
            else:
                row["result"] = "mismatch"; mismatches.append({"check": "file_unavailable_mismatch", "sourceId": f["sourceId"], "expected": {"status": "unavailable", "reasonCode": f.get("reasonCode")}, "actual": {"status": a.get("status"), "reasonCode": a.get("reasonCode"), "storagePath": a.get("storagePath")}})
        file_rows.append(row)
    ref_fids = {f["sourceId"] for f in inv["files"]}
    extra_fids = sorted(set(by_fid) - ref_fids)
    if extra_fids:
        mismatches.append({"check": "extra_file_assets_in_manifest", "count": len(extra_fids), "sample": extra_fids[:5]})
    # web media
    web_by_url = {}
    for a in man_assets:
        if a.get("category") == "web_media" and a.get("sourceUrl"):
            web_by_url[canonical_url(a["sourceUrl"])] = a
    web_rows = []
    for w in inv["webMedia"]:
        cu = canonical_url(w["url"]); a = web_by_url.get(cu)
        row = {"url": redact_url(cu), "refStatus": w["status"], "refBytes": w.get("bytes"), "refSha256": w.get("sha256"), "expStatus": a.get("status") if a else None, "expBytes": a.get("sizeActual") if a else None, "expSha256": a.get("sha256") if a else None, "result": "matched"}
        if a is None:
            row["result"] = "missing_in_export"; mismatches.append({"check": "web_media_missing_in_manifest", "url": redact_url(cu)}); web_rows.append(row); continue
        if w["status"] == "verified":
            sp = a.get("storagePath"); p = (exp_dir / sp) if sp else None
            ok = a.get("status") == "verified" and a.get("sha256") == w["sha256"] and a.get("sizeActual") == w["bytes"] and p is not None and p.exists() and sha256_file(p) == w["sha256"]
            if not ok:
                row["result"] = "mismatch"; mismatches.append({"check": "web_media_mismatch", "url": redact_url(cu), "expected": {"bytes": w["bytes"], "sha256": w["sha256"]}, "actual": {"status": a.get("status"), "bytes": a.get("sizeActual"), "sha256": a.get("sha256")}})
        else:
            ok = a.get("status") == "unavailable" and not a.get("storagePath")
            row["result"] = "unavailable_at_source" if ok else "mismatch"
            if not ok:
                mismatches.append({"check": "web_media_unavailable_mismatch", "url": redact_url(cu), "actual": a.get("status")})
        web_rows.append(row)
    ref_urls = {canonical_url(w["url"]) for w in inv["webMedia"]}
    extra_urls = sorted(set(web_by_url) - ref_urls)
    if extra_urls:
        mismatches.append({"check": "extra_web_media_in_manifest", "count": len(extra_urls), "sample": [redact_url(u) for u in extra_urls[:5]]})
    # inline data
    man_inline = sorted(a.get("sha256") for a in man_assets if a.get("category") == "inline" and a.get("status") == "verified")
    ref_inline = sorted(i["sha256"] for i in inv["inline"])
    if man_inline != ref_inline:
        mismatches.append({"check": "inline_assets_mismatch", "expected": [s[:12] for s in ref_inline], "actual": [str(s)[:12] for s in man_inline]})
    # sandbox reference-only
    ref_only_expected = {s["name"] for s in inv["sandboxLinks"] if s.get("referenceOnly")}
    ref_only_actual = {a.get("originalName") for a in man_assets if a.get("status") == "reference_only"}
    if not ref_only_expected.issubset(ref_only_actual):
        mismatches.append({"check": "sandbox_reference_only_missing", "expected": sorted(ref_only_expected), "actual": sorted(x for x in ref_only_actual if x)})
    # report consistency + result status rule
    status_counts = Counter(a.get("status") for a in man_assets)
    rc = report.get("counts") or {}
    if rc.get("assetsTotal") != len(man_assets) or rc.get("assetsVerified") != status_counts.get("verified", 0) or rc.get("assetsUnavailable") != status_counts.get("unavailable", 0) or rc.get("assetsReferenceOnly") != status_counts.get("reference_only", 0) or rc.get("assetsFailed") != status_counts.get("failed", 0):
        mismatches.append({"check": "report_counts_vs_manifest", "report": {k: rc.get(k) for k in ("assetsTotal", "assetsVerified", "assetsUnavailable", "assetsReferenceOnly", "assetsFailed")}, "manifest": dict(status_counts)})
    expected_status = "complete_within_discovered_scope" if (status_counts.get("verified", 0) == len(man_assets)) else "partial"
    if report.get("resultStatus") != expected_status:
        mismatches.append({"check": "result_status", "expected": expected_status, "actual": report.get("resultStatus")})
    # checksums.sha256 independent verification
    chk = exp_dir / "checksums.sha256"
    bad_chk = []
    if not chk.exists():
        mismatches.append({"check": "checksums_missing"})
    else:
        listed = set()
        for line in chk.read_text(encoding="utf-8").splitlines():
            m = re.match(r"^([0-9a-fA-F]{64})  (.+)$", line)
            if not m:
                continue
            digest, rel = m.group(1).lower(), m.group(2); listed.add(rel)
            p = exp_dir / rel
            if not p.exists() or sha256_file(p) != digest:
                bad_chk.append(rel)
        if bad_chk:
            mismatches.append({"check": "checksums_mismatch", "sample": bad_chk[:8]})
    # ZIP vs folder
    zip_path = exp_dir.parent / (exp_dir.name + ".zip")
    zinfo = {"found": zip_path.exists()}
    if zip_path.exists():
        try:
            with zipfile.ZipFile(zip_path) as zf:
                znames = {n for n in zf.namelist() if not n.endswith("/")}
                folder = {}
                for root_d, dirs, files_ in os.walk(exp_dir):
                    dirs[:] = [x for x in dirs if x not in (".state", ".work")]
                    for f in files_:
                        p = Path(root_d) / f; folder[p.relative_to(exp_dir).as_posix()] = p
                miss_zip = sorted(set(folder) - znames); extra_zip = sorted(znames - set(folder))
                differ = [rel for rel in sorted(set(folder) & znames) if sha256_file(folder[rel]) != sha256_bytes(zf.read(rel))]
                zinfo.update({"ok": not miss_zip and not extra_zip and not differ, "entries": len(znames), "missing": miss_zip[:5], "extra": extra_zip[:5], "different": differ[:5]})
                if not zinfo["ok"]:
                    mismatches.append({"check": "zip_integrity", "detail": zinfo})
        except Exception as exc:
            zinfo["ok"] = False; mismatches.append({"check": "zip_open_failed", "error": f"{type(exc).__name__}: {exc}"})
    else:
        mismatches.append({"check": "zip_missing", "expected": str(zip_path)})
    res.update({
        "status": "pass" if not mismatches else "fail",
        "raw": {"refBytes": inv["raw"]["bytes"], "refSha256": inv["raw"]["sha256"], "expBytes": actual_raw_bytes, "expSha256": actual_raw_sha, "consistent": raw_ok, "semanticEqual": semantic_ok, "note": "live Share API has volatile fields; raw bytes are per-request, semantic message equality compared"},
        "messages": {"visibleExpected": len(graph["visibleMessages"]), "visibleMissing": len(missing_vis), "fullTextNodes": len([r for r in graph["records"] if r.get("hasMessage") and (r.get("text") or "").strip()]), "fullMissing": len(missing_full)},
        "nodes": {"refTotal": len(raw_mp), "refPath": len(path), "expTotal": conv_counts.get("totalNodes"), "expPath": conv_counts.get("currentPathNodes"), "offPath": len(raw_mp) - len(path)},
        "files": {"refIdentities": len(inv["files"]), "refDownloaded": sum(1 for f in inv["files"] if f["status"] == "verified"), "matchedDownloaded": sum(1 for r in file_rows if r["refStatus"] == "verified" and r["result"] == "matched"), "unavailableAtSource": sum(1 for f in inv["files"] if f["status"] != "verified"), "rows": file_rows},
        "webMedia": {"refUrls": len(inv["webMedia"]), "refDownloaded": sum(1 for w in inv["webMedia"] if w["status"] == "verified"), "matchedDownloaded": sum(1 for r in web_rows if r["refStatus"] == "verified" and r["result"] == "matched"), "unavailableAtSource": sum(1 for w in inv["webMedia"] if w["status"] != "verified"), "rows": web_rows},
        "inline": {"refCount": len(ref_inline), "matched": man_inline == ref_inline},
        "sandbox": {"expectedReferenceOnly": sorted(ref_only_expected), "actualReferenceOnly": sorted(x for x in ref_only_actual if x)},
        "report": {"resultStatus": report.get("resultStatus"), "counts": rc, "checksumsBad": bad_chk[:8]},
        "zip": zinfo,
        "exportDir": str(exp_dir),
    })
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--links", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--compare-export-root", default=None)
    ap.add_argument("--only", action="append", default=[])
    args = ap.parse_args()
    links = [l.strip() for l in Path(args.links).read_text(encoding="utf-8-sig").splitlines() if l.strip() and not l.strip().startswith("#")]
    if args.only:
        links = [l for l in links if l.rstrip("/").split("/")[-1] in set(args.only)]
    out_root = Path(args.out); out_root.mkdir(parents=True, exist_ok=True)
    exp_root = Path(args.compare_export_root) if args.compare_export_root else None
    results = []
    for i, url in enumerate(links, 1):
        sid = url.rstrip("/").split("/")[-1]
        print(f"[manual] {i}/{len(links)} fetching & extracting {sid} ...", file=sys.stderr, flush=True)
        inv_path = out_root / sid / "manual-inventory.json"
        if inv_path.exists():
            inv = json.loads(inv_path.read_text(encoding="utf-8"))
            print(f"[manual] {sid}: reusing existing manual reference", file=sys.stderr, flush=True)
        else:
            inv = extract_share(url, out_root, args.proxy)
            print(f"[manual] {sid}: files={len(inv['files'])} verified={sum(1 for f in inv['files'] if f['status']=='verified')} web={len(inv['webMedia'])} verified={sum(1 for w in inv['webMedia'] if w['status']=='verified')} inline={len(inv['inline'])} sandbox={len(inv['sandboxLinks'])}", file=sys.stderr, flush=True)
        if exp_root is not None:
            c = compare_export(inv, out_root, load_export(exp_root, sid))
            (out_root / sid / "comparison.json").write_text(json.dumps(c, ensure_ascii=False, indent=2), encoding="utf-8")
            results.append(c)
            print(f"[compare] {sid}: {c['status']} mismatches={len(c['mismatches'])}", file=sys.stderr, flush=True)
    if exp_root is not None:
        summary = {"schemaVersion": "manual-compare.v1", "generatedAt": utc_now(), "allPassed": all(r["status"] == "pass" for r in results), "results": results}
        (out_root / "comparison-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = ["# Manual independent reference vs GPT-Full-Exporter", "", "| Link | Title | Visible msgs ref/missing | Nodes ref/exp | Files ref/verified/matched/unavail | Web ref/verified/matched/unavail | Inline | ZIP | Mismatches | Status |", "|---|---|---|---|---|---|---|---|---|---|"]
        for idx, r in enumerate(results, 1):
            m, n, f, w = r["messages"], r["nodes"], r["files"], r["webMedia"]
            lines.append(f"| {idx}. `{r['shareId']}` | {str(r.get('title') or '').strip()[:40]} | {m['visibleExpected']}/{m['visibleMissing']} | {n['refTotal']}/{n['expTotal']} | {f['refIdentities']}/{f['refDownloaded']}/{f['matchedDownloaded']}/{f['unavailableAtSource']} | {w['refUrls']}/{w['refDownloaded']}/{w['matchedDownloaded']}/{w['unavailableAtSource']} | {r['inline']['refCount']} | {r['zip'].get('ok')} | {len(r['mismatches'])} | {r['status']} |")
        lines.append("")
        for idx, r in enumerate(results, 1):
            lines.append(f"## {idx}. {str(r.get('title') or '').strip()} — `{r['shareId']}`")
            lines.append("")
            lines.append(f"- Status: **{r['status']}**; mismatches: {len(r['mismatches'])}")
            lines.append(f"- Raw: ref {r['raw']['refBytes']} bytes / `{r['raw']['refSha256'][:16]}…`; export {r['raw']['expBytes']} bytes / `{r['raw']['expSha256'][:16]}…`; consistent={r['raw']['consistent']}; semanticEqual={r['raw']['semanticEqual']}")
            lines.append(f"- Messages: visible expected {r['messages']['visibleExpected']}, missing {r['messages']['visibleMissing']}; full text nodes {r['messages']['fullTextNodes']}, missing {r['messages']['fullMissing']}")
            lines.append(f"- Nodes: ref total/path {r['nodes']['refTotal']}/{r['nodes']['refPath']}; export total/path {r['nodes']['expTotal']}/{r['nodes']['expPath']}; off-path {r['nodes']['offPath']}")
            lines.append(f"- Files: ref identities {r['files']['refIdentities']}, ref downloaded {r['files']['refDownloaded']}, matched {r['files']['matchedDownloaded']}, unavailable at source {r['files']['unavailableAtSource']}")
            for row in r["files"]["rows"]:
                lines.append(f"  - `{row['sourceId']}` {row['name'] or ''}: ref={row['refStatus']} bytes={row.get('refBytes')} sha=`{str(row.get('refSha256'))[:16]}…`; export={row['expStatus']} bytes={row.get('expBytes')} sha=`{str(row.get('expSha256'))[:16]}…`; **{row['result']}**")
            if r["webMedia"]["refUrls"]:
                lines.append(f"- Web media: ref {r['webMedia']['refUrls']}, ref downloaded {r['webMedia']['refDownloaded']}, matched {r['webMedia']['matchedDownloaded']}, unavailable at source {r['webMedia']['unavailableAtSource']}")
                for row in r["webMedia"]["rows"][:10]:
                    lines.append(f"  - {row['url']}: ref={row['refStatus']} bytes={row.get('refBytes')}; export={row['expStatus']} bytes={row.get('expBytes')}; **{row['result']}**")
                if len(r["webMedia"]["rows"]) > 10:
                    lines.append(f"  - … {len(r['webMedia']['rows']) - 10} more web-media rows in comparison-summary.json")
            if r["inline"]["refCount"]:
                lines.append(f"- Inline: ref {r['inline']['refCount']}, matched={r['inline']['matched']}")
            if r["sandbox"]["expectedReferenceOnly"]:
                lines.append(f"- Sandbox reference-only: {r['sandbox']['expectedReferenceOnly']} (export: {r['sandbox']['actualReferenceOnly']})")
            if r["mismatches"]:
                lines.append("- Mismatches:")
                for mm in r["mismatches"]:
                    lines.append(f"  - `{mm.get('check')}`: {json.dumps({k: v for k, v in mm.items() if k != 'check'}, ensure_ascii=False)[:300]}")
            lines.append("")
        (out_root / "comparison-summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\n[compare] allPassed={summary['allPassed']} ({sum(1 for r in results if r['status']=='pass')}/{len(results)})", file=sys.stderr)
        return 0 if summary["allPassed"] else 2
    return 0


if __name__ == "__main__":
    try:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
    except Exception:
        pass
    raise SystemExit(main())
