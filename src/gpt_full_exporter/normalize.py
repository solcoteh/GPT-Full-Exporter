"""Build normalized conversation, links document and compact asset summaries."""
from __future__ import annotations

import hashlib
import json
from typing import Any, Optional
from urllib.parse import urlsplit

from .discovery import DiscoveryResult, _extract_file_id_from_pointer  # internal helper reuse
from .graph import GraphInfo, classify_message, content_of, content_type_of, metadata_of, message_text, role_of, author_name, recipient_of
from .models import Asset, base_document_header, utc_now_iso
from .share_provider import AcquiredShare
from .url_policy import is_sensitive_url, redact_url
from .version import LINKS_SCHEMA, SCHEMA_VERSION


def _normalized_parts(content: dict[str, Any], node_assets: list[Asset]) -> list[Any]:
    parts = content.get("parts")
    out: list[Any] = []
    if not isinstance(parts, list):
        if isinstance(content.get("text"), str):
            out.append(content["text"])
        return out
    by_ref_pointer: dict[str, Asset] = {}
    for a in node_assets:
        for ref in a.references:
            p = ref.get("pointer")
            if p:
                by_ref_pointer[p] = a
    for p in parts:
        if isinstance(p, str):
            out.append(p)
        elif isinstance(p, dict):
            ap = p.get("asset_pointer")
            fid = _extract_file_id_from_pointer(ap) if isinstance(ap, str) else None
            asset_id = None
            if fid:
                for a in node_assets:
                    if a.source_id == fid:
                        asset_id = a.asset_id
                        break
            item = {
                "object": True,
                "contentType": p.get("content_type"),
                "assetPointer": redact_url(ap) if isinstance(ap, str) and is_sensitive_url(ap) else (ap if isinstance(ap, str) else None),
                "fileId": fid,
                "assetId": asset_id,
            }
            for k in ("width", "height", "size_bytes", "text", "mime_type"):
                if k in p and p[k] is not None:
                    item[k] = p[k] if k != "text" or isinstance(p[k], str) else str(p[k])[:200]
            out.append(item)
        else:
            out.append({"_rawScalar": str(p)[:200]})
    return out


def _asset_summary(a: Asset) -> dict[str, Any]:
    return {
        "assetId": a.asset_id,
        "identity": a.identity,
        "sourceId": a.source_id,
        "category": a.category,
        "kind": a.kind,
        "variantRole": a.variant_role,
        "parentMediaId": a.parent_media_id,
        "originalName": a.original_name,
        "status": a.status,
        "reasonCode": a.reason_code,
        "storagePath": a.storage_path,
        "sizeDeclared": a.size_declared,
        "sizeActual": a.size_actual,
        "mimeDeclared": a.mime_declared,
        "mimeDetected": a.mime_detected,
        "sha256": a.sha256,
        "sourceUrl": a.source_url,
    }


