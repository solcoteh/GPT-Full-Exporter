"""User selection of assets (all by default; type/category/id filters)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .models import Asset


@dataclass(frozen=True)
class SelectionSpec:
    include_types: tuple[str, ...] = ()
    exclude_types: tuple[str, ...] = ()
    include_ids: tuple[str, ...] = ()
    exclude_ids: tuple[str, ...] = ()

    def is_default_all(self) -> bool:
        return not (self.include_types or self.exclude_types or self.include_ids or self.exclude_ids)

    def to_dict(self) -> dict[str, Any]:
        return {
            "includeTypes": list(self.include_types),
            "excludeTypes": list(self.exclude_types),
            "includeIds": list(self.include_ids),
            "excludeIds": list(self.exclude_ids),
            "mode": "all" if self.is_default_all() else "filtered",
        }


@dataclass(frozen=True)
class ViewSpec:
    """Optional message/branch filter for rendered readable views.

    The raw snapshot, normalized conversation.json, manifest inventory and
    archive files are never filtered. Only rendered views (Markdown/HTML/TXT/PDF)
    are limited to the selected node paths (or exclude those subtrees).
    """

    include_nodes: tuple[str, ...] = ()
    exclude_nodes: tuple[str, ...] = ()

    def is_default(self) -> bool:
        return not (self.include_nodes or self.exclude_nodes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "includeNodes": list(self.include_nodes),
            "excludeNodes": list(self.exclude_nodes),
            "mode": "all" if self.is_default() else "filtered",
            "scopeNote": "Render-only selection. Raw JSON, normalized conversation.json, manifest inventory and archived files remain complete.",
        }

    @classmethod
    def from_dict(cls, data: Optional[dict[str, Any]]) -> "ViewSpec":
        data = data or {}
        if isinstance(data.get("spec"), dict):
            data = data["spec"]
        return cls(
            include_nodes=tuple(str(x) for x in (data.get("includeNodes") or data.get("include_nodes") or []) if str(x).strip()),
            exclude_nodes=tuple(str(x) for x in (data.get("excludeNodes") or data.get("exclude_nodes") or []) if str(x).strip()),
        )


def resolve_view(nodes: dict[str, Any], spec: Optional[ViewSpec] = None) -> dict[str, Any]:
    """Resolve include/exclude node tokens to concrete render node sets.

    - includeNodes: each valid node id includes the chain root -> node. With any
      include token supplied, only the union of those chains is rendered.
    - excludeNodes: each valid node id removes that node and all descendants.
    - Unknown tokens are reported in warnings (never silently ignored).
    """
    spec = spec or ViewSpec()
    node_order = sorted(
        nodes.keys(),
        key=lambda x: (nodes[x].get("orderIndex") is None, nodes[x].get("orderIndex") or 0, x),
    )
    parent: dict[str, Optional[str]] = {}
    children: dict[str, list[str]] = {nid: [] for nid in nodes}
    for nid, node in nodes.items():
        p = node.get("parent")
        p = str(p) if p is not None else None
        parent[nid] = p
        if p in children:
            children[p].append(nid)
    warnings: list[dict[str, Any]] = []
    include_valid: list[str] = []
    for tok in spec.include_nodes:
        if tok in nodes:
            if tok not in include_valid:
                include_valid.append(tok)
        else:
            warnings.append({"code": "view_node_not_found", "token": tok, "filter": "include"})
    exclude_valid: list[str] = []
    for tok in spec.exclude_nodes:
        if tok in nodes:
            if tok not in exclude_valid:
                exclude_valid.append(tok)
        else:
            warnings.append({"code": "view_node_not_found", "token": tok, "filter": "exclude"})

    if spec.include_nodes:
        active: set[str] = set()
        for tok in include_valid:
            cur: Optional[str] = tok
            seen: set[str] = set()
            while cur is not None and cur in nodes and cur not in seen:
                active.add(cur)
                seen.add(cur)
                cur = parent.get(cur)
    else:
        active = set(nodes.keys())

    removed: set[str] = set()
    for tok in exclude_valid:
        stack = [tok]
        while stack:
            cur = stack.pop()
            if cur in removed or cur not in nodes:
                continue
            removed.add(cur)
            stack.extend(children.get(cur, []))
    active -= removed
    active_ordered = [nid for nid in node_order if nid in active]
    return {
        "spec": spec.to_dict(),
        "filtered": bool(spec.include_nodes or spec.exclude_nodes),
        "includeNodeIds": include_valid,
        "excludeNodeIds": exclude_valid,
        "removedSubtreeNodeIds": [nid for nid in node_order if nid in removed],
        "activeNodeIds": active_ordered,
        "activeNodeCount": len(active_ordered),
        "totalNodeCount": len(nodes),
        "warnings": warnings,
    }


@dataclass
class SelectionResult:
    selected: set[str]
    excluded: set[str]
    reasons: dict[str, str] = field(default_factory=dict)
    spec: SelectionSpec = field(default_factory=SelectionSpec)
    warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def selected_count(self) -> int:
        return len(self.selected)

    @property
    def excluded_count(self) -> int:
        return len(self.excluded)


def asset_type_tokens(asset: Asset) -> set[str]:
    tokens = {asset.kind.lower(), asset.category.lower()}
    if asset.variant_role:
        tokens.add(asset.variant_role.lower())
    if asset.kind in ("image", "video", "audio"):
        tokens.add("media")
    if asset.category == "web_media":
        tokens.add("web")
    if asset.category == "inline":
        tokens.add("inline")
    if asset.category in ("uploaded", "generated"):
        tokens.add("file")
    return tokens


def asset_id_tokens(asset: Asset) -> set[str]:
    out = {asset.asset_id}
    if asset.source_id:
        out.add(asset.source_id)
    for n in asset.names:
        if n:
            out.add(n)
    if asset.original_name:
        out.add(asset.original_name)
    return out


def _type_matches(asset: Asset, token: str) -> bool:
    t = token.strip().lower()
    if not t:
        return False
    if t == "all":
        return True
    if t == "none":
        return False
    if t in ("other", "others", "other_files", "unknown", "unrecognized"):
        # "Other" selection option: files/programs whose type could not be recognized
        # (kind=unknown/other) or assets in the generic 'other' category. They are still
        # downloaded and archived byte-for-byte when selected (default: all).
        return asset.kind in ("other", "unknown") or asset.category == "other"
    if t in ("documents", "document"):
        return asset.kind == "document"
    if t in ("images", "image"):
        return asset.kind == "image"
    if t in ("videos", "video"):
        return asset.kind == "video"
    if t in ("audios", "audio"):
        return asset.kind == "audio"
    if t in ("archives", "archive"):
        return asset.kind == "archive"
    if t in ("texts", "text"):
        return asset.kind == "text"
    if t in ("codes", "code"):
        return asset.kind == "code"
    if t in ("files", "file"):
        return "file" in asset_type_tokens(asset)
    if t in ("web_media", "webmedia", "web", "external"):
        return asset.category == "web_media"
    return t in asset_type_tokens(asset)


def _id_matches(asset: Asset, token: str) -> bool:
    t = token.strip()
    if not t:
        return False
    if t in asset_id_tokens(asset):
        return True
    return False


def apply_selection(assets: Iterable[Asset], spec: Optional[SelectionSpec] = None) -> SelectionResult:
    spec = spec or SelectionSpec()
    assets = list(assets)
    selected: set[str] = set()
    excluded: set[str] = set()
    reasons: dict[str, str] = {}
    has_include = bool(spec.include_types or spec.include_ids)
    for a in assets:
        include_ok = True
        if has_include:
            include_ok = False
            if any(_type_matches(a, t) for t in spec.include_types):
                include_ok = True
            if not include_ok and any(_id_matches(a, i) for i in spec.include_ids):
                include_ok = True
        if not include_ok:
            excluded.add(a.asset_id)
            reasons[a.asset_id] = "not_in_include_filter"
            continue
        if any(_type_matches(a, t) for t in spec.exclude_types):
            excluded.add(a.asset_id)
            reasons[a.asset_id] = "exclude_type"
            continue
        if any(_id_matches(a, i) for i in spec.exclude_ids):
            excluded.add(a.asset_id)
            reasons[a.asset_id] = "exclude_id"
            continue
        selected.add(a.asset_id)
    warnings: list[dict[str, Any]] = []
    # Warn about include/exclude IDs that matched no known asset.
    known_ids: set[str] = set()
    for a in assets:
        known_ids.update(asset_id_tokens(a))
    for tok in list(spec.include_ids) + list(spec.exclude_ids):
        if tok and tok not in known_ids:
            warnings.append({"code": "selection_id_not_found", "token": tok})
    return SelectionResult(selected=selected, excluded=excluded, reasons=reasons, spec=spec, warnings=warnings)
