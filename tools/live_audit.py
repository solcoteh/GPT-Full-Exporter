#!/usr/bin/env python3
"""Independent live reference audit for GPT-Full-Exporter.

This tool intentionally does NOT import gpt_full_exporter. It independently
acquires the public share JSON and file/media bytes, builds its own expected
inventory, and compares it row-by-row with an exported archive on disk.

Usage (private data stays in ignored .private/):
  python tools/live_audit.py --links .private/live/links.txt \
      --export-root .private/exports --out .private/audit \
      --proxy socks5h://127.0.0.1:10808
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

import requests

try:
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding="utf-8", errors="replace")
except Exception:
    pass

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
FILE_ID_RE = re.compile(r"^file_[A-Za-z0-9_-]+$")
POINTER_RE = re.compile(r"^(?:file-service|sediment|file)://([A-Za-z0-9_-]+)")
SANDBOX_RE = re.compile(r"sandbox:(?://[^\s/)\"']+)?(/[^\s)\"'<>]+)")
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(<[^>\n]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)")
HTML_IMG_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.IGNORECASE)
SENSITIVE_KEYS = {"sig", "signature", "token", "key", "se", "sp", "sv", "sr", "skoid", "sktid", "skt", "ske", "sks", "skv", "scid", "st", "spr", "expires", "expire", "auth", "authorization", "session", "s"}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        while True:
            b = fh.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def clean_url(u: str) -> str:
    u = u.strip().strip("<>").strip()
    while u and u[-1] in ".,;:!?":
        u = u[:-1]
    while u.endswith(")") and u.count(")") > u.count("("):
        u = u[:-1]
    while u.endswith("]") and u.count("]") > u.count("["):
        u = u[:-1]
    return u


def canonical_url(u: str) -> str:
    p = urlsplit(u)
    scheme = p.scheme.lower()
    host = (p.hostname or "").lower()
    port = p.port
    netloc = host
    if port and not ((scheme == "https" and port == 443) or (scheme == "http" and port == 80)):
        netloc = f"{host}:{port}"
    return f"{scheme}://{netloc}{p.path or '/'}" + (("?" + p.query) if p.query else "")


def redact_url(u: str) -> str:
    p = urlsplit(u)
    host = p.hostname or ""
    netloc = host + (":" + str(p.port) if p.port else "")
    if p.username or p.password:
        netloc = "***@" + netloc
    q = p.query
    keys = {k.lower() for k, _ in (x.split("=", 1) for x in q.split("&") if x)} if q else set()
    if keys & SENSITIVE_KEYS or "oaiusercontent.com" in host:
        q = "REDACTED" if q else ""
    return f"{p.scheme}://{netloc}{p.path}" + (("?" + q) if q else "")


def fid_from_pointer(p: Any) -> Optional[str]:
    if not isinstance(p, str):
        return None
    if FILE_ID_RE.match(p.strip()):
        return p.strip()
    m = POINTER_RE.match(p.strip())
    if m:
        return m.group(1)
    if p.strip().startswith(("file-service://", "sediment://")):
        return re.sub(r"^[a-z-]+://", "", p.strip()).split("?", 1)[0] or None
    return None


def make_session(proxy: Optional[str], chatgpt: bool = False, did: Optional[str] = None) -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    if proxy:
        s.proxies = {"http": proxy, "https": proxy}
    if chatgpt:
        s.cookies.set("oai-did", did or str(uuid.uuid4()), domain=".chatgpt.com", path="/")
    return s


def retry_request(fn, attempts: int = 4, cancel: Optional[threading.Event] = None):
    last = None
    for i in range(1, attempts + 1):
        if cancel is not None and cancel.is_set():
            return None
        try:
            return fn()
        except Exception as e:
            last = e
            if i < attempts:
                time.sleep(min(8, 0.8 * (2 ** (i - 1))))
    return None


def extract_reference(raw: dict[str, Any], share_id: str) -> dict[str, Any]:
    """Independent structural inventory (files, web media, sandbox links, counts)."""
    mp = raw.get("mapping") or {}
    file_ids: dict[str, dict[str, Any]] = {}
    web_urls: dict[str, dict[str, Any]] = {}
    sandbox_links: list[dict[str, Any]] = []
    name_to_ids: dict[str, set[str]] = defaultdict(set)

    def add_fid(fid: Any, *, name: Optional[str], mime: Optional[str], size: Any, category: str, node: str, src: str):
        if not isinstance(fid, str) or not (FILE_ID_RE.match(fid) or re.match(r"^[A-Za-z0-9_-]{6,128}$", fid)):
            return
        rec = file_ids.setdefault(fid, {"id": fid, "names": [], "mimes": [], "sizes": [], "categories": set(), "nodes": set(), "sources": set()})
        if name and name not in rec["names"]:
            rec["names"].append(name)
            name_to_ids[name].add(fid)
        if mime and mime not in rec["mimes"]:
            rec["mimes"].append(mime)
        if isinstance(size, (int, float)):
            rec["sizes"].append(int(size))
        elif isinstance(size, str) and size.isdigit():
            rec["sizes"].append(int(size))
        rec["categories"].add(category)
        rec["nodes"].add(node)
        rec["sources"].add(src)

    def add_web(u: str, *, source: str, node: str, role: str = "image", label: Optional[str] = None):
        if not isinstance(u, str) or not u.strip().lower().startswith(("http://", "https://")):
            return
        cu = canonical_url(clean_url(u))
        rec = web_urls.setdefault(cu, {"url": cu, "source": source, "nodes": set(), "roles": set(), "labels": []})
        rec["nodes"].add(node)
        rec["roles"].add(role)
        if label and label not in rec["labels"]:
            rec["labels"].append(str(label)[:120])

    # Graph path for message role context
    mapping = {str(k): (v if isinstance(v, dict) else {}) for k, v in mp.items()}

    for nid, node in mapping.items():
        msg = node.get("message") or {}
        md = msg.get("metadata") or {}
        content = msg.get("content") or {}
        role = (msg.get("author") or {}).get("role")
        # attachments
        for a in md.get("attachments") or []:
            if not isinstance(a, dict):
                continue
            fid = a.get("id") or a.get("file_id") or a.get("fileId")
            add_fid(fid, name=a.get("name") or a.get("file_name"), mime=a.get("mime_type"), size=a.get("size") if a.get("size") is not None else a.get("size_bytes"), category="uploaded" if (a.get("source") == "local" or role == "user") else "generated", node=nid, src="attachment")
        # content references
        for ref in md.get("content_references") or []:
            if not isinstance(ref, dict):
                continue
            rtype = ref.get("type")
            if rtype == "file" and ref.get("id"):
                add_fid(ref.get("id"), name=ref.get("name") or ref.get("matched_text"), mime=None, size=None, category="generated", node=nid, src="content_reference")
            # nested media extraction (explicit keys)
            def walk(obj: Any):
                if isinstance(obj, dict):
                    for k, v in obj.items():
                        if k in ("thumbnail_url", "image_url") and isinstance(v, str) and v.startswith(("http://", "https://")):
                            add_web(v, source=f"content_reference:{rtype}:{k}", node=nid, role="thumbnail" if k == "thumbnail_url" else "image")
                        elif k == "images" and isinstance(v, list):
                            for it in v:
                                if isinstance(it, dict):
                                    for kk, rl in (("content_url", "full"), ("thumbnail_url", "thumbnail"), ("image_url", "image"), ("url", "image")):
                                        if isinstance(it.get(kk), str) and it[kk].startswith(("http://", "https://")):
                                            add_web(it[kk], source=f"content_reference:{rtype}:images", node=nid, role=rl)
                                elif isinstance(it, str) and it.startswith(("http://", "https://")):
                                    add_web(it, source=f"content_reference:{rtype}:images", node=nid, role="image")
                        elif isinstance(v, (dict, list)):
                            walk(v)
                elif isinstance(obj, list):
                    for it in obj:
                        if isinstance(it, (dict, list)):
                            walk(it)
            # Only nested items/media; avoid treating arbitrary "url" webpage fields as media.
            for key in ("items", "sources", "images"):
                if key in ref:
                    walk({key: ref[key]})
        # parts
        for p in content.get("parts") or []:
            if isinstance(p, dict):
                ap = p.get("asset_pointer")
                if isinstance(ap, str):
                    fid = fid_from_pointer(ap)
                    if fid:
                        add_fid(fid, name=None, mime=p.get("mime_type"), size=p.get("size_bytes") or p.get("size"), category="uploaded" if role == "user" else "generated", node=nid, src="part_asset_pointer")
                for key, role_hint in (("image_url", "image"), ("src", "image")):
                    v = p.get(key)
                    if isinstance(v, str) and v.startswith(("http://", "https://")):
                        add_web(v, source=f"part:{key}", node=nid, role=role_hint)
            elif isinstance(p, str):
                for m in MD_IMAGE_RE.finditer(p):
                    t = clean_url(m.group(2))
                    if t.startswith(("http://", "https://")):
                        add_web(t, source="markdown_image", node=nid, role="image", label=m.group(1))
                    elif t.startswith("sandbox:"):
                        sb = t
                        sandbox_links.append({"nodeId": nid, "sandboxUrl": clean_url(sb), "name": os.path.basename(sb.split("?", 1)[0]), "source": "markdown_image"})
                for m in HTML_IMG_RE.finditer(p):
                    t = clean_url(m.group(1))
                    if t.startswith(("http://", "https://")):
                        add_web(t, source="html_image", node=nid, role="image")
                for m in SANDBOX_RE.finditer(p):
                    sb = m.group(0)
                    sandbox_links.append({"nodeId": nid, "sandboxUrl": clean_url(sb), "name": os.path.basename(clean_url(sb).split("?", 1)[0]), "source": "text"})
            # non-image structured parts with URL
            if isinstance(p, dict):
                v = p.get("url")
                if isinstance(v, str) and v.startswith(("http://", "https://")) and p.get("content_type") in ("image", "input_image", "image_url", "video", "audio"):
                    add_web(v, source="part:url", node=nid, role=str(p.get("content_type")))
        # execution output aggregate images
        agg = md.get("aggregate_result")
        if isinstance(agg, dict):
            for im in agg.get("messages") or []:
                if isinstance(im, dict) and im.get("image_url"):
                    iu = im.get("image_url")
                    if isinstance(iu, str):
                        fid = fid_from_pointer(iu)
                        if fid:
                            add_fid(fid, name="code_output_image", mime="image/png", size=None, category="generated", node=nid, src="execution_output_image")
                        elif iu.startswith(("http://", "https://")):
                            add_web(iu, source="execution_output_image", node=nid, role="image")
        # search_result_groups thumbnails
        for grp in md.get("search_result_groups") or []:
            if not isinstance(grp, dict):
                continue
            for e in grp.get("entries") or []:
                if isinstance(e, dict) and isinstance(e.get("thumbnail_url"), str):
                    add_web(e["thumbnail_url"], source="search_result_thumbnail", node=nid, role="search_thumbnail", label=e.get("title"))
        # generated image widgets in model_dil_v2.appData.opGenui.componentResults
        mdil = md.get("model_dil_v2")
        if isinstance(mdil, dict):
            ad = mdil.get("appData")
            if isinstance(ad, dict):
                containers = [((ad.get("opGenui") or {}).get("componentResults"))]
                for k, v in ad.items():
                    if k != "opGenui" and isinstance(v, dict) and isinstance(v.get("componentResults"), dict):
                        containers.append(v.get("componentResults"))
                for comps in containers:
                    if not isinstance(comps, dict):
                        continue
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
                            for key, role_h in (("content_url", "full"), ("thumbnail_url", "thumbnail"), ("image_url", "image")):
                                if isinstance(im.get(key), str) and im[key].startswith(("http://", "https://")):
                                    add_web(im[key], source=f"widget:{key}", node=nid, role=role_h, label=im.get("title"))
        # explicit top-level metadata media fields (rare)
        for key, role_h in (("thumbnail_url", "thumbnail"), ("image_url", "image")):
            if isinstance(md.get(key), str) and md[key].startswith(("http://", "https://")):
                add_web(md[key], source=f"metadata:{key}", node=nid, role=role_h)

    # sandbox resolution independent approximation: by same-name unique candidate
    sandbox_only_paths: dict[str, dict[str, Any]] = {}
    for sb in sandbox_links:
        name = sb["name"]
        candidates = name_to_ids.get(name, set())
        # If exactly one file identity has that basename, sandbox refers to it.
        if len(candidates) == 1:
            continue
        if len(candidates) == 0:
            path = sb["sandboxUrl"][len("sandbox:"):]
            if path.startswith("//"):
                parts = path[2:].split("/", 1)
                path = "/" + parts[1] if len(parts) > 1 else "/"
            rec = sandbox_only_paths.setdefault(path, {"path": path, "name": name, "sandboxUrls": [], "nodes": []})
            if sb["sandboxUrl"] not in rec["sandboxUrls"]:
                rec["sandboxUrls"].append(sb["sandboxUrl"])
            if sb["nodeId"] not in rec["nodes"]:
                rec["nodes"].append(sb["nodeId"])
        else:
            # ambiguous same-name identities: exporter keeps sandbox-only reference
            path = sb["sandboxUrl"][len("sandbox:"):]
            if path.startswith("//"):
                parts = path[2:].split("/", 1)
                path = "/" + parts[1] if len(parts) > 1 else "/"
            rec = sandbox_only_paths.setdefault(path, {"path": path, "name": name, "sandboxUrls": [], "nodes": []})
            if sb["sandboxUrl"] not in rec["sandboxUrls"]:
                rec["sandboxUrls"].append(sb["sandboxUrl"])
            if sb["nodeId"] not in rec["nodes"]:
                rec["nodes"].append(sb["nodeId"])
    return {"file_ids": file_ids, "web_urls": web_urls, "sandbox": sandbox_links, "sandbox_only": sandbox_only_paths}


def resolve_file(sess_chat: requests.Session, sid: str, fid: str, share_url: str) -> dict[str, Any]:
    url = f"https://chatgpt.com/backend-anon/share/{sid}/file/{fid}"
    def do():
        r = sess_chat.get(url, headers={"Accept": "application/json", "Referer": share_url}, timeout=40)
        return r
    r = retry_request(do)
    if r is None:
        return {"fid": fid, "status": "failed", "reasonCode": "network_error"}
    if r.status_code == 404:
        return {"fid": fid, "status": "unavailable", "reasonCode": "file_not_found", "httpStatus": 404}
    if r.status_code != 200:
        return {"fid": fid, "status": "unavailable", "reasonCode": f"http_{r.status_code}", "httpStatus": r.status_code}
    try:
        j = r.json()
    except Exception:
        return {"fid": fid, "status": "unavailable", "reasonCode": "invalid_json", "httpStatus": 200}
    if j.get("status") == "success" and j.get("download_url"):
        return {"fid": fid, "status": "success", "downloadUrl": j["download_url"], "name": j.get("file_name"), "mime": j.get("mime_type"), "size": j.get("file_size_bytes"), "httpStatus": 200}
    ec = str(j.get("error_code") or "error")
    mapping = {"safety_check_failed": "source_safety_check_failed", "internal_error": "source_internal_error", "not_found": "file_not_found", "shared_conversation_inaccessible": "file_not_found"}
    return {"fid": fid, "status": "unavailable", "reasonCode": mapping.get(ec, ec), "httpStatus": 200}


def download_to(url: str, dest: Path, session: requests.Session, *, expected_size: Optional[int] = None, timeout: float = 120.0) -> dict[str, Any]:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    attempts = 3
    last = None
    for attempt in range(1, attempts + 1):
        try:
            r = session.get(url, stream=True, timeout=(20, timeout))
            if r.status_code != 200:
                last = f"http_{r.status_code}"
                r.close()
                if r.status_code in (401, 403, 404, 410):
                    return {"ok": False, "reasonCode": last, "httpStatus": r.status_code}
                time.sleep(1)
                continue
            h = hashlib.sha256()
            n = 0
            with open(tmp, "wb") as fh:
                for chunk in r.iter_content(128 * 1024):
                    if not chunk:
                        continue
                    fh.write(chunk)
                    h.update(chunk)
                    n += len(chunk)
            r.close()
            if expected_size is not None and n != expected_size:
                last = f"size_mismatch:{expected_size}!={n}"
                continue
            os.replace(tmp, dest)
            return {"ok": True, "bytes": n, "sha256": h.hexdigest(), "reasonCode": None}
        except Exception as e:
            last = f"{type(e).__name__}:{e}"
            try:
                if r:
                    r.close()
            except Exception:
                pass
            time.sleep(min(6, 1.5 ** attempt))
    return {"ok": False, "reasonCode": last or "failed", "bytes": None, "sha256": None}


def find_latest_export(export_root: Path, share_id: str) -> Optional[Path]:
    candidates = []
    if not export_root.exists():
        return None
    for d in export_root.iterdir():
        if not d.is_dir():
            continue
        mf = d / "manifest.json"
        if not mf.exists():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            if (m.get("source") or {}).get("shareId") == share_id:
                candidates.append((mf.stat().st_mtime, d))
        except Exception:
            continue
    if not candidates:
        return None
    return sorted(candidates, key=lambda x: x[0])[-1][1]


def canon_text(s: str) -> str:
    # Exporter adds a status annotation after unresolved sandbox links; ignore it for text-presence checks.
    s = re.sub(r"\s*_\(file status:.*?\)_", "", s)
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"![\1](X)", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"[\1](X)", s)
    return re.sub(r"\s+", " ", s).strip()


def audit_one(share_url: str, export_root: Path, out_root: Path, proxy: Optional[str], download_media: bool = True) -> dict[str, Any]:
    sid = share_url.rstrip("/").split("/")[-1]
    share_url = f"https://chatgpt.com/share/{sid}"
    out = out_root / sid
    out.mkdir(parents=True, exist_ok=True)
    mismatches: list[dict[str, Any]] = []
    item_diffs: list[dict[str, Any]] = []
    checks: dict[str, Any] = {}
    exp_dir = find_latest_export(export_root, sid)
    report: dict[str, Any] = {"shareId": sid, "shareUrl": share_url, "checkedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "exportDir": str(exp_dir) if exp_dir else None, "status": "fail"}
    if exp_dir is None:
        mismatches.append({"check": "export_found", "detail": "no export found for share id"})
        report["mismatches"] = mismatches
        return report
    # 1) Independent raw acquisition
    base_sess = make_session(proxy, chatgpt=True)
    def get_raw():
        return base_sess.get(f"https://chatgpt.com/backend-api/share/{sid}", headers={"Accept": "application/json", "Referer": share_url}, timeout=60)
    r = retry_request(get_raw)
    if r is None or r.status_code != 200:
        mismatches.append({"check": "raw_acquisition", "detail": f"HTTP {getattr(r,'status_code',None)}"})
        report["mismatches"] = mismatches
        return report
    raw_bytes = r.content
    raw_sha = sha256_bytes(raw_bytes)
    raw = json.loads(raw_bytes.decode("utf-8"))
    (out / "reference-share.json").write_bytes(raw_bytes)
    # 2) Reference state vs archive raw
    manifest = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    raw_file = exp_dir / "raw" / "share-response.json"
    raw_file_sha = sha256_file(raw_file) if raw_file.exists() else None
    raw_file_bytes = raw_file.stat().st_size if raw_file.exists() else None
    manifest_raw = manifest.get("rawSnapshot") or manifest.get("raw") or {}
    internal_ok = bool(raw_file.exists() and manifest_raw.get("sha256") == raw_file_sha and manifest_raw.get("bytes") == raw_file_bytes)
    # The live API response is not byte-deterministic (volatile request ids); compare semantics instead.
    actual_raw_obj = json.loads(raw_file.read_text(encoding="utf-8")) if raw_file.exists() else {}
    def _msg_nodes(obj):
        out = {}
        for nid, node in (obj.get("mapping") or {}).items():
            if isinstance(node, dict) and isinstance(node.get("message"), dict):
                m = node["message"]
                out[str(nid)] = {"role": (m.get("author") or {}).get("role"), "content": m.get("content"), "recipient": m.get("recipient")}
        return out
    rn = _msg_nodes(raw)
    an = _msg_nodes(actual_raw_obj)
    semantic_ok = (set(rn) == set(an)) and all(rn[k]["content"] == an[k]["content"] and rn[k]["role"] == an[k]["role"] for k in rn) and raw.get("conversation_id") == actual_raw_obj.get("conversation_id")
    checks["raw_snapshot_file_consistent"] = {"ok": internal_ok, "manifestSha256": manifest_raw.get("sha256"), "actualFileSha256": raw_file_sha, "manifestBytes": manifest_raw.get("bytes"), "actualFileBytes": raw_file_bytes, "exactServerBytesClaimed": manifest_raw.get("exactServerBytes")}
    checks["raw_snapshot_semantic_match"] = {"ok": semantic_ok, "referenceMessageNodes": len(rn), "exportMessageNodes": len(an), "note": "live share API responses contain volatile request ids; semantic comparison is used across separate requests"}
    if not internal_ok:
        mismatches.append({"check": "raw_snapshot_internal_consistency", "detail": checks["raw_snapshot_file_consistent"]})
    if not semantic_ok:
        missing_n = sorted(set(rn) - set(an)); extra_n = sorted(set(an) - set(rn))
        diff_n = [k for k in set(rn) & set(an) if rn[k] != an[k]]
        mismatches.append({"check": "raw_snapshot_semantic_match", "missingMessageNodes": missing_n[:5], "extraMessageNodes": extra_n[:5], "contentDiffNodes": diff_n[:5]})

    # 3) Reference inventory
    ref = extract_reference(raw, sid)
    file_ids = ref["file_ids"]
    web_urls = ref["web_urls"]
    sandbox_only = ref["sandbox_only"]

    # 4) Resolve + download reference file bytes
    ref_assets: dict[str, dict[str, Any]] = {}
    ref_dir = out / "reference-files"
    did = str(uuid.uuid4())
    local = threading.local()
    def chat_session():
        s = getattr(local, "chat", None)
        if s is None:
            s = make_session(proxy, chatgpt=True, did=did)
            local.chat = s
        return s
    def ext_session():
        s = getattr(local, "ext", None)
        if s is None:
            s = make_session(proxy, chatgpt=False)
            local.ext = s
        return s
    def process_fid(fid: str, rec: dict[str, Any]):
        res = resolve_file(chat_session(), sid, fid, share_url)
        item = {"fid": fid, "names": rec["names"], "categories": sorted(rec["categories"]), "nodes": sorted(rec["nodes"]), "sources": sorted(rec["sources"]), **{k: res.get(k) for k in ("status", "reasonCode", "httpStatus", "name", "mime", "size")}}
        if res.get("status") == "success":
            dest = ref_dir / "files" / fid / (rec["names"][0] if rec["names"] else (res.get("name") or fid))
            # sanitize simple path (reference only)
            safe_name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", dest.name) or fid
            dest = ref_dir / "files" / fid / safe_name
            d = download_to(res["downloadUrl"], dest, ext_session(), expected_size=res.get("size") or (rec["sizes"][0] if rec["sizes"] else None), timeout=240)
            item.update({"downloadOk": d.get("ok"), "bytes": d.get("bytes"), "sha256": d.get("sha256"), "downloadError": d.get("reasonCode"), "refPath": str(dest)})
            if not d.get("ok"):
                item["status"] = "unavailable"
                item["reasonCode"] = d.get("reasonCode") or "download_failed"
        ref_assets[fid] = item
        return item
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(process_fid, fid, rec) for fid, rec in file_ids.items()]
        for f in as_completed(futs):
            f.result()

    # 5) Download reference web media
    if download_media and web_urls:
        def process_web(cu: str, rec: dict[str, Any]):
            h = hashlib.sha256(cu.encode()).hexdigest()[:16]
            dest = ref_dir / "web" / f"{h}.bin"
            d = download_to(cu, dest, ext_session(), timeout=120)
            ref_assets["web:" + cu] = {"url": cu, "roles": sorted(rec["roles"]), "nodes": sorted(rec["nodes"]), "status": "success" if d.get("ok") else "unavailable", "sha256": d.get("sha256"), "bytes": d.get("bytes"), "reasonCode": d.get("reasonCode"), "refPath": str(dest) if d.get("ok") else None}
        with ThreadPoolExecutor(max_workers=8) as pool:
            futs = [pool.submit(process_web, cu, rec) for cu, rec in web_urls.items()]
            for f in as_completed(futs):
                f.result()
    # 6) Compare assets
    man_assets = manifest.get("assets") or []
    by_source_id = {a.get("sourceId"): a for a in man_assets if a.get("sourceId")}
    by_source_url = {a.get("sourceUrl"): a for a in man_assets if a.get("sourceUrl")}
    verified_expected = 0
    verified_matched = 0
    unavailable_expected = 0
    unavailable_matched = 0
    file_expected = len(file_ids)
    file_download_expected = sum(1 for v in ref_assets.values() if v.get("fid") and v.get("status") == "success")
    file_download_matched = 0
    for fid, refitem in ref_assets.items():
        if not refitem.get("fid"):
            continue
        a = by_source_id.get(fid)
        if a is None:
            mismatches.append({"check": "file_asset_present_in_manifest", "fileId": fid, "names": refitem.get("names"), "detail": "reference file identity missing from manifest"})
            item_diffs.append({"kind": "file", "id": fid, "names": refitem.get("names"), "result": "missing_from_manifest"})
            continue
        if refitem.get("status") == "success" and refitem.get("downloadOk"):
            verified_expected += 1
            sp = a.get("storagePath")
            p = (exp_dir / sp) if sp else None
            ok = (a.get("status") in ("verified", "downloaded") and a.get("sha256") == refitem.get("sha256") and a.get("sizeActual") == refitem.get("bytes") and p is not None and p.exists() and p.is_file() and sha256_file(p) == refitem.get("sha256"))
            if ok:
                verified_matched += 1
                file_download_matched += 1
                item_diffs.append({"kind": "file", "id": fid, "name": (a.get("originalName") or (refitem.get("names") or [None])[0]), "result": "matched", "bytes": refitem.get("bytes"), "sha256": refitem.get("sha256"), "path": sp})
            else:
                mismatches.append({"check": "file_asset_bytes", "fileId": fid, "expected": {"sha256": refitem.get("sha256"), "bytes": refitem.get("bytes"), "status": "verified"}, "actual": {"status": a.get("status"), "sha256": a.get("sha256"), "sizeActual": a.get("sizeActual"), "storagePath": sp, "exists": bool(p and p.exists())}})
                item_diffs.append({"kind": "file", "id": fid, "name": (a.get("originalName") or (refitem.get("names") or [None])[0]), "result": "mismatched", "expectedSha": refitem.get("sha256"), "actualSha": a.get("sha256")})
        else:
            unavailable_expected += 1
            ok = a.get("status") in ("unavailable", "reference_only", "excluded_by_user") and not a.get("storagePath")
            if ok:
                unavailable_matched += 1
                item_diffs.append({"kind": "file", "id": fid, "name": (a.get("originalName") or (refitem.get("names") or [None])[0]), "result": "unavailable_at_source", "reasonCode": refitem.get("reasonCode"), "manifestReason": a.get("reasonCode")})
            else:
                mismatches.append({"check": "unavailable_file_status", "fileId": fid, "expected": {"status": "unavailable", "reasonCode": refitem.get("reasonCode")}, "actual": {"status": a.get("status"), "reasonCode": a.get("reasonCode"), "storagePath": a.get("storagePath")}})
                item_diffs.append({"kind": "file", "id": fid, "name": (a.get("originalName") or (refitem.get("names") or [None])[0]), "result": "mismatched_unavailable", "expected": refitem.get("reasonCode"), "actual": a.get("reasonCode")})
    # web media compare
    web_expected = len(web_urls)
    web_download_expected = 0
    web_download_matched = 0
    web_unavailable_expected = 0
    web_unavailable_matched = 0
    for cu, wi in ref_assets.items():
        if not cu.startswith("web:"):
            continue
        url = cu[4:]
        a = by_source_url.get(url)
        if a is None:
            # fallback: canonicalize manifest sourceUrl
            a = next((x for x in man_assets if x.get("sourceUrl") and canonical_url(x["sourceUrl"]) == url), None)
        if a is None:
            mismatches.append({"check": "web_asset_present_in_manifest", "url": redact_url(url), "detail": "reference web media URL missing from manifest"})
            item_diffs.append({"kind": "web_media", "url": redact_url(url), "result": "missing_from_manifest"})
            continue
        if wi.get("status") == "success":
            web_download_expected += 1
            sp = a.get("storagePath")
            p = (exp_dir / sp) if sp else None
            ok = a.get("status") == "verified" and a.get("sha256") == wi.get("sha256") and p is not None and p.exists() and sha256_file(p) == wi.get("sha256")
            if ok:
                web_download_matched += 1
                verified_matched += 1
                item_diffs.append({"kind": "web_media", "url": redact_url(url), "path": sp, "result": "matched", "bytes": wi.get("bytes")})
            else:
                mismatches.append({"check": "web_asset_bytes", "url": redact_url(url), "expected": {"sha256": wi.get("sha256"), "bytes": wi.get("bytes")}, "actual": {"status": a.get("status"), "sha256": a.get("sha256"), "storagePath": sp, "exists": bool(p and p.exists())}})
                item_diffs.append({"kind": "web_media", "url": redact_url(url), "result": "mismatched", "expectedSha": wi.get("sha256"), "actualSha": a.get("sha256")})
            verified_expected += 1
        else:
            web_unavailable_expected += 1
            unavailable_expected += 1
            ok = a.get("status") == "unavailable" and not a.get("storagePath")
            if ok:
                web_unavailable_matched += 1
                unavailable_matched += 1
                item_diffs.append({"kind": "web_media", "url": redact_url(url), "result": "unavailable_at_source", "reasonCode": wi.get("reasonCode")})
            else:
                mismatches.append({"check": "web_unavailable_status", "url": redact_url(url), "expected": {"status": "unavailable", "reasonCode": wi.get("reasonCode")}, "actual": {"status": a.get("status"), "storagePath": a.get("storagePath")}})
                item_diffs.append({"kind": "web_media", "url": redact_url(url), "result": "mismatched_unavailable"})
    # extra manifest assets not in reference
    expected_file_ids = set(file_ids.keys())
    expected_web_urls = set(web_urls.keys())
    expected_total = len(expected_file_ids) + len(expected_web_urls) + len(sandbox_only)
    manifest_total = len(man_assets)
    checks["asset_totals"] = {"expectedTotal": expected_total, "manifestTotal": manifest_total, "expectedFileIds": len(expected_file_ids), "expectedWebUrls": len(expected_web_urls), "expectedSandboxOnly": len(sandbox_only), "manifestFileAssets": sum(1 for a in man_assets if a.get("sourceId")), "manifestWebAssets": sum(1 for a in man_assets if a.get("category") == "web_media"), "manifestReferenceOnlyNoId": sum(1 for a in man_assets if a.get("category") != "web_media" and not a.get("sourceId"))}
    if manifest_total != expected_total:
        mismatches.append({"check": "asset_totals", "expected": expected_total, "actual": manifest_total, "detail": checks["asset_totals"]})
    # web manifest extras
    manifest_web_urls = {canonical_url(a["sourceUrl"]) for a in man_assets if a.get("category") == "web_media" and a.get("sourceUrl")}
    extra_web = manifest_web_urls - expected_web_urls
    if extra_web:
        mismatches.append({"check": "extra_web_media_in_manifest", "count": len(extra_web), "sample": [redact_url(u) for u in sorted(extra_web)[:5]]})
    manifest_fids = {a.get("sourceId") for a in man_assets if a.get("sourceId")}
    extra_fids = manifest_fids - expected_file_ids
    if extra_fids:
        mismatches.append({"check": "extra_file_ids_in_manifest", "count": len(extra_fids), "sample": sorted(extra_fids)[:5]})

    # 7) Conversation structure vs raw
    conv = json.loads((exp_dir / "conversation.json").read_text(encoding="utf-8"))
    mapping = {str(k): (v if isinstance(v, dict) else {}) for k, v in (raw.get("mapping") or {}).items()}
    # current path independently
    cur = raw.get("current_node")
    path = []
    seen = set()
    nid = str(cur) if cur is not None else None
    while nid and nid in mapping and nid not in seen:
        seen.add(nid); path.append(nid); nid = mapping[nid].get("parent")
        nid = str(nid) if nid is not None else None
    path.reverse()
    norm_nodes = conv.get("nodes") or {}
    # Root placeholder nodes (no message) may have a different synthetic id per source request; compare message nodes.
    ref_msg_nodes = {nid for nid, node in mapping.items() if isinstance(node.get("message"), dict)}
    act_msg_nodes = {nid for nid, node in norm_nodes.items() if isinstance(node.get("content"), dict)}
    missing_nodes = sorted(ref_msg_nodes - act_msg_nodes)
    extra_nodes = sorted(act_msg_nodes - ref_msg_nodes)
    content_mismatch = []
    for nid in sorted(ref_msg_nodes & act_msg_nodes):
        msg = mapping[nid].get("message") or {}
        nn = norm_nodes.get(nid) or {}
        if (nn.get("content") or {}) != (msg.get("content") or {}):
            content_mismatch.append(nid)
    conv_counts = (conv.get("conversation") or {}).get("counts") or {}
    ref_root_count = len([nid for nid, node in mapping.items() if not isinstance(node.get("message"), dict)])
    act_root_count = len([nid for nid, node in norm_nodes.items() if not isinstance(node.get("content"), dict)])
    checks["conversation"] = {
        "totalNodes": {"expected": len(mapping), "actual": conv_counts.get("totalNodes"), "normalizedNodes": len(norm_nodes)},
        "currentPathNodes": {"expected": len(path), "actual": conv_counts.get("currentPathNodes")},
        "offPathNodes": {"expected": len(mapping) - len(path), "actual": conv_counts.get("offPathNodes")},
        "messageNodesExpected": len(ref_msg_nodes), "messageNodesActual": len(act_msg_nodes),
        "missingMessageNodes": missing_nodes[:10], "missingNodeCount": len(missing_nodes),
        "extraMessageNodes": extra_nodes[:10], "extraNodeCount": len(extra_nodes),
        "contentMismatchCount": len(content_mismatch), "contentMismatchSample": content_mismatch[:5],
    }
    if len(mapping) != conv_counts.get("totalNodes") or len(path) != conv_counts.get("currentPathNodes") or missing_nodes or extra_nodes or content_mismatch:
        mismatches.append({"check": "conversation_structure", "detail": checks["conversation"]})

    # 8) Visible/full markdown content presence (independent canonical text)
    def is_visible(msg: dict[str, Any]) -> bool:
        md = msg.get("metadata") or {}
        if md.get("is_visually_hidden_from_conversation") or md.get("is_thinking_preamble_message"):
            return False
        if msg.get("recipient") not in (None, "all"):
            return False
        role = (msg.get("author") or {}).get("role")
        if role not in ("user", "assistant"):
            return False
        ct = (msg.get("content") or {}).get("content_type")
        if ct not in ("text", "multimodal_text"):
            return False
        return True
    def msg_text(msg: dict[str, Any]) -> str:
        c = msg.get("content") or {}
        if c.get("content_type") == "multimodal_text":
            return "\n".join(p for p in (c.get("parts") or []) if isinstance(p, str))
        if c.get("content_type") == "text":
            return "\n".join(p for p in (c.get("parts") or []) if isinstance(p, str))
        return ""
    visible_msgs = []
    for nid in path:
        msg = mapping[nid].get("message") or {}
        if msg and is_visible(msg):
            t = msg_text(msg).strip()
            if t:
                visible_msgs.append((nid, t))
    all_text_msgs = []
    for nid, node in mapping.items():
        msg = node.get("message") or {}
        c = msg.get("content") or {}
        ct = c.get("content_type")
        if ct in ("thoughts", "reasoning_recap", "code", "execution_output"):
            # reconstruct text similarly to source display
            if ct == "thoughts":
                t = "\n".join((x.get("content") or "") for x in (c.get("thoughts") or []) if isinstance(x, dict))
            elif ct == "reasoning_recap":
                t = c.get("content") or ""
            else:
                t = c.get("text") or ""
        elif ct in ("text", "multimodal_text"):
            t = msg_text(msg)
        else:
            t = ""
        if isinstance(t, str) and t.strip():
            all_text_msgs.append((nid, t.strip()))
    vis_md_path = exp_dir / "conversation.visible.md"
    full_md_path = exp_dir / "conversation.md"
    vis_canon = canon_text(vis_md_path.read_text(encoding="utf-8", errors="replace")) if vis_md_path.exists() else ""
    full_canon = canon_text(full_md_path.read_text(encoding="utf-8", errors="replace")) if full_md_path.exists() else ""
    missing_visible = []
    for nid, t in visible_msgs:
        c = canon_text(t)
        # check two distinctive chunks (start and end) to catch truncation
        chunks = []
        if len(c) >= 160:
            chunks = [c[:120], c[-80:]]
        elif c:
            chunks = [c[:max(20, len(c)//2)]]
        for ch in chunks:
            if ch and ch not in vis_canon:
                missing_visible.append({"nodeId": nid, "chunk": ch[:80]})
                break
    missing_full = []
    for nid, t in all_text_msgs:
        c = canon_text(t)
        ch = c[:120] if len(c) >= 40 else c
        if ch and ch not in full_canon:
            missing_full.append({"nodeId": nid, "chunk": ch[:80]})
    checks["text_presence"] = {"visibleMessagesExpected": len(visible_msgs), "visibleMissingCount": len(missing_visible), "visibleMissingSample": missing_visible[:5], "allTextNodesExpected": len(all_text_msgs), "fullMissingCount": len(missing_full), "fullMissingSample": missing_full[:5]}
    if missing_visible:
        mismatches.append({"check": "visible_markdown_text", "missingCount": len(missing_visible), "sample": missing_visible[:5]})
    if missing_full:
        mismatches.append({"check": "full_markdown_text", "missingCount": len(missing_full), "sample": missing_full[:5]})

    # 9) Manifest/report consistency + result status expectation
    status_counter = Counter(a.get("status") for a in man_assets)
    exp_report = json.loads((exp_dir / "report.json").read_text(encoding="utf-8"))
    rc = exp_report.get("counts") or {}
    selected = len(man_assets) - (exp_report.get("selection", {}).get("spec", {}).get("excluded") or 0)
    expected_verified = status_counter.get("verified", 0) + status_counter.get("downloaded", 0)
    exp_status = "complete_within_discovered_scope" if (len(man_assets) == 0 or (expected_verified == selected and status_counter.get("reference_only", 0) == 0 and status_counter.get("unavailable", 0) == 0 and status_counter.get("failed", 0) == 0)) else "partial"
    # Note: excluded assets would be outside selected; keep simple for full runs (no exclusions expected)
    checks["report_consistency"] = {"manifestStatusCounts": dict(status_counter), "reportAssetsVerified": rc.get("assetsVerified"), "reportAssetsUnavailable": rc.get("assetsUnavailable"), "reportAssetsFailed": rc.get("assetsFailed"), "reportResultStatus": exp_report.get("resultStatus"), "expectedResultStatus": exp_status}
    if rc.get("assetsVerified") != expected_verified or rc.get("assetsUnavailable") != status_counter.get("unavailable", 0) or rc.get("assetsFailed") != status_counter.get("failed", 0):
        mismatches.append({"check": "report_counts_vs_manifest", "detail": checks["report_consistency"]})
    if exp_report.get("resultStatus") != exp_status:
        mismatches.append({"check": "result_status", "expected": exp_status, "actual": exp_report.get("resultStatus")})

    # 10) HTML safety + local link check + zip check (independent)
    html_path = exp_dir / "conversation.html"
    html_ok = True
    html_issues = []
    if html_path.exists():
        html = html_path.read_text(encoding="utf-8", errors="replace")
        tags = re.findall(r"<[^>]+>", html)
        for tag in tags:
            low = tag.lower()
            if re.match(r"<\s*script\b", low):
                html_ok = False; html_issues.append("script tag")
            if re.match(r"<\s*(?:iframe|object|embed)\b", low):
                html_ok = False; html_issues.append("embed tag")
            if re.search(r"\son[a-z]+\s*=", low):
                html_ok = False; html_issues.append("event handler attribute")
            if re.match(r"<\s*(?:img|link|script|iframe|video|audio|source|embed|object)\b", low) and re.search(r"\b(?:src|srcset|href|poster)\s*=\s*[\"']\s*(?:https?:)?//", low):
                html_ok = False; html_issues.append("remote auto-load resource")
        for m in re.finditer(r"(?:href|src)\s*=\s*[\"']([^\"']+)[\"']", "\n".join(tags)):
            t = m.group(1).strip()
            if not t or t.startswith(("#", "http://", "https://", "mailto:", "data:", "blob:")) or re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", t):
                continue
            rel = __import__("urllib.parse", fromlist=["unquote"]).unquote(t.split("#", 1)[0].split("?", 1)[0])
            if rel.startswith(("files/", "assets/", "raw/", "extracted/")):
                if not (exp_dir / rel).exists():
                    html_ok = False; html_issues.append(f"broken local resource {rel}")
    else:
        html_ok = False; html_issues.append("conversation.html missing")
    checks["html_offline_safe"] = {"ok": html_ok, "issues": html_issues[:10]}
    if not html_ok:
        mismatches.append({"check": "html_offline_safe", "issues": html_issues[:10]})

    # ZIP verification: locate the newest archiveName*.zip sibling (resume runs may create -2.zip).
    zip_path = exp_dir.parent / (exp_dir.name + ".zip")
    candidates = sorted(exp_dir.parent.glob(exp_dir.name + "*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        zip_path = candidates[0]
    zip_info = {"found": False}
    if zip_path.exists():
        zip_info = {"found": True, "path": str(zip_path)}
        zip_ok = True
        zip_issues = []
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                bad = zf.testzip()
                if bad:
                    zip_ok = False; zip_issues.append(f"crc {bad}")
                folder_files = {}
                for root, dirs, files in os.walk(exp_dir):
                    dirs[:] = [d for d in dirs if d not in (".state", ".work")]
                    for f in files:
                        p = Path(root) / f
                        rel = p.relative_to(exp_dir).as_posix()
                        folder_files[rel] = p
                for rel, p in folder_files.items():
                    if rel not in names:
                        zip_ok = False; zip_issues.append(f"missing in zip {rel}")
                        continue
                    if sha256_bytes(zf.read(rel)) != sha256_file(p):
                        zip_ok = False; zip_issues.append(f"bytes differ {rel}")
                extra = names - set(folder_files.keys()) - {n for n in names if n.endswith("/")}
                if extra:
                    zip_ok = False; zip_issues.append(f"extra in zip {sorted(extra)[:3]}")
        except Exception as e:
            zip_ok = False; zip_issues.append(f"{type(e).__name__}: {e}")
        zip_info.update({"ok": zip_ok, "issues": zip_issues[:10], "entries": len(names) if 'names' in locals() else None})
        if not zip_ok:
            mismatches.append({"check": "zip_integrity", "issues": zip_issues[:10]})
    else:
        # zip is optional if not requested; report as not_checked if no zip requested in report formats
        if "zip" in (exp_report.get("formats") or {}):
            mismatches.append({"check": "zip_missing", "expected": str(zip_path)})
    checks["zip"] = zip_info

    summary = {
        "messages": {"visibleExpected": len(visible_msgs), "allTextNodes": len(all_text_msgs), "visibleMissing": len(missing_visible), "fullMissing": len(missing_full)},
        "nodes": {"expected": len(mapping), "currentPath": len(path), "normalized": len(norm_nodes), "offPath": len(mapping) - len(path)},
        "fileAssets": {"expectedIdentities": file_expected, "downloadedExpected": file_download_expected, "downloadedMatched": file_download_matched, "unavailableAtSourceExpected": file_expected - file_download_expected},
        "webMedia": {"expectedUrls": web_expected, "downloadedExpected": web_download_expected, "downloadedMatched": web_download_matched, "unavailableAtSourceExpected": web_unavailable_expected, "unavailableMatched": web_unavailable_matched},
        "referenceOnlySandboxExpected": len(sandbox_only),
        "verifiedAssets": {"expectedVerified": verified_expected, "matchedVerified": verified_matched, "manifestVerified": expected_verified, "manifestTotal": manifest_total},
        "unavailableMatched": unavailable_matched,
        "mismatchCount": len(mismatches),
    }
    report.update({"status": "pass" if not mismatches else "fail", "checks": checks, "summary": summary, "mismatches": mismatches[:200], "itemDiffs": item_diffs})
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="Independent live reference audit (does not import gpt_full_exporter)")
    ap.add_argument("--links", required=True, help="File with one share URL per line")
    ap.add_argument("--export-root", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--proxy", default=None)
    ap.add_argument("--only", action="append", default=[], help="Audit only this share id (repeatable)")
    ap.add_argument("--no-media-download", action="store_true", help="Do not re-download web media (less strict)")
    args = ap.parse_args()
    links = [l.strip() for l in Path(args.links).read_text(encoding="utf-8-sig").splitlines() if l.strip() and not l.strip().startswith("#")]
    if args.only:
        links = [l for l in links if l.rstrip("/").split("/")[-1] in set(args.only)]
    out_root = Path(args.out); out_root.mkdir(parents=True, exist_ok=True)
    results = []
    for url in links:
        sid = url.rstrip("/").split("/")[-1]
        print(f"[audit] {sid} ...", file=sys.stderr, flush=True)
        try:
            rep = audit_one(url, Path(args.export_root), out_root, args.proxy, download_media=not args.no_media_download)
        except Exception as e:
            rep = {"shareId": sid, "shareUrl": url, "status": "fail", "mismatches": [{"check": "audit_exception", "detail": f"{type(e).__name__}: {e}"}]}
        (out_root / f"{sid}.json").write_text(json.dumps(rep, ensure_ascii=False, indent=2), encoding="utf-8")
        results.append(rep)
        s = rep.get("summary") or {}
        print(f"[audit] {sid}: {rep.get('status')} mismatches={len(rep.get('mismatches') or [])} summary={json.dumps(s, ensure_ascii=False)[:400]}", file=sys.stderr, flush=True)
    overall = {"schemaVersion": "gpt-full-exporter.audit.v1", "auditedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "allPassed": all(r.get("status") == "pass" for r in results), "results": results}
    (out_root / "summary.json").write_text(json.dumps(overall, ensure_ascii=False, indent=2), encoding="utf-8")
    # markdown summary table
    lines = ["# Independent Source vs Export Audit", "", "| Share | Status | Visible msgs exp/missing | Nodes exp/actual | Files verified exp/matched | Web media verified exp/matched | Ref-only sandbox exp | Mismatches |", "|---|---|---|---|---|---|---|---|"]
    for r in results:
        s = r.get("summary") or {}
        m = s.get("messages") or {}; n = s.get("nodes") or {}; f = s.get("fileAssets") or {}; w = s.get("webMedia") or {}; v = s.get("verifiedAssets") or {}
        lines.append(f"| {r.get('shareId')} | {r.get('status')} | {m.get('visibleExpected')}/{m.get('visibleMissing')} | {n.get('expected')}/{n.get('normalized')} | {f.get('downloadedExpected')}/{f.get('downloadedMatched')} | {w.get('downloadedExpected')}/{w.get('downloadedMatched')} | {s.get('referenceOnlySandboxExpected')} | {len(r.get('mismatches') or [])} |")
    lines.append("")
    for r in results:
        if r.get("status") != "pass":
            lines.append(f"## Mismatches for {r.get('shareId')}")
            for mm in (r.get("mismatches") or [])[:20]:
                lines.append(f"- `{mm.get('check')}`: {json.dumps({k: v for k, v in mm.items() if k != 'check'}, ensure_ascii=False)[:600]}")
            lines.append("")
    (out_root / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"[audit] overall allPassed={overall['allPassed']} results={len(results)}", file=sys.stderr)
    return 0 if overall["allPassed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
