"""Conversation graph validation, traversal and message classification."""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from typing import Any, Iterable, Optional

from .errors import ERR_SCHEMA_UNKNOWN, SourceFormatError
from .models import GraphInfo

KNOWN_CONTENT_TYPES = {
    "text", "multimodal_text", "thoughts", "reasoning_recap", "code", "execution_output",
    "model_editable_context", "user_editable_context", "tether_quote", "tether_browsing_display",
    "system_error", "audio_transcription",
}


def role_of(message: dict[str, Any]) -> str:
    author = message.get("author")
    if isinstance(author, dict):
        return str(author.get("role") or "unknown")
    return "unknown"


def author_name(message: dict[str, Any]) -> Optional[str]:
    author = message.get("author")
    if isinstance(author, dict):
        name = author.get("name")
        return str(name) if name else None
    return None


def content_of(message: dict[str, Any]) -> dict[str, Any]:
    c = message.get("content")
    return c if isinstance(c, dict) else {}


def metadata_of(message: dict[str, Any]) -> dict[str, Any]:
    md = message.get("metadata")
    return md if isinstance(md, dict) else {}


def content_type_of(message: dict[str, Any]) -> str:
    c = content_of(message)
    return str(c.get("content_type") or "unknown")


def message_text(message: dict[str, Any]) -> str:
    """Extract exact textual content from a message's content object."""
    c = content_of(message)
    if not c:
        return ""
    ct = c.get("content_type")
    chunks: list[str] = []
    if ct in ("text", "multimodal_text"):
        parts = c.get("parts")
        if isinstance(parts, list):
            for p in parts:
                if isinstance(p, str):
                    chunks.append(p)
                elif isinstance(p, dict):
                    # Some tool/structured parts carry a text field; preserve it.
                    if isinstance(p.get("text"), str) and p.get("text"):
                        chunks.append(p["text"])
        if not chunks and isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct == "thoughts":
        thoughts = c.get("thoughts")
        if isinstance(thoughts, list):
            for t in thoughts:
                if isinstance(t, dict):
                    summary = str(t.get("summary") or "").strip()
                    body = str(t.get("content") or "").strip()
                    if summary and body and summary != body:
                        chunks.append(f"{summary}\n{body}")
                    elif body:
                        chunks.append(body)
                    elif summary:
                        chunks.append(summary)
                elif isinstance(t, str) and t:
                    chunks.append(t)
        if not chunks and isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct == "reasoning_recap":
        if isinstance(c.get("content"), str):
            chunks.append(c["content"])
    elif ct == "code":
        if isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct == "execution_output":
        if isinstance(c.get("text"), str):
            chunks.append(c["text"])
    elif ct in ("model_editable_context", "user_editable_context"):
        # Context is metadata, not a chat message; keep raw in content, no visible text.
        pass
    elif ct == "tether_quote":
        for k in ("title", "url", "text"):
            if isinstance(c.get(k), str) and c[k]:
                chunks.append(c[k])
    elif ct == "tether_browsing_display":
        for k in ("result", "summary", "title"):
            if isinstance(c.get(k), str) and c[k]:
                chunks.append(c[k])
    else:
        # Unknown content types: preserve any textual fields we can find.
        for k in ("text", "content"):
            if isinstance(c.get(k), str) and c[k]:
                chunks.append(c[k])
        parts = c.get("parts")
        if isinstance(parts, list):
            for p in parts:
                if isinstance(p, str):
                    chunks.append(p)
    return "\n".join(chunks)


def is_hidden_message(message: dict[str, Any]) -> bool:
    md = metadata_of(message)
    return bool(md.get("is_visually_hidden_from_conversation"))


def is_preamble_message(message: dict[str, Any]) -> bool:
    md = metadata_of(message)
    return bool(md.get("is_thinking_preamble_message"))


def recipient_of(message: dict[str, Any]) -> Optional[str]:
    r = message.get("recipient")
    return str(r) if r is not None else None


def is_tool_call_message(message: dict[str, Any]) -> bool:
    role = role_of(message)
    if role == "tool":
        return True
    rec = recipient_of(message)
    if role == "assistant" and rec not in (None, "all"):
        return True
    return False


def is_assistant_final_message(message: dict[str, Any]) -> bool:
    if role_of(message) != "assistant":
        return False
    if is_hidden_message(message) or is_preamble_message(message):
        return False
    if recipient_of(message) not in (None, "all"):
        return False
    if content_type_of(message) not in ("text", "multimodal_text"):
        return False
    text = message_text(message).strip()
    if text:
        return True
    parts = content_of(message).get("parts")
    if isinstance(parts, list):
        return any(isinstance(p, dict) and p.get("content_type") == "image_asset_pointer" for p in parts)
    return False