def build_normalized_conversation(acq: AcquiredShare, graph: GraphInfo, discovery: DiscoveryResult) -> dict[str, Any]:
    raw = acq.raw
    mapping = graph.mapping
    assets = discovery.assets
    assets_by_node: dict[str, list[Asset]] = {}
    for a in assets:
        for nid in a.node_ids():
            assets_by_node.setdefault(nid, []).append(a)

    nodes: dict[str, Any] = {}
    messages: list[dict[str, Any]] = []
    path_index = {nid: i for i, nid in enumerate(graph.path)}
    order_index = {nid: i for i, nid in enumerate(graph.order)}
    for nid in graph.order:
        node = graph.node(nid)
        msg = graph.message(nid)
        cls = classify_message(msg) if msg else None
        message_id = (msg.get("id") if isinstance(msg, dict) else None) or nid
        parent = node.get("parent")
        children = node.get("children") if isinstance(node.get("children"), list) else []
        content = content_of(msg) if msg else None
        md = metadata_of(msg) if msg else {}
        node_assets = assets_by_node.get(nid, [])
        node_assets_sorted = sorted(node_assets, key=lambda a: a.asset_id)
        norm = {
            "nodeId": nid,
            "parent": parent,
            "children": children,
            "messageId": message_id,
            "orderIndex": order_index.get(nid),
            "onCurrentPath": nid in path_index,
            "pathIndex": path_index.get(nid),
            "role": cls["role"] if cls else None,
            "authorName": cls["authorName"] if cls else None,
            "recipient": cls["recipient"] if cls else None,
            "channel": msg.get("channel") if isinstance(msg, dict) else None,
            "contentType": cls["contentType"] if cls else None,
            "category": cls["category"] if cls else "missing_message",
            "hidden": bool(cls["hidden"]) if cls else False,
            "isPreamble": bool(cls["isPreamble"]) if cls else False,
            "status": msg.get("status") if isinstance(msg, dict) else None,
            "createTime": msg.get("create_time") if isinstance(msg, dict) else None,
            "updateTime": msg.get("update_time") if isinstance(msg, dict) else None,
            "text": cls["text"] if cls else "",
            "parts": _normalized_parts(content, node_assets_sorted) if content else [],
            "content": content,  # exact raw content for lossless-oriented normalized data
            "metadataSummary": {
                "attachmentIds": [x.get("id") for x in (md.get("attachments") or []) if isinstance(x, dict) and x.get("id")],
                "contentReferenceTypes": sorted({str(r.get("type")) for r in (md.get("content_references") or []) if isinstance(r, dict)}),
                "isVisuallyHiddenFromConversation": bool(md.get("is_visually_hidden_from_conversation")),
                "isThinkingPreambleMessage": bool(md.get("is_thinking_preamble_message")),
                "modelSlug": md.get("model_slug") or md.get("resolved_model_slug"),
                "imageGenTitle": md.get("image_gen_title"),
                "hasAggregateResult": isinstance(md.get("aggregate_result"), dict),
                "hasSearchResultGroups": isinstance(md.get("search_result_groups"), list),
                "hasGenuiComponents": bool(md.get("genui_components") or ((md.get("model_dil_v2") or {}).get("appData") if isinstance(md.get("model_dil_v2"), dict) else None)),
            },
            "assetIds": [a.asset_id for a in node_assets_sorted],
            "unknownContentType": bool(cls["unknownContentType"]) if cls else True,
        }
        nodes[nid] = norm
        if nid in path_index:
            messages.append({
                "nodeId": nid,
                "messageId": message_id,
                "role": norm["role"],
                "authorName": norm["authorName"],
                "recipient": norm["recipient"],
                "contentType": norm["contentType"],
                "category": norm["category"],
                "hidden": norm["hidden"],
                "isPreamble": norm["isPreamble"],
                "createTime": norm["createTime"],
                "updateTime": norm["updateTime"],
                "text": norm["text"],
                "parts": norm["parts"],
                "assetIds": norm["assetIds"],
            })

    title = raw.get("title")
    source = {
        "provider": acq.share.provider,
        "shareId": acq.share.share_id,
        "shareUrl": acq.share.canonical_url,
        "originalInputUrl": acq.share.original_url,
        "title": title,
        "model": raw.get("default_model_slug") or raw.get("model"),
        "createTime": raw.get("create_time"),
        "updateTime": raw.get("update_time"),
        "conversationId": raw.get("conversation_id") or acq.share.share_id,
        "isPublic": raw.get("is_public"),
        "isTemporaryChat": raw.get("is_temporary_chat"),
        "languageHint": None,
    }
    doc = base_document_header()
    doc.update({
        "schemaVersion": SCHEMA_VERSION,
        "documentType": "normalized_conversation",
        "source": source,
        "rawSnapshot": {
            "path": "raw/share-response.json",
            "bytes": len(acq.raw_bytes),
            "sha256": acq.raw_sha256,
            "exactServerBytes": acq.raw_exact_server_bytes,
            "acquisitionMethod": acq.method,
            "parserVersion": acq.parser_version,
        },
        "conversation": {
            "id": source["conversationId"],
            "title": title,
            "currentNode": graph.current_node,
            "currentPath": graph.path,
            "currentPathLength": len(graph.path),
            "totalNodes": len(mapping),
            "offPathNodes": len(graph.off_path),
            "branchCount": len(graph.branches),
            "branches": graph.branches,
            "counts": graph.counts,
        },
        "nodes": nodes,
        "messages": messages,
        "assets": [_asset_summary(a) for a in sorted(assets, key=lambda x: x.asset_id)],
        "logicalMediaGroups": discovery.logical_media,
        "assetStats": discovery.stats,
        "acquisition": acq.to_public_dict(),
        "linksDocument": "links.json",
        "inventoryDocument": "manifest.json",
        "coverageDocument": "report.json",
        "notes": [
            "Raw server bytes are stored separately in raw/share-response.json.",
            "Normalized nodes keep the exact raw content object; metadataSummary is informational only.",
            "Signed or sensitive URLs are redacted in reports; transient download URLs are never persisted to manifest.",
        ],
    })
    return doc


def build_links_document(acq: AcquiredShare, graph: GraphInfo, discovery: DiscoveryResult) -> dict[str, Any]:
    links = discovery.links
    unique: dict[str, dict[str, Any]] = {}
    for l in links:
        u = l["url"]
        item = unique.setdefault(u, {"url": u, "sensitive": l.get("sensitive", False), "kinds": [], "count": 0, "nodes": []})
        if l["kind"] not in item["kinds"]:
            item["kinds"].append(l["kind"])
        item["count"] += 1
        if l["nodeId"] not in item["nodes"]:
            item["nodes"].append(l["nodeId"])
    file_refs: list[dict[str, Any]] = []
    for a in sorted(discovery.assets, key=lambda x: x.asset_id):
        for ref in a.references:
            file_refs.append({
                "assetId": a.asset_id,
                "sourceId": a.source_id,
                "originalName": a.original_name,
                "category": a.category,
                "kind": a.kind,
                "status": a.status,
                **{k: v for k, v in ref.items() if k in ("nodeId", "messageId", "source", "pointer", "sandboxPath", "role", "variantRole", "attachmentSource", "libraryFileId")},
            })
    doc = {
        "schemaVersion": LINKS_SCHEMA,
        "exportVersion": base_document_header()["exportVersion"],
        "generatedAt": utc_now_iso(),
        "source": {
            "shareId": acq.share.share_id,
            "shareUrl": acq.share.canonical_url,
            "title": acq.raw.get("title"),
        },
        "links": links,
        "uniqueLinks": sorted(unique.values(), key=lambda x: (-x["count"], x["url"])),
        "fileReferences": file_refs,
        "logicalMediaGroups": discovery.logical_media,
        "notes": [
            "Links are recorded, not crawled. Only explicit displayed media (inline images, media widgets, search-result thumbnails) are downloaded as assets.",
            "Sensitive/signed URLs are redacted; transient signed download URLs are never written to report/log files.",
        ],
    }
    return doc
