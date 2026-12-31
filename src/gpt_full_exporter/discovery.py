"""Dynamic, schema-aware asset and reference discovery.

Discovery is deliberately independent from downloading. It inspects the raw
share payload for structural file/media references: attachments, content
references, multimodal parts, execution outputs, sandbox links, inline data
URLs, search-result thumbnails and generated image widgets. It never scans
plain text for arbitrary file IDs and never guesses identities.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from collections import Counter, OrderedDict
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional
from urllib.parse import unquote_to_bytes, urlsplit

from .file_utils import extension_from_name, extension_from_mime, kind_from, sanitize_filename
from .graph import GraphInfo, content_of, content_type_of, is_hidden_message, message_text, metadata_of, role_of
from .models import Asset, STATUS_DISCOVERED, STATUS_REFERENCE_ONLY
from .url_policy import canonicalize_http_url, is_sensitive_url, redact_url, url_identity

FILE_ID_RE = re.compile(r"^file_[A-Za-z0-9_-]+$")
POINTER_FILE_RE = re.compile(r"^(?:file-service|sediment|file|sandbox)://([A-Za-z0-9_-]+)")
SANDBOX_RE = re.compile(r"sandbox:(?://[^\s/)\"']+)?(/[^\s)\"'<>]+)")
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(\s*(<[^>\n]+>|[^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\s*\)")
HTML_IMG_RE = re.compile(r"<img\b[^>]*?\bsrc\s*=\s*[\"']([^\"']+)[\"'][^>]*>", re.IGNORECASE)
HTTP_URL_RE = re.compile(r"https?://[^\s<>\"'\)\]]+")
DATA_URL_RE = re.compile(r"data:([A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+)?((?:;[A-Za-z0-9=.-]+)*),([^\s\)\"'<>]+)")

IMAGE_ROLES = {"image", "thumbnail", "full", "search_thumbnail", "inline", "avatar", "preview"}
MEDIA_REF_TYPES = {"image", "video", "audio", "media"}
KNOWN_REFERENCE_TYPES = {"file", "image", "video", "audio", "media", "url", "webpage", "webpage_extended", "grouped_webpages", "sources_footnote", "hidden", "client_defined_widget"}


@dataclass
class DiscoveryResult:
    assets: list[Asset] = field(default_factory=list)
    links: list[dict[str, Any]] = field(default_factory=list)
    logical_media: list[dict[str, Any]] = field(default_factory=list)
    sandbox_occurrences: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def asset_by_id(self) -> dict[str, Asset]:
        return {a.asset_id: a for a in self.assets}


def _clean_url(url: str) -> str:
    url = url.strip().strip("<>").strip()
    # Trim sentence punctuation that commonly follows a URL in prose.
    while url and url[-1] in ".,;:!?":
        url = url[:-1]
    # Balance closing parentheses: keep them only if the URL has a matching '('.
    while url.endswith(")") and url.count(")") > url.count("("):
        url = url[:-1]
    while url.endswith("]") and url.count("]") > url.count("["):
        url = url[:-1]
    return url


def _is_http_url(value: Any) -> bool:
    return isinstance(value, str) and value.strip().lower().startswith(("http://", "https://"))


def _hash_short(text: str, n: int = 12) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:n]


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value >= 0:
        return int(value)
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _extract_file_id_from_pointer(pointer: Any) -> Optional[str]:
    if not isinstance(pointer, str):
        return None
    p = pointer.strip()
    if FILE_ID_RE.match(p):
        return p
    m = POINTER_FILE_RE.match(p)
    if m and FILE_ID_RE.match(m.group(1)):
        return m.group(1)
    if p.startswith(("file-service://", "sediment://")):
        fid = re.sub(r"^[a-z-]+://", "", p).split("?", 1)[0]
        return fid or None
    return None


class _Discovery:
    def __init__(self, raw: dict[str, Any], graph: GraphInfo) -> None:
        self.raw = raw
        self.graph = graph
        self.assets_by_identity: "OrderedDict[str, Asset]" = OrderedDict()
        self.assets: list[Asset] = []
        self.links: list[dict[str, Any]] = []
        self._link_keys: set[tuple[Any, ...]] = set()
        self.logical_media: dict[str, dict[str, Any]] = {}
        self.logical_media_order: list[str] = []
        self.sandbox_occurrences: list[dict[str, Any]] = []
        self._sandbox_seen: set[tuple[str, str]] = set()
        self.warnings: list[dict[str, Any]] = []
        self._counter = 0
        self._media_counter = 0
        self._file_ref_count = 0
        self._inline_count = 0
        self._web_count = 0
        self._node_msg_cache: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}
        self._msg_fid_names: dict[str, dict[str, str]] = {}

    # ---------------- low-level helpers ----------------
    def _next_asset_id(self) -> str:
        self._counter += 1
        return f"asset-{self._counter:04d}"

    def _new_asset(self, identity: str, **kwargs: Any) -> Asset:
        existing = self.assets_by_identity.get(identity)
        if existing is not None:
            return existing
        asset = Asset(asset_id=self._next_asset_id(), identity=identity, **kwargs)
        asset.discovery = {"firstSeenAt": None, "sources": []}
        self.assets_by_identity[identity] = asset
        self.assets.append(asset)
        return asset

    def _add_source(self, asset: Asset, source: str) -> None:
        srcs = asset.discovery.setdefault("sources", [])
        if source not in srcs:
            srcs.append(source)

    def _node_context(self, node_id: str) -> tuple[dict[str, Any], dict[str, Any]]:
        cached = self._node_msg_cache.get(node_id)
        if cached:
            return cached
        node = self.graph.node(node_id)
        msg = self.graph.message(node_id)
        self._node_msg_cache[node_id] = (node, msg)
        return node, msg

    def _ref_base(self, node_id: str, message_id: Optional[str], source: str, role: Optional[str]) -> dict[str, Any]:
        base = {"nodeId": node_id, "source": source}
        if message_id:
            base["messageId"] = message_id
        if role:
            base["role"] = role
        return base

    def _add_link(self, node_id: str, message_id: Optional[str], kind: str, url: str, *, label: Optional[str] = None, hidden: bool = False, extra: Optional[dict[str, Any]] = None, source: Optional[str] = None) -> None:
        if not _is_http_url(url):
            return
        cleaned = _clean_url(url)
        if not cleaned.lower().startswith(("http://", "https://")):
            return
        safe = redact_url(cleaned) if is_sensitive_url(cleaned) else canonicalize_http_url(cleaned)
        key = (node_id, kind, safe)
        if key in self._link_keys:
            return
        self._link_keys.add(key)
        entry: dict[str, Any] = {
            "nodeId": node_id,
            "messageId": message_id,
            "kind": kind,
            "url": safe,
            "sensitive": bool(is_sensitive_url(cleaned)),
            "hidden": bool(hidden),
        }
        if source:
            entry["source"] = source
        if label:
            entry["label"] = str(label)[:300]
        if extra:
            entry.update({k: v for k, v in extra.items() if v is not None})
        self.links.append(entry)

    # ---------------- file assets ----------------
    def _add_file_asset(
        self,
        file_id: Any,
        *,
        name: Optional[str] = None,
        mime: Optional[str] = None,
        size: Any = None,
        node_id: str,
        message_id: Optional[str],
        role: Optional[str],
        ref_kind: str,
        source_hint: Optional[str] = None,
        category_hint: Optional[str] = None,
        pointer: Optional[str] = None,
        sandbox_path: Optional[str] = None,
        extra_ref: Optional[dict[str, Any]] = None,
    ) -> Optional[Asset]:
        if not isinstance(file_id, str) or not file_id:
            return None
        file_id = file_id.strip()
        if not (FILE_ID_RE.match(file_id) or re.match(r"^[A-Za-z0-9_-]{6,128}$", file_id)):
            return None
        identity = f"file:{file_id}"
        size_int = _int_or_none(size)
        existing = self.assets_by_identity.get(identity)
        # Category: uploads from user/local attachments take precedence over generated.
        category = category_hint
        if category is None:
            if role == "user" or (source_hint or "").lower() in ("local", "upload", "user"):
                category = "uploaded"
            elif role in ("assistant", "tool"):
                category = "generated"
            else:
                category = "other"
        if existing is None:
            kind_guess = kind_from(mime, name, None)
            asset = self._new_asset(
                identity,
                source_id=file_id,
                category=category,
                kind=kind_guess,
                original_name=sanitize_filename(name, fallback=file_id) if name else None,
                mime_declared=(str(mime).strip() if mime else None),
                size_declared=size_int,
                status=STATUS_DISCOVERED,
            )
            if name:
                asset.add_name(name)
                asset.original_name = name
            asset.runtime["file_id"] = file_id
        else:
            asset = existing
            # Uploaded wins if the same file id is referred to as generated elsewhere.
            if category == "uploaded" and asset.category != "uploaded":
                asset.category = "uploaded"
            if name:
                asset.add_name(name)
            if mime and not asset.mime_declared:
                asset.mime_declared = str(mime).strip()
            if size_int is not None and asset.size_declared is None:
                asset.size_declared = size_int
            if asset.kind == "unknown":
                asset.kind = kind_from(asset.mime_declared or mime, asset.original_name or name, None)
        ref = self._ref_base(node_id, message_id, ref_kind, role)
        if source_hint:
            ref["attachmentSource"] = source_hint
        if pointer:
            ref["pointer"] = pointer if not is_sensitive_url(pointer) else redact_url(pointer)
        if sandbox_path:
            ref["sandboxPath"] = sandbox_path
        if extra_ref:
            for k, v in extra_ref.items():
                if v is not None and k not in ref:
                    ref[k] = v
        asset.add_reference(ref)
        self._add_source(asset, ref_kind)
        self._file_ref_count += 1
        # Register names present in this message for sandbox matching.
        if name:
            self._msg_fid_names.setdefault(node_id, {})[file_id] = name
        return asset

    # ---------------- inline data ----------------
    def _add_inline_data(self, data_url: str, *, node_id: str, message_id: Optional[str], role: Optional[str], source: str, label: Optional[str] = None) -> Optional[Asset]:
        m = DATA_URL_RE.match(data_url)
        if not m:
            return None
        mime = m.group(1) or "text/plain"
        params = (m.group(2) or "").lower()
        payload = m.group(3)
        try:
            if ";base64" in params:
                raw = base64.b64decode(payload + "=" * (-len(payload) % 4), validate=False)
            else:
                raw = unquote_to_bytes(payload)
        except Exception as exc:
            self.warnings.append({"code": "inline_data_decode_failed", "nodeId": node_id, "error": str(exc)})
            return None
        sha = hashlib.sha256(raw).hexdigest()
        identity = f"inline:{sha}"
        ext = extension_from_mime(mime) or ".bin"
        name = f"inline-{sha[:12]}{ext}"
        category = "inline"
        asset = self.assets_by_identity.get(identity)
        if asset is None:
            asset = self._new_asset(
                identity,
                category=category,
                kind=kind_from(mime, name, None),
                original_name=name,
                mime_declared=mime,
                size_declared=len(raw),
                expected_sha256=sha,
                status=STATUS_DISCOVERED,
            )
            asset.add_name(name)
            asset.runtime["inline_bytes"] = raw
            asset.extra["inlineSource"] = source
            asset.extra["inlineMime"] = mime
            if label:
                asset.extra["label"] = str(label)[:200]
            self._inline_count += 1
        else:
            if label and "label" not in asset.extra:
                asset.extra["label"] = str(label)[:200]
        asset.add_reference(self._ref_base(node_id, message_id, source, role))
        self._add_source(asset, source)
        return asset

    # ---------------- web media ----------------
    def _add_web_media(
        self,
        url: str,
        *,
        node_id: str,
        message_id: Optional[str],
        role: Optional[str],
        source: str,
        variant_role: str = "image",
        kind_hint: str = "image",
        label: Optional[str] = None,
        logical_media_id: Optional[str] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> Optional[Asset]:
        if not _is_http_url(url):
            return None
        cleaned = _clean_url(url)
        try:
            canonical = canonicalize_http_url(cleaned)
        except Exception:
            return None
        ident = url_identity(canonical)
        sensitive = is_sensitive_url(cleaned)
        safe_url = redact_url(cleaned) if sensitive else canonical
        asset = self.assets_by_identity.get(ident)
        if asset is None:
            asset = self._new_asset(
                ident,
                category="web_media",
                kind=kind_hint,
                variant_role=variant_role,
                status=STATUS_DISCOVERED,
                source_url=safe_url,
                parent_media_id=logical_media_id,
            )
            # Runtime-only actual URL (may carry signatures); never persisted to manifest.
            asset.runtime["download_url"] = cleaned
            asset.extra["variantRole"] = variant_role
            asset.extra["sourceType"] = source
            if label:
                asset.extra["label"] = str(label)[:200]
            if logical_media_id:
                asset.extra["logicalMediaId"] = logical_media_id
            if extra:
                asset.extra.update({k: v for k, v in extra.items() if v is not None})
            ext = extension_from_name(urlsplit(cleaned).path) or extension_from_mime(None) or ""
            if ext:
                asset.add_name(f"web-{asset.asset_id.split('-')[-1]}{ext}")
            self._web_count += 1
        else:
            if label and "label" not in asset.extra:
                asset.extra["label"] = str(label)[:200]
            if extra:
                for k, v in extra.items():
                    if v is not None and k not in asset.extra:
                        asset.extra[k] = v
            if logical_media_id and not asset.parent_media_id:
                asset.parent_media_id = logical_media_id
            asset.runtime.setdefault("download_url", cleaned)
        ref = self._ref_base(node_id, message_id, source, role)
        ref["variantRole"] = variant_role
        if label:
            ref["label"] = str(label)[:200]
        asset.add_reference(ref)
        self._add_source(asset, source)
        return asset

    # ---------------- content references ----------------
    def _scan_content_references(self, node_id: str, message_id: Optional[str], md: dict[str, Any], role: Optional[str], hidden: bool) -> None:
        refs = md.get("content_references")
        if not isinstance(refs, list):
            return
        for ref in refs:
            if not isinstance(ref, dict):
                continue
            rtype = str(ref.get("type") or "unknown")
            label = ref.get("matched_text") or ref.get("alt") or ref.get("name") or ref.get("title")
            if not label:
                label = ref.get("name")
            # File reference
            if rtype == "file":
                fid = ref.get("id") or ref.get("file_id")
                self._add_file_asset(
                    fid,
                    name=ref.get("name") or ref.get("matched_text"),
                    mime=ref.get("mime_type"),
                    size=ref.get("size"),
                    node_id=node_id,
                    message_id=message_id,
                    role=role,
                    ref_kind="content_reference",
                    source_hint=ref.get("source"),
                    category_hint="generated",
                    extra_ref={
                        "libraryFileId": ref.get("library_file_id"),
                        "libraryArtifactType": ref.get("library_artifact_type"),
                        "referenceType": rtype,
                    },
                )
            # Explicit webpage/link URLs
            safe_urls = ref.get("safe_urls")
            if isinstance(safe_urls, list):
                for u in safe_urls:
                    if _is_http_url(u):
                        self._add_link(node_id, message_id, f"content_reference:{rtype}", u, label=label, hidden=hidden, source="content_reference")
            for k in ("url", "link", "href"):
                u = ref.get(k)
                if _is_http_url(u):
                    if rtype in MEDIA_REF_TYPES:
                        self._add_web_media(u, node_id=node_id, message_id=message_id, role=role, source=f"content_reference:{rtype}", variant_role="full", kind_hint=rtype if rtype in ("image", "video", "audio") else "image", label=label)
                    else:
                        self._add_link(node_id, message_id, f"content_reference:{rtype}", u, label=ref.get("title") or label, hidden=hidden, source="content_reference")
            # Explicit media fields on media-typed refs
            if rtype in MEDIA_REF_TYPES:
                for k in ("image_url", "thumbnail_url", "src"):
                    if _is_http_url(ref.get(k)):
                        self._add_web_media(ref[k], node_id=node_id, message_id=message_id, role=role, source=f"content_reference:{rtype}", variant_role="thumbnail" if k == "thumbnail_url" else "full", kind_hint=rtype if rtype in ("image", "video", "audio") else "image", label=label)
            # Nested items (grouped webpages, search results, widgets) — extract links and explicit media.
            self._scan_ref_nested(node_id, message_id, ref, role, hidden, rtype)

    def _scan_ref_nested(self, node_id: str, message_id: Optional[str], obj: Any, role: Optional[str], hidden: bool, rtype: str) -> None:
        """Walk a content reference for webpage links and explicitly marked media."""
        if isinstance(obj, dict):
            # A dict with its own URL + title: record as webpage link (not media).
            if _is_http_url(obj.get("url")) and ("title" in obj or "snippet" in obj or "attribution" in obj or "ref_id" in obj):
                self._add_link(node_id, message_id, f"webpage:{rtype}", obj["url"], label=obj.get("title") or obj.get("attribution"), hidden=hidden, source="content_reference")
            # Media fields: explicit keys only.
            for key, vrole, kind_hint in (("thumbnail_url", "thumbnail", "image"), ("image_url", "image", "image"), ("content_url", "full", "image")):
                v = obj.get(key)
                if _is_http_url(v):
                    label = obj.get("title") or obj.get("name")
                    self._add_web_media(v, node_id=node_id, message_id=message_id, role=role, source=f"content_reference:{rtype}:{key}", variant_role=vrole, kind_hint=kind_hint, label=label)
            # A media item dict can carry an images list.
            if isinstance(obj.get("images"), list):
                for it in obj["images"]:
                    if isinstance(it, dict):
                        label = it.get("title") or obj.get("title")
                        for key, vrole in (("content_url", "full"), ("thumbnail_url", "thumbnail"), ("image_url", "image"), ("url", "image")):
                            if _is_http_url(it.get(key)):
                                self._add_web_media(it[key], node_id=node_id, message_id=message_id, role=role, source=f"content_reference:{rtype}:images", variant_role=vrole, kind_hint="image", label=label)
                    elif _is_http_url(it):
                        self._add_web_media(it, node_id=node_id, message_id=message_id, role=role, source=f"content_reference:{rtype}:images", variant_role="image", kind_hint="image")
            # original content URL is provenance, record it as a link (not auto-downloaded).
            if _is_http_url(obj.get("original_content_url")):
                self._add_link(node_id, message_id, "media_source_original", obj["original_content_url"], label=obj.get("title"), hidden=hidden, source="content_reference")
            for k, v in obj.items():
                if k in ("safe_urls", "url", "thumbnail_url", "image_url", "content_url", "original_content_url", "images"):
                    continue
                if isinstance(v, (dict, list)):
                    self._scan_ref_nested(node_id, message_id, v, role, hidden, rtype)
        elif isinstance(obj, list):
            for it in obj:
                if isinstance(it, (dict, list)):
                    self._scan_ref_nested(node_id, message_id, it, role, hidden, rtype)
                elif _is_http_url(it):
                    self._add_link(node_id, message_id, f"webpage:{rtype}", it, hidden=hidden, source="content_reference")

    # ---------------- attachments, parts, execution outputs ----------------
    def _scan_attachments(self, node_id: str, message_id: Optional[str], md: dict[str, Any], role: Optional[str]) -> None:
        atts = md.get("attachments")
        if not isinstance(atts, list):
            return
        for att in atts:
            if not isinstance(att, dict):
                continue
            fid = att.get("id") or att.get("file_id") or att.get("fileId")
            name = att.get("name") or att.get("file_name")
            if not fid:
                # Attachment descriptor may carry a direct URL instead.
                for k in ("download_url", "url", "image_url"):
                    if _is_http_url(att.get(k)):
                        self._add_link(node_id, message_id, "attachment_url", att[k], label=name, source="attachment")
                        break
                continue
            extra = {k: att.get(k) for k in ("width", "height", "library_file_id", "is_image") if att.get(k) is not None}
            self._add_file_asset(
                fid,
                name=name,
                mime=att.get("mime_type") or att.get("content_type"),
                size=att.get("size") if att.get("size") is not None else att.get("size_bytes"),
                node_id=node_id,
                message_id=message_id,
                role=role,
                ref_kind="attachment",
                source_hint=att.get("source"),
                extra_ref=extra,
            )

    def _handle_media_target(self, target: str, *, node_id: str, message_id: Optional[str], role: Optional[str], source: str, variant_role: str, label: Optional[str] = None, pending: Optional[list[tuple[str, str, str]]] = None) -> None:
        if not isinstance(target, str):
            return
        t = target.strip().strip("<>").strip()
        if not t:
            return
        low = t.lower()
        if low.startswith("data:"):
            self._add_inline_data(t, node_id=node_id, message_id=message_id, role=role, source=source, label=label)
            return
        if low.startswith("sandbox:"):
            if pending is not None:
                pending.append((source, t, label or ""))
            else:
                self._record_sandbox(node_id, t)
            return
        if low.startswith(("file-service://", "sediment://", "file://")):
            fid = _extract_file_id_from_pointer(t)
            if fid:
                name = self._msg_fid_names.get(node_id, {}).get(fid)
                self._add_file_asset(fid, name=name, node_id=node_id, message_id=message_id, role=role, ref_kind=source, pointer=t, extra_ref={"variantRole": variant_role})
            return
        if low.startswith(("http://", "https://")):
            kind_hint = "image" if source in ("markdown_image", "html_image", "part_image_url", "content_reference:image") or "image" in (variant_role or "") else "unknown"
            if kind_hint == "unknown":
                kind_hint = kind_from(None, urlsplit(t).path, variant_role)
                if kind_hint == "unknown":
                    kind_hint = "image"
            self._add_web_media(t, node_id=node_id, message_id=message_id, role=role, source=source, variant_role=variant_role, kind_hint=kind_hint, label=label)
            return

    def _scan_parts(self, node_id: str, message_id: Optional[str], msg: dict[str, Any], md: dict[str, Any], role: Optional[str], hidden: bool) -> None:
        content = content_of(msg)
        ctype = content_type_of(msg)
        parts = content.get("parts")
        pending_sandbox: list[tuple[str, str, str]] = []
        strings: list[str] = []
        if isinstance(parts, list):
            for p in parts:
                if isinstance(p, str):
                    strings.append(p)
                elif isinstance(p, dict):
                    self._scan_part_object(node_id, message_id, p, role, msg, pending_sandbox)
        # text-like content objects (code, execution_output, reasoning_recap, etc.)
        if isinstance(content.get("text"), str):
            strings.append(content["text"])
        if ctype == "reasoning_recap" and isinstance(content.get("content"), str):
            strings.append(content["content"])
        for text in strings:
            if not text:
                continue
            self._scan_text(node_id, message_id, text, role, hidden, pending_sandbox)
        # register sandbox occurrences from this node after names from attachments/content refs are known
        for source, t, label in pending_sandbox:
            self._record_sandbox(node_id, t)
        # text part attachment pointer names not in attachment metadata: none

    def _scan_part_object(self, node_id: str, message_id: Optional[str], part: dict[str, Any], role: Optional[str], msg: dict[str, Any], pending_sandbox: list[tuple[str, str, str]]) -> None:
        ptype = str(part.get("content_type") or "")
        ap = part.get("asset_pointer")
        if isinstance(ap, str) and ap:
            fid = _extract_file_id_from_pointer(ap)
            if fid:
                md = metadata_of(msg)
                name = None
                for att in (md.get("attachments") or []):
                    if isinstance(att, dict) and (att.get("id") == fid or att.get("file_id") == fid):
                        name = att.get("name") or att.get("file_name")
                        break
                if not name:
                    name = self._msg_fid_names.get(node_id, {}).get(fid)
                hint = ptype or "asset_pointer"
                kind_hint = "image" if "image" in hint else ("audio" if "audio" in hint else ("video" if "video" in hint else None))
                self._add_file_asset(
                    fid,
                    name=name,
                    mime=part.get("mime_type"),
                    size=part.get("size_bytes") if part.get("size_bytes") is not None else part.get("size"),
                    node_id=node_id,
                    message_id=message_id,
                    role=role,
                    ref_kind="part_asset_pointer",
                    category_hint=("uploaded" if role == "user" else "generated") if role else None,
                    pointer=ap,
                    extra_ref={
                        "partType": hint,
                        "width": part.get("width"),
                        "height": part.get("height"),
                        "variantRole": ("image" if "image" in hint else hint),
                    },
                )
                if kind_hint:
                    asset = self.assets_by_identity.get(f"file:{fid}")
                    if asset and asset.kind == "unknown":
                        asset.kind = kind_hint
            elif ap.strip().startswith(("http://", "https://")):
                self._handle_media_target(ap, node_id=node_id, message_id=message_id, role=role, source="part_asset_pointer", variant_role="image" if "image" in ptype else (ptype or "asset"), pending=pending_sandbox)
            elif ap.strip().startswith("data:"):
                self._handle_media_target(ap, node_id=node_id, message_id=message_id, role=role, source="part_asset_pointer", variant_role="inline", pending=pending_sandbox)
        # explicit image/file URLs inside structured parts
        part_url_role = ptype or "asset"
        for key, source, vrole in (("image_url", "part_image_url", "image"), ("url", "part_url", part_url_role), ("src", "part_src", "image")):
            v = part.get(key)
            if isinstance(v, dict) and _is_http_url(v.get("url")):
                v = v["url"]
            if isinstance(v, str) and (v.lower().startswith(("http://", "https://", "data:", "sandbox:", "file-service://", "sediment://"))):
                if key == "url" and ptype not in ("image", "input_image", "image_url", "audio", "video", "file", "input_file"):
                    # generic url on a non-media part is still a link, not necessarily displayed media
                    if _is_http_url(v):
                        self._add_link(node_id, message_id, "part_url", v, source=source)
                    continue
                self._handle_media_target(v, node_id=node_id, message_id=message_id, role=role, source=source, variant_role=vrole, pending=pending_sandbox)
        # some tool result parts carry nested attachments/files arrays
        for key in ("attachments", "files", "files_v2"):
            arr = part.get(key)
            if isinstance(arr, list):
                for it in arr:
                    if isinstance(it, dict):
                        self._scan_file_descriptor(node_id, message_id, it, role, source=f"part_{key}")

    def _scan_file_descriptor(self, node_id: str, message_id: Optional[str], d: dict[str, Any], role: Optional[str], source: str) -> Optional[Asset]:
        fid = d.get("id") or d.get("file_id") or d.get("fileId") or d.get("file_uuid") or d.get("uuid")
        name = d.get("name") or d.get("file_name") or d.get("filename")
        if isinstance(fid, str) and (FILE_ID_RE.match(fid) or re.match(r"^[A-Za-z0-9_-]{8,}$", fid)):
            return self._add_file_asset(
                fid,
                name=name,
                mime=d.get("mime_type") or d.get("content_type") or d.get("mimeType"),
                size=d.get("size") if d.get("size") is not None else d.get("size_bytes"),
                node_id=node_id,
                message_id=message_id,
                role=role,
                ref_kind=source,
                source_hint=d.get("source"),
                pointer=d.get("asset_pointer") or d.get("pointer"),
                extra_ref={k: d.get(k) for k in ("width", "height", "library_file_id", "download_url") if d.get(k) is not None},
            )
        # URL-only descriptor: record safely; do not download arbitrary URLs from descriptors unless clearly media.
        for k in ("image_url", "thumbnail_url"):
            if _is_http_url(d.get(k)):
                self._add_web_media(d[k], node_id=node_id, message_id=message_id, role=role, source=f"{source}:{k}", variant_role="thumbnail" if k == "thumbnail_url" else "image", kind_hint="image", label=name)
        for k in ("download_url", "url"):
            if _is_http_url(d.get(k)):
                self._add_link(node_id, message_id, "file_descriptor_url", d[k], label=name, source=source)
        return None

    def _scan_text(self, node_id: str, message_id: Optional[str], text: str, role: Optional[str], hidden: bool, pending_sandbox: list[tuple[str, str, str]]) -> None:
        if not text:
            return
        # Markdown images first
        for m in MD_IMAGE_RE.finditer(text):
            alt = (m.group(1) or "").strip()
            target = _clean_url(m.group(2))
            self._handle_media_target(target, node_id=node_id, message_id=message_id, role=role, source="markdown_image", variant_role="image", label=alt, pending=pending_sandbox)
        # HTML <img src=...>
        for m in HTML_IMG_RE.finditer(text):
            target = _clean_url(m.group(1))
            self._handle_media_target(target, node_id=node_id, message_id=message_id, role=role, source="html_image", variant_role="image", pending=pending_sandbox)
        # Inline data URLs outside Markdown images too
        for m in DATA_URL_RE.finditer(text):
            self._add_inline_data(m.group(0), node_id=node_id, message_id=message_id, role=role, source="inline_data_url")
        # Plain http(s) URLs → references (not assets unless also explicit media above)
        for m in HTTP_URL_RE.finditer(text):
            u = _clean_url(m.group(0))
            if u.lower().startswith(("http://", "https://")):
                self._add_link(node_id, message_id, "text_url", u, label=None, hidden=hidden, source="message_text")
        # Sandbox links are recorded in a post-pass (need all candidates known).
        for m in SANDBOX_RE.finditer(text):
            raw = "sandbox:" + m.group(1) if not m.group(0).startswith("sandbox://") else m.group(0)
            # SANDBOX_RE group(0) already includes "sandbox:" and optional authority; normalize via match text
            raw = m.group(0)
            pending_sandbox.append(("text_sandbox_link", raw, ""))

    # ---------------- metadata media (search results, generated image widgets) ----------------
    def _scan_metadata_media(self, node_id: str, message_id: Optional[str], md: dict[str, Any], role: Optional[str], hidden: bool) -> None:
        # 1) search_result_groups entries
        groups = md.get("search_result_groups")
        if isinstance(groups, list):
            for gi, grp in enumerate(groups):
                if not isinstance(grp, dict):
                    continue
                entries = grp.get("entries")
                if not isinstance(entries, list):
                    continue
                for ei, entry in enumerate(entries):
                    if not isinstance(entry, dict):
                        continue
                    if _is_http_url(entry.get("url")):
                        self._add_link(node_id, message_id, "search_result", entry["url"], label=entry.get("title"), hidden=hidden, source="search_result_groups")
                    if _is_http_url(entry.get("thumbnail_url")):
                        logical_id = f"search:{node_id}:{gi}:{ei}"
                        self._register_logical(logical_id, {
                            "logicalMediaId": logical_id,
                            "origin": "search_result_group",
                            "title": entry.get("title"),
                            "sourcePageUrl": redact_url(entry["url"]) if _is_http_url(entry.get("url")) else None,
                        })
                        self._add_web_media(
                            entry["thumbnail_url"], node_id=node_id, message_id=message_id, role=role,
                            source="search_result_thumbnail", variant_role="search_thumbnail", kind_hint="image",
                            label=entry.get("title"), logical_media_id=logical_id,
                            extra={"sourcePageUrl": redact_url(entry["url"]) if _is_http_url(entry.get("url")) else None},
                        )
        # 2) generated image/search image widgets in model_dil_v2 appData
        model_dil = md.get("model_dil_v2")
        if isinstance(model_dil, dict):
            app_data = model_dil.get("appData")
            if isinstance(app_data, dict):
                self._scan_appdata(node_id, message_id, app_data, role, hidden)
        # 3) Some responses put generated image widgets directly under metadata.genui_components
        genui = md.get("genui_components")
        if isinstance(genui, dict):
            self._scan_component_container(node_id, message_id, genui, role, hidden)
        # 4) generic explicit media fields directly in metadata (not safe_urls)
        self._scan_metadata_explicit_media(node_id, message_id, md, role, hidden)

    def _register_logical(self, logical_id: str, info: dict[str, Any]) -> None:
        if logical_id not in self.logical_media:
            self.logical_media[logical_id] = info
            self.logical_media_order.append(logical_id)

    def _scan_appdata(self, node_id: str, message_id: Optional[str], app_data: dict[str, Any], role: Optional[str], hidden: bool) -> None:
        # Known location: opGenui.componentResults
        op = app_data.get("opGenui")
        if isinstance(op, dict) and isinstance(op.get("componentResults"), dict):
            self._scan_component_container(node_id, message_id, op["componentResults"], role, hidden)
        # Be tolerant of other appData containers carrying a componentResults map.
        for k, v in app_data.items():
            if k == "opGenui":
                continue
            if isinstance(v, dict) and isinstance(v.get("componentResults"), dict):
                self._scan_component_container(node_id, message_id, v["componentResults"], role, hidden)

    def _scan_component_container(self, node_id: str, message_id: Optional[str], components: dict[str, Any], role: Optional[str], hidden: bool) -> None:
        for comp_id, cr in components.items():
            if not isinstance(cr, dict):
                continue
            state = cr.get("state")
            if not isinstance(state, dict):
                continue
            comp_name = cr.get("componentName") or cr.get("name") or "widget"
            images = state.get("images")
            if isinstance(images, list):
                self._scan_widget_images(node_id, message_id, comp_id, comp_name, images, role, hidden)
            elif isinstance(state.get("image"), dict):
                self._scan_widget_images(node_id, message_id, comp_id, comp_name, [state["image"]], role, hidden)

    def _scan_widget_images(self, node_id: str, message_id: Optional[str], comp_id: str, comp_name: str, images: list[Any], role: Optional[str], hidden: bool) -> None:
        for idx, im in enumerate(images):
            if not isinstance(im, dict):
                continue
            if not any(_is_http_url(im.get(k)) for k in ("content_url", "thumbnail_url", "original_content_url", "url", "image_url")):
                continue
            # Only treat objects with actual image URLs as media; 'url' alone is a page link.
            has_image = any(_is_http_url(im.get(k)) for k in ("content_url", "thumbnail_url", "original_content_url", "image_url"))
            if not has_image:
                continue
            logical_id = f"widget:{node_id}:{comp_id}:{idx}"
            title = im.get("title") or im.get("caption") or im.get("name")
            query = im.get("image_search_query")
            source_page = im.get("url") if _is_http_url(im.get("url")) else None
            original = im.get("original_content_url") if _is_http_url(im.get("original_content_url")) else None
            self._register_logical(logical_id, {
                "logicalMediaId": logical_id,
                "origin": "generated_image_widget",
                "componentId": comp_id,
                "componentName": comp_name,
                "index": idx,
                "title": title,
                "imageSearchQuery": query,
                "sourcePageUrl": redact_url(source_page) if source_page else None,
                "sourceOriginalUrl": redact_url(original) if original and is_sensitive_url(original) else (canonicalize_http_url(original) if original else None),
                "sourceOriginalDownloaded": False,
            })
            if source_page:
                self._add_link(node_id, message_id, "media_source_page", source_page, label=title, hidden=hidden, source="image_widget")
            if original:
                self._add_link(node_id, message_id, "media_source_original", original, label=title, hidden=hidden, source="image_widget")
            common_extra = {
                "title": title,
                "imageSearchQuery": query,
                "sourcePageUrl": redact_url(source_page) if source_page else None,
                "sourceOriginalUrl": redact_url(original) if original and is_sensitive_url(original) else original,
                "logicalMediaId": logical_id,
                "componentName": comp_name,
            }
            for key, vrole in (("content_url", "full"), ("thumbnail_url", "thumbnail"), ("image_url", "image")):
                v = im.get(key)
                if _is_http_url(v):
                    self._add_web_media(
                        v, node_id=node_id, message_id=message_id, role=role,
                        source=f"image_widget:{key}", variant_role=vrole, kind_hint="image",
                        label=title, logical_media_id=logical_id,
                        extra={**common_extra, "variantKey": key},
                    )
            # 'url' in an image widget is the source page, handled above as link.

    def _scan_metadata_explicit_media(self, node_id: str, message_id: Optional[str], md: dict[str, Any], role: Optional[str], hidden: bool) -> None:
        # Explicit single media fields at metadata level (not generic safe_urls).
        for key, vrole, kind_hint in (("thumbnail_url", "thumbnail", "image"), ("image_url", "image", "image")):
            v = md.get(key)
            if _is_http_url(v):
                self._add_web_media(v, node_id=node_id, message_id=message_id, role=role, source=f"metadata:{key}", variant_role=vrole, kind_hint=kind_hint)
        # metadata.media objects listed explicitly
        media = md.get("media")
        if isinstance(media, list):
            for item in media:
                if isinstance(item, dict):
                    for key, vrole in (("url", "full"), ("thumbnail_url", "thumbnail"), ("image_url", "image")):
                        if _is_http_url(item.get(key)):
                            self._add_web_media(item[key], node_id=node_id, message_id=message_id, role=role, source="metadata:media", variant_role=vrole, kind_hint=item.get("type") or "image", label=item.get("title"))

    # ---------------- execution output ----------------
    def _scan_execution_output(self, node_id: str, message_id: Optional[str], msg: dict[str, Any], md: dict[str, Any], role: Optional[str]) -> None:
        agg = md.get("aggregate_result")
        if not isinstance(agg, dict):
            return
        messages = agg.get("messages")
        if not isinstance(messages, list):
            return
        for im in messages:
            if not isinstance(im, dict):
                continue
            is_img = im.get("message_type") == "image" or im.get("image_url")
            if is_img:
                iu = im.get("image_url")
                if isinstance(iu, str):
                    if iu.startswith(("file-service://", "sediment://", "file://")):
                        fid = _extract_file_id_from_pointer(iu)
                        if fid:
                            self._add_file_asset(fid, name="code_output_image", mime=im.get("mime_type") or "image/png", size=im.get("size_bytes"), node_id=node_id, message_id=message_id, role=role or "tool", ref_kind="execution_output_image", category_hint="generated", pointer=iu, extra_ref={"width": im.get("width"), "height": im.get("height"), "variantRole": "image"})
                    elif iu.startswith("data:"):
                        self._add_inline_data(iu, node_id=node_id, message_id=message_id, role=role, source="execution_output_image", label="code_output_image")
                    elif iu.startswith(("http://", "https://")):
                        self._add_web_media(iu, node_id=node_id, message_id=message_id, role=role, source="execution_output_image", variant_role="image", kind_hint="image", label="code_output_image")
                    else:
                        # Some payloads use another pointer scheme containing a file id.
                        fid = _extract_file_id_from_pointer(iu)
                        if fid:
                            self._add_file_asset(fid, name="code_output_image", mime=im.get("mime_type") or "image/png", size=im.get("size_bytes"), node_id=node_id, message_id=message_id, role=role or "tool", ref_kind="execution_output_image", category_hint="generated", pointer=iu)
            for key in ("attachments", "files"):
                arr = im.get(key)
                if isinstance(arr, list):
                    for d in arr:
                        if isinstance(d, dict):
                            self._scan_file_descriptor(node_id, message_id, d, role or "tool", source=f"execution_output_{key}")
        for key in ("attachments", "files", "files_v2"):
            arr = agg.get(key)
            if isinstance(arr, list):
                for d in arr:
                    if isinstance(d, dict):
                        self._scan_file_descriptor(node_id, message_id, d, role or "tool", source=f"execution_output_{key}")

    # ---------------- generic per-node scan ----------------
    def _scan_node(self, node_id: str) -> None:
        node, msg = self._node_context(node_id)
        if not msg:
            return
        message_id = msg.get("id") or node_id
        role = role_of(msg)
        hidden = is_hidden_message(msg)
        md = metadata_of(msg)
        self._scan_attachments(node_id, message_id, md, role)
        self._scan_content_references(node_id, message_id, md, role, hidden)
        self._scan_parts(node_id, message_id, msg, md, role, hidden)
        self._scan_execution_output(node_id, message_id, msg, md, role)
        self._scan_metadata_media(node_id, message_id, md, role, hidden)
        # Additional file descriptor lists in metadata (not the main attachments).
        for key in ("files", "files_v2", "file_attachments"):
            arr = md.get(key)
            if isinstance(arr, list):
                for d in arr:
                    if isinstance(d, dict):
                        self._scan_file_descriptor(node_id, message_id, d, role, source=f"metadata_{key}")

    # ---------------- sandbox post-pass ----------------
    def _record_sandbox(self, node_id: str, raw_sandbox: str) -> None:
        raw_sandbox = _clean_url(raw_sandbox)
        if not raw_sandbox.startswith("sandbox:"):
            return
        key = (node_id, raw_sandbox)
        if key in self._sandbox_seen:
            return
        self._sandbox_seen.add(key)
        path = raw_sandbox[len("sandbox:"):]
        # strip authority-like prefix (sandbox://host/path)
        if path.startswith("//"):
            parts = path[2:].split("/", 1)
            path = "/" + parts[1] if len(parts) > 1 else "/"
        name = os.path.basename(path.split("?", 1)[0])
        try:
            from urllib.parse import unquote
            name = unquote(name)
        except Exception:
            pass
        self.sandbox_occurrences.append({"nodeId": node_id, "sandboxUrl": raw_sandbox, "path": path, "name": name})

    def _resolve_sandboxes(self) -> None:
        name_to_assets: dict[str, list[Asset]] = {}
        for a in self.assets:
            if a.category == "web_media" or a.category == "inline":
                continue
            for nm in a.names:
                if nm:
                    name_to_assets.setdefault(nm, []).append(a)
        for occ in self.sandbox_occurrences:
            node_id = occ["nodeId"]
            name = occ["name"]
            sb = occ["sandboxUrl"]
            candidates = []
            for a in name_to_assets.get(name, []):
                if node_id in a.node_ids():
                    candidates.append(a)
            if not candidates:
                all_c = name_to_assets.get(name, [])
                if len(all_c) == 1:
                    candidates = all_c
                elif len(all_c) > 1:
                    candidates = []  # ambiguous by name alone
            matched: Optional[Asset] = None
            if len(candidates) == 1:
                matched = candidates[0]
            if matched is not None:
                matched.add_reference({"nodeId": node_id, "source": "sandbox", "sandboxPath": sb, "name": name})
                matched.extra.setdefault("sandboxPaths", [])
                if sb not in matched.extra["sandboxPaths"]:
                    matched.extra["sandboxPaths"].append(sb)
                occ["assetId"] = matched.asset_id
                self._add_source(matched, "sandbox")
                continue
            # No unique candidate: keep as a separate reference-only identity.
            reason = "sandbox_path_without_file_id" if not candidates else "ambiguous_sandbox_match"
            identity = f"sandbox:{occ['path']}"
            asset = self.assets_by_identity.get(identity)
            if asset is None:
                name_safe = sanitize_filename(name, fallback="sandbox-file")
                asset = self._new_asset(
                    identity,
                    category="generated",
                    kind=kind_from(None, name_safe, None),
                    original_name=name_safe,
                    status=STATUS_REFERENCE_ONLY,
                    reason_code=reason,
                    reason="Sandbox link found but no unique file identity is exposed in the share snapshot",
                    retryable=False,
                )
                asset.add_name(name_safe)
                asset.extra["sandbox"] = True
            asset.add_reference({"nodeId": node_id, "source": "sandbox", "sandboxPath": sb, "name": name})
            asset.extra.setdefault("sandboxPaths", [])
            if sb not in asset.extra["sandboxPaths"]:
                asset.extra["sandboxPaths"].append(sb)
            self._add_source(asset, "sandbox")
            occ["assetId"] = asset.asset_id

    def run(self) -> DiscoveryResult:
        for node_id in self.graph.order:
            self._scan_node(node_id)
        self._resolve_sandboxes()
        # Fill category/kind refinements from file names/mimes now that everything is merged.
        for a in self.assets:
            if a.category == "web_media":
                if a.kind == "unknown":
                    a.kind = kind_from(a.mime_declared, a.original_name or (a.names[0] if a.names else None), a.extra.get("variantRole"))
            elif a.category == "inline":
                if a.kind == "unknown":
                    a.kind = kind_from(a.mime_declared, a.original_name, None)
            else:
                if a.kind == "unknown":
                    a.kind = kind_from(a.mime_declared, a.original_name or (a.names[0] if a.names else None), None)
        counts = Counter()
        cats = Counter()
        kinds = Counter()
        roles = Counter()
        for a in self.assets:
            counts[a.status] += 1
            cats[a.category] += 1
            kinds[a.kind] += 1
            if a.variant_role:
                roles[a.variant_role] += 1
        stats = {
            "assets": len(self.assets),
            "logicalMediaGroups": len(self.logical_media),
            "webMediaAssets": sum(1 for a in self.assets if a.category == "web_media"),
            "inlineAssets": sum(1 for a in self.assets if a.category == "inline"),
            "fileAssets": sum(1 for a in self.assets if a.source_id and not a.identity.startswith(("url:", "inline:", "sandbox:"))),
            "referenceOnlyAssets": sum(1 for a in self.assets if a.status == STATUS_REFERENCE_ONLY),
            "linksOccurrences": len(self.links),
            "uniqueLinkUrls": len({l["url"] for l in self.links}),
            "categories": dict(sorted(cats.items())),
            "kinds": dict(sorted(kinds.items())),
            "statuses": dict(sorted(counts.items())),
            "variantRoles": dict(sorted(roles.items())),
            "fileReferenceOccurrences": self._file_ref_count,
            "sandboxOccurrences": len(self.sandbox_occurrences),
        }
        return DiscoveryResult(
            assets=self.assets,
            links=self.links,
            logical_media=[self.logical_media[k] for k in self.logical_media_order],
            sandbox_occurrences=self.sandbox_occurrences,
            warnings=self.warnings,
            stats=stats,
        )


def discover_assets(raw: dict[str, Any], graph: GraphInfo) -> DiscoveryResult:
    return _Discovery(raw, graph).run()