def classify_message(message: dict[str, Any]) -> dict[str, Any]:
    """Return a deterministic classification of a raw message."""
    role = role_of(message)
    ct = content_type_of(message)
    hidden = is_hidden_message(message)
    preamble = is_preamble_message(message)
    recipient = recipient_of(message)
    text = message_text(message)
    if role == "user":
        category = "user_message"
    elif is_assistant_final_message(message):
        category = "assistant_final"
    elif ct == "thoughts":
        category = "thoughts"
    elif ct == "reasoning_recap":
        category = "reasoning_recap"
    elif is_tool_call_message(message):
        category = "tool_message"
    elif role == "assistant" and ct in ("text", "multimodal_text"):
        category = "assistant_interim"
    elif ct in ("model_editable_context", "user_editable_context"):
        category = "context_metadata"
    elif ct == "code":
        category = "code"
    elif ct == "execution_output":
        category = "execution_output"
    elif role == "tool":
        category = "tool_message"
    else:
        category = "other"
    return {
        "role": role,
        "authorName": author_name(message),
        "recipient": recipient,
        "contentType": ct,
        "hidden": hidden,
        "isPreamble": preamble,
        "text": text,
        "textLength": len(text),
        "category": category,
        "unknownContentType": ct not in KNOWN_CONTENT_TYPES,
    }


def _find_leafs(mapping: dict[str, Any], children_map: dict[str, list[str]]) -> list[str]:
    return [nid for nid in mapping if not children_map.get(nid)]


def _node_create_time(node: dict[str, Any]) -> float:
    msg = node.get("message") if isinstance(node, dict) else None
    if isinstance(msg, dict):
        t = msg.get("create_time")
        if isinstance(t, (int, float)):
            return float(t)
    return 0.0


def analyze_graph(raw: dict[str, Any]) -> GraphInfo:
    warnings: list[dict[str, Any]] = []
    mapping = raw.get("mapping")
    if not isinstance(mapping, dict) or not mapping:
        raise SourceFormatError(ERR_SCHEMA_UNKNOWN, "Share response has no usable conversation mapping", retryable=False)
    mapping = {str(k): (v if isinstance(v, dict) else {}) for k, v in mapping.items()}

    children_map: dict[str, list[str]] = {nid: [] for nid in mapping}
    parent_map: dict[str, Optional[str]] = {}
    for nid, node in mapping.items():
        parent = node.get("parent")
        parent = str(parent) if parent is not None else None
        parent_map[nid] = parent
        explicit_children = node.get("children")
        if isinstance(explicit_children, list):
            for ch in explicit_children:
                ch = str(ch)
                if ch in mapping and ch not in children_map[nid]:
                    children_map[nid].append(ch)
        if parent is not None:
            if parent in mapping:
                if nid not in children_map[parent]:
                    children_map[parent].append(nid)
            else:
                warnings.append({"code": "missing_parent", "nodeId": nid, "parent": parent})
    # Any child listed but with missing parent entry still counts as child of listed parent only if exists.
    for nid in mapping:
        # Ensure children map only references known nodes.
        children_map[nid] = [c for c in children_map[nid] if c in mapping]
    # Also make sure every known parent relation is reflected even if only parent field exists (done above).
    # Explicit children lists that disagree with parent fields are recorded.
    for parent, kids in children_map.items():
        for kid in kids:
            if parent_map.get(kid) not in (parent, None):
                warnings.append({"code": "parent_child_conflict", "nodeId": kid, "listedParent": parent, "parentField": parent_map.get(kid)})

    # Detect cycles via parent chain.
    cycle_nodes: set[str] = set()
    state: dict[str, int] = {}

    def visit(nid: str) -> None:
        if state.get(nid) == 1:
            cycle_nodes.add(nid)
            return
        if state.get(nid) == 2:
            return
        state[nid] = 1
        p = parent_map.get(nid)
        if p in mapping:
            visit(p)
        state[nid] = 2

    for nid in mapping:
        visit(nid)
    if cycle_nodes:
        warnings.append({"code": "graph_cycle", "nodes": sorted(cycle_nodes)})

    # Select current node.
    current = raw.get("current_node")
    current = str(current) if current is not None else None
    if current not in mapping:
        leaves = _find_leafs(mapping, children_map)
        leaves.sort(key=lambda nid: (_node_create_time(mapping[nid]), nid), reverse=True)
        chosen = leaves[0] if leaves else next(iter(mapping))
        warnings.append({"code": "current_node_missing", "reported": current, "chosen": chosen})
        current = chosen

    # Current path (current -> root), cycle-safe.
    path_rev: list[str] = []
    seen: set[str] = set()
    nid: Optional[str] = current
    while nid is not None and nid in mapping and nid not in seen:
        seen.add(nid)
        path_rev.append(nid)
        nid = parent_map.get(nid)
    if nid in seen:
        warnings.append({"code": "graph_cycle_on_current_path", "nodeId": nid})
    path = list(reversed(path_rev))
    path_set = set(path)

    # Leaf nodes (for diagnostics)
    leaves = _find_leafs(mapping, children_map)
    leaves.sort(key=lambda nid: (_node_create_time(mapping[nid]), nid))

    # Off-path nodes and branch roots.
    off_path = [nid for nid in mapping if nid not in path_set]
    branch_roots: list[str] = []
    branch_of: dict[str, str] = {}

    def root_branch_for(nid: str) -> str:
        seen_local: set[str] = set()
        cur = nid
        while cur not in path_set:
            if cur in seen_local:
                break
            seen_local.add(cur)
            p = parent_map.get(cur)
            if p is None or p in path_set or p not in mapping:
                break
            cur = p
        return cur

    groups: dict[str, list[str]] = defaultdict(list)
    for nid in off_path:
        root = root_branch_for(nid)
        branch_of[nid] = root
        groups[root].append(nid)
    branch_roots = sorted(groups.keys(), key=lambda nid: (_node_create_time(mapping[nid]), nid))
    branches: list[dict[str, Any]] = []
    for root in branch_roots:
        members = sorted(groups[root], key=lambda nid: (_node_create_time(mapping[nid]), nid))
        members_incl = members
        branches.append({
            "rootNodeId": root,
            "nodeIds": members_incl,
            "size": len(members_incl),
            "parentOnPath": parent_map.get(root) if parent_map.get(root) in path_set else None,
            "createTime": _node_create_time(mapping[root]) or None,
        })

    # Deterministic processing order: current path first, then off-path nodes.
    off_sorted = sorted(off_path, key=lambda nid: (_node_create_time(mapping[nid]), nid))
    order = path + off_sorted

    # Counts
    def empty_counts() -> dict[str, Any]:
        return {
            "nodes": 0,
            "nodesWithMessage": 0,
            "userMessages": 0,
            "visibleUserMessages": 0,
            "assistantFinal": 0,
            "assistantInterim": 0,
            "thoughts": 0,
            "reasoningRecaps": 0,
            "toolMessages": 0,
            "hidden": 0,
            "metadataContextNodes": 0,
            "codeNodes": 0,
            "executionOutputNodes": 0,
            "unknownContentTypeNodes": 0,
            "emptyTextNodes": 0,
            "contentTypes": {},
            "categories": {},
        }

    path_counts = empty_counts()
    all_counts = empty_counts()
    unknown_types: Counter[str] = Counter()
    ct_path: Counter[str] = Counter()
    ct_all: Counter[str] = Counter()
    cat_path: Counter[str] = Counter()
    cat_all: Counter[str] = Counter()
    category_fields = {
        "user_message": "userMessages",
        "assistant_final": "assistantFinal",
        "assistant_interim": "assistantInterim",
        "thoughts": "thoughts",
        "reasoning_recap": "reasoningRecaps",
        "tool_message": "toolMessages",
        "context_metadata": "metadataContextNodes",
        "code": "codeNodes",
        "execution_output": "executionOutputNodes",
    }

    for nid in order:
        node = mapping[nid]
        msg = node.get("message")
        targets = [all_counts] + ([path_counts] if nid in path_set else [])
        for counts in targets:
            counts["nodes"] += 1
            if not isinstance(msg, dict) or not msg:
                continue
            counts["nodesWithMessage"] += 1
            cls = classify_message(msg)
            field_name = category_fields.get(cls["category"])
            if field_name:
                counts[field_name] = counts.get(field_name, 0) + 1
            if cls["hidden"]:
                counts["hidden"] += 1
            if cls["role"] == "user" and not cls["hidden"]:
                counts["visibleUserMessages"] += 1
            if cls["unknownContentType"]:
                counts["unknownContentTypeNodes"] += 1
            if not cls["text"].strip() and cls["category"] != "assistant_final":
                counts["emptyTextNodes"] += 1
            if counts is path_counts:
                ct_path[cls["contentType"]] += 1
                cat_path[cls["category"]] += 1
            ct_all[cls["contentType"]] += 1
            cat_all[cls["category"]] += 1
            if cls["unknownContentType"]:
                unknown_types[cls["contentType"]] += 1
    path_counts["contentTypes"] = dict(sorted(ct_path.items()))
    path_counts["categories"] = dict(sorted(cat_path.items()))
    all_counts["contentTypes"] = dict(sorted(ct_all.items()))
    all_counts["categories"] = dict(sorted(cat_all.items()))
    # Keep explicit aliases used by tests/docs.
    path_counts["visibleUserMessages"] = path_counts.get("visibleUserMessages", 0)
    all_counts["unknownContentTypeNames"] = sorted(unknown_types)

    counts = {
        "totalNodes": len(mapping),
        "currentPathNodes": len(path),
        "offPathNodes": len(off_path),
        "branchCount": len(branches),
        "leafNodes": len(leaves),
        "path": path_counts,
        "all": all_counts,
        "unknownContentTypes": dict(sorted(unknown_types.items())),
        "warnings": warnings,
    }
    return GraphInfo(
        raw=raw,
        mapping=mapping,
        current_node=current,
        path=path,
        order=order,
        off_path=off_path,
        branch_roots=branch_roots,
        branches=branches,
        counts=counts,
        warnings=warnings,
        leaf_nodes=leaves,
    )
