"""Offline renderers: Markdown (visible + full), safe HTML, plain text."""
from __future__ import annotations

import html
import json
import os
import re
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, unquote

from .file_utils import sanitize_filename
from .markdown_safe import render_markdown_to_html
from .models import Asset, utc_now_iso

SANDBOX_LINK_RE = re.compile(r"(!?)\[([^\]]*)\]\(\s*(sandbox:[^)\s]+)\s*\)")
MD_IMAGE_LINK_RE = re.compile(r"!\[([^\]]*)\]\(\s*([^)\s]+)\s*\)")


def _rel_url(path: str) -> str:
    return "/".join(quote(seg, safe="") for seg in path.replace("\\", "/").split("/"))


def _md_escape_label(text: str) -> str:
    return str(text).replace("[", "\\[").replace("]", "\\]")


def _human_size(n: Optional[int]) -> str:
    if n is None:
        return "unknown"
    n = int(n)
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB", "TB"):
        nf = n / 1024.0
        if nf < 1024 or unit == "TB":
            return f"{nf:.1f} {unit}"
        n = int(nf) if False else n  # keep type; compute directly below
    return f"{n} B"


def fmt_bytes(n: Optional[int]) -> str:
    if n is None:
        return "unknown"
    n = float(n)
    if n < 1024:
        return f"{int(n)} B"
    for unit in ("KB", "MB", "GB", "TB"):
        n /= 1024.0
        if n < 1024 or unit == "TB":
            return f"{n:.1f} {unit}"
    return f"{int(n)} B"


class Renderer:
    def __init__(self, normalized: dict[str, Any], assets: list[Asset], links_doc: dict[str, Any], view: Optional[dict[str, Any]] = None) -> None:
        self.normalized = normalized
        self.assets = sorted(assets, key=lambda a: a.asset_id)
        self.assets_by_id = {a.asset_id: a for a in self.assets}
        self.links_doc = links_doc
        self.nodes = normalized.get("nodes", {})
        self.path: list[str] = list(normalized.get("conversation", {}).get("currentPath") or [])
        self.view: dict[str, Any] = dict(view or {})
        self.node_order: list[str] = sorted(
            self.nodes.keys(),
            key=lambda x: (self.nodes[x].get("orderIndex") is None, self.nodes[x].get("orderIndex") or 0, x),
        )
        if "activeNodeIds" in self.view and isinstance(self.view.get("activeNodeIds"), list):
            self.active_node_ids: list[str] = [nid for nid in self.node_order if nid in set(self.view.get("activeNodeIds") or [])]
        else:
            self.active_node_ids = list(self.node_order)
        self.active_set: set[str] = set(self.active_node_ids)
        self.view_filtered = bool(self.view.get("filtered"))
        self._include_mode = bool(self.view.get("includeNodeIds"))
        self.assets_by_node: dict[str, list[Asset]] = {}
        self.sandbox_map: dict[tuple[str, str], Asset] = {}
        self.web_media_by_node: dict[str, list[Asset]] = {}
        for a in self.assets:
            for nid in a.node_ids():
                self.assets_by_node.setdefault(nid, []).append(a)
                if a.category == "web_media":
                    self.web_media_by_node.setdefault(nid, []).append(a)
            if a.category != "web_media":
                for ref in a.references:
                    if ref.get("source") == "sandbox" and ref.get("sandboxPath") and ref.get("nodeId"):
                        self.sandbox_map[(ref["nodeId"], ref["sandboxPath"])] = a
                for sp in (a.extra.get("sandboxPaths") or []):
                    pass
        self._visible_nodes = self._compute_visible_nodes()

    # ---------------- visibility ----------------
    def _is_visible_node(self, node: dict[str, Any]) -> bool:
        if node.get("hidden") or node.get("isPreamble"):
            return False
        role = node.get("role")
        if role not in ("user", "assistant"):
            return False
        ct = node.get("contentType")
        if ct not in ("text", "multimodal_text"):
            return False
        rec = node.get("recipient")
        if rec not in (None, "all"):
            return False
        return True

    def _compute_visible_nodes(self) -> list[str]:
        out: list[str] = []
        if self._include_mode:
            # A chosen branch/message path or union of paths: all visible messages on active nodes in graph order.
            for nid in self.node_order:
                if nid not in self.active_set:
                    continue
                node = self.nodes.get(nid)
                if node and self._is_visible_node(node):
                    out.append(nid)
            return out
        for nid in self.path:
            if nid not in self.active_set:
                continue
            node = self.nodes.get(nid)
            if node and self._is_visible_node(node):
                out.append(nid)
        return out

    def view_note_markdown(self) -> str:
        if not self.view_filtered:
            return ""
        spec = self.view.get("spec") or {}
        inc = ", ".join(f"`{x}`" for x in (self.view.get("includeNodeIds") or [])) or "—"
        exc = ", ".join(f"`{x}`" for x in (self.view.get("excludeNodeIds") or [])) or "—"
        return (
            f"> **View selection applied.** Included paths end at: {inc}. Excluded subtrees start at: {exc}. "
            f"Rendered nodes: {self.view.get('activeNodeCount')}/{self.view.get('totalNodeCount', len(self.nodes))}. "
            "Raw JSON, normalized `conversation.json`, manifest inventory, archived files and links are complete and were not filtered.\n"
        )

    def view_note_html(self) -> str:
        if not self.view_filtered:
            return ""
        inc = ", ".join(html.escape(str(x)) for x in (self.view.get("includeNodeIds") or [])) or "—"
        exc = ", ".join(html.escape(str(x)) for x in (self.view.get("excludeNodeIds") or [])) or "—"
        return (
            "<p class='view-note'><strong>View selection applied.</strong> "
            f"Included paths end at: {inc}. Excluded subtrees start at: {exc}. "
            f"Rendered nodes: {html.escape(str(self.view.get('activeNodeCount')))}/{html.escape(str(self.view.get('totalNodeCount', len(self.nodes))))}. "
            "Raw JSON, normalized conversation.json, manifest inventory and archived files remain complete.</p>"
        )

    # ---------------- text rewriting ----------------
    def _local_target_for_sandbox(self, node_id: str, raw_target: str, label: str = "") -> tuple[Optional[Asset], Optional[str]]:
        target = raw_target.strip()
        candidates = [target]
        if target.startswith("sandbox:") and not target.startswith("sandbox:/"):
            # normalize authority form
            candidates.append("sandbox:" + target[len("sandbox:"):].split("/", 3)[-1] if target.count("/") >= 3 else target)
        for t in candidates:
            a = self.sandbox_map.get((node_id, t))
            if a is None:
                # try by basename among assets at this node
                base = os.path.basename(t.split("?", 1)[0])
                try:
                    base = unquote(base)
                except Exception:
                    pass
                matches = [x for x in self.assets_by_node.get(node_id, []) if base and base in x.names]
                if len(matches) == 1:
                    a = matches[0]
            if a is not None:
                return a, None
        return None, None

    def _rewrite_text(self, node_id: str, text: str) -> str:
        if not text:
            return ""
        # Rewrite sandbox links (Markdown links and plain links).
        def _sb_repl(m: re.Match[str]) -> str:
            bang, label, target = m.group(1), m.group(2), m.group(3)
            asset, _ = self._local_target_for_sandbox(node_id, target, label)
            if asset is not None and asset.status == "verified" and asset.storage_path:
                return f"{bang}[{label}]({_rel_url(asset.storage_path)})"
            if asset is not None:
                return f"{bang}[{label}]({target}) _(file status: {asset.status}{' — ' + asset.reason_code if asset.reason_code else ''})_"
            return m.group(0)

        text2 = SANDBOX_LINK_RE.sub(_sb_repl, text)
        # Rewrite markdown images: use local path only when we have a verified matching asset;
        # otherwise render a clear placeholder instead of silently keeping a dead/remote image.
        def _img_repl(m: re.Match[str]) -> str:
            alt, target = m.group(1), m.group(2)
            if target.startswith("sandbox:"):
                asset, _ = self._local_target_for_sandbox(node_id, target, alt)
            elif target.startswith("data:"):
                asset = next((a for a in self.assets_by_node.get(node_id, []) if a.category == "inline" and a.mime_detected and target.startswith(f"data:{a.mime_declared}")), None)
                if asset is None:
                    asset = next((a for a in self.assets_by_node.get(node_id, []) if a.category == "inline"), None)
            else:
                # Match web media by URL identity (runtime source URL or source_url)
                asset = None
                for a in self.assets_by_node.get(node_id, []):
                    if a.category != "web_media":
                        continue
                    dl = a.runtime.get("download_url") or a.source_url
                    if dl == target or a.source_url == target:
                        asset = a
                        break
            if asset is not None and asset.status == "verified" and asset.storage_path:
                return f"![{_md_escape_label(alt)}]({_rel_url(asset.storage_path)})"
            if asset is not None:
                return f"[Image: {alt or 'image'} — {asset.status}{' (' + asset.reason_code + ')' if asset.reason_code else ''}]"
            if target.startswith(("http://", "https://")):
                return f"[Image: {alt or 'image'} — not archived]"
            return m.group(0)

        text2 = MD_IMAGE_LINK_RE.sub(_img_repl, text2)
        return text2

    # ---------------- attachment lines ----------------
    def _attachment_lines(self, node_id: str, *, for_visible: bool = True) -> list[str]:
        lines: list[str] = []
        node = self.nodes.get(node_id, {})
        assets = sorted(self.assets_by_node.get(node_id, []), key=lambda a: a.asset_id)
        if not assets:
            return lines
        # For visible view, show chat file assets and inline assets; web media handled separately.
        for a in assets:
            if for_visible and a.category == "web_media":
                continue
            label = a.original_name or (a.names[0] if a.names else a.asset_id)
            if a.status == "verified" and a.storage_path:
                url = _rel_url(a.storage_path)
                size_txt = fmt_bytes(a.size_actual if a.size_actual is not None else a.size_declared)
                if a.kind == "image":
                    lines.append(f"- ![{_md_escape_label(label)}]({url}) — [{_md_escape_label(label)}]({url}) — verified, {size_txt}")
                else:
                    lines.append(f"- [{_md_escape_label(label)}]({url}) — verified, {size_txt}")
            else:
                extra = f" ({a.reason_code})" if a.reason_code else ""
                lines.append(f"- {_md_escape_label(label)} — {a.status}{extra}")
        return lines

    def _message_markdown(self, node_id: str) -> str:
        node = self.nodes.get(node_id, {})
        text = str(node.get("text") or "")
        body = self._rewrite_text(node_id, text).strip()
        att_lines = self._attachment_lines(node_id, for_visible=True)
        parts = []
        if body:
            parts.append(body)
        if att_lines:
            parts.append("**Attachments / files:**\n" + "\n".join(att_lines))
        return "\n\n".join(parts)

    # ---------------- visible markdown ----------------
    def render_visible_markdown(self, *, title: Optional[str] = None) -> str:
        src = self.normalized.get("source", {})
        lines: list[str] = [f"# {title or (src.get('title') or 'ChatGPT Share').strip()}\n"]
        lines.append(
            f"- **Source:** {src.get('shareUrl')}\n"
            f"- **Model:** {src.get('model')}\n"
            f"- **Conversation ID:** {src.get('conversationId')}\n"
            f"- **Created:** {src.get('createTime')}\n"
            f"- **Updated:** {src.get('updateTime')}\n"
            f"- **Rendered:** {utc_now_iso()}\n"
        )
        lines.append("> Offline readable view. File references point to local files only when they were verified and archived. See `conversation.md` for extended/internal data, `manifest.json` for the full inventory, `links.json` for all references, and `report.json` for coverage and limitations.\n")
        note = self.view_note_markdown()
        if note:
            lines.append(note)
        for nid in self._visible_nodes:
            node = self.nodes.get(nid, {})
            role = "User" if node.get("role") == "user" else "Assistant"
            body = self._message_markdown(nid)
            if not body.strip():
                continue
            lines.append(f"## {role}\n\n{body}\n")
            # Show web media archived at this node as a short count; full gallery in extended/html.
            wm = self.web_media_by_node.get(nid, [])
            if wm:
                verified = sum(1 for a in wm if a.status == "verified")
                lines.append(f"_Archived web media at this message: {verified}/{len(wm)} variants verified (see `conversation.md` / `conversation.html` or `manifest.json`)._\n")
        return "\n".join(lines).rstrip() + "\n"

    # ---------------- full markdown ----------------
    def _asset_table_md(self) -> str:
        lines = ["| Asset ID | Category | Kind | Variant | Original name | Status | Size | Path | Reason |", "|---|---|---|---|---|---|---|---|---|"]
        for a in self.assets:
            name = (a.original_name or (a.names[0] if a.names else "")).replace("|", "\\|")
            path = a.storage_path or ""
            reason = (a.reason_code or a.reason or "").replace("|", "\\|")
            size = fmt_bytes(a.size_actual if a.size_actual is not None else a.size_declared)
            lines.append(f"| {a.asset_id} | {a.category} | {a.kind} | {a.variant_role or ''} | {name} | {a.status} | {size} | {path} | {reason} |")
        return "\n".join(lines)

    def _extended_block_md(self, node_id: str) -> str:
        node = self.nodes.get(node_id, {})
        role = node.get("role") or "unknown"
        ct = node.get("contentType") or "unknown"
        cat = node.get("category") or ""
        bits = [role, ct]
        if cat:
            bits.append(cat)
        if node.get("hidden"):
            bits.append("hidden")
        if node.get("isPreamble"):
            bits.append("preamble")
        if node.get("recipient") and node.get("recipient") not in (None, "all"):
            bits.append(f"recipient={node.get('recipient')}")
        if not node.get("onCurrentPath"):
            bits.append("off-current-path branch")
        summary = " — ".join(str(x) for x in bits) + f" — {node_id}"
        text = str(node.get("text") or "")
        body = self._rewrite_text(node_id, text).strip()
        att_lines = self._attachment_lines(node_id, for_visible=False)
        parts = []
        if body:
            if ct == "code":
                lang = ""
                content = node.get("content") or {}
                if isinstance(content, dict) and isinstance(content.get("language"), str):
                    lang = content["language"]
                parts.append(f"```{lang}\n{body}\n```")
            else:
                parts.append(body)
        elif not att_lines:
            content = node.get("content")
            if content:
                parts.append("```json\n" + json.dumps(content, ensure_ascii=False, indent=2) + "\n```")
            else:
                parts.append("_No textual content in this node._")
        if att_lines:
            parts.append("**Attachments / files:**\n" + "\n".join(att_lines))
        return f"<details>\n<summary>{html.escape(summary)}</summary>\n\n" + "\n\n".join(parts) + "\n\n</details>\n"

    def _web_media_md(self) -> str:
        web_assets = [a for a in self.assets if a.category == "web_media"]
        if not web_assets:
            return "_No web media candidates were discovered._\n"
        by_group: dict[str, list[Asset]] = {}
        for a in web_assets:
            key = a.parent_media_id or a.extra.get("logicalMediaId") or a.asset_id
            by_group.setdefault(key, []).append(a)
        lines: list[str] = []
        for gid, group in by_group.items():
            first = group[0]
            title = first.extra.get("title") or first.extra.get("label") or gid
            lines.append(f"### {title}")
            src_page = first.extra.get("sourcePageUrl")
            if src_page:
                lines.append(f"- Source page: <{src_page}>")
            for a in sorted(group, key=lambda x: (x.variant_role or "", x.asset_id)):
                label = a.original_name or a.asset_id
                if a.status == "verified" and a.storage_path and a.kind == "image":
                    lines.append(f"- {a.variant_role or 'image'}: ![{_md_escape_label(label)}]({_rel_url(a.storage_path)}) — verified, {fmt_bytes(a.size_actual)} — `{a.storage_path}`")
                elif a.status == "verified" and a.storage_path:
                    lines.append(f"- {a.variant_role or 'media'}: [{label}]({_rel_url(a.storage_path)}) — verified, {fmt_bytes(a.size_actual)}")
                else:
                    lines.append(f"- {a.variant_role or 'image'}: {a.status}{' (' + a.reason_code + ')' if a.reason_code else ''} — {a.source_url or a.asset_id}")
            lines.append("")
        return "\n".join(lines).rstrip() + "\n"

    def render_full_markdown(self, *, title: Optional[str] = None) -> str:
        src = self.normalized.get("source", {})
        conv = self.normalized.get("conversation", {})
        counts = conv.get("counts", {})
        lines: list[str] = [f"# {title or (src.get('title') or 'ChatGPT Share').strip()} — Full Export\n"]
        lines.append(
            f"- **Source:** {src.get('shareUrl')}\n"
            f"- **Conversation ID:** {src.get('conversationId')}\n"
            f"- **Model:** {src.get('model')}\n"
            f"- **Created:** {src.get('createTime')}\n"
            f"- **Updated:** {src.get('updateTime')}\n"
            f"- **Rendered:** {utc_now_iso()}\n"
            f"- **Nodes:** {conv.get('totalNodes')} total / {conv.get('currentPathLength')} on current path / {conv.get('offPathNodes')} off-path / {conv.get('branchCount')} branch(es)\n"
        )
        lines.append("> This file contains the visible conversation followed by all other accessible nodes (thinking/reasoning summaries, tool calls/outputs, hidden messages, code, branches, unknown content) in collapsible sections. Exact raw data lives in `raw/share-response.json` and normalized `conversation.json`; signed URLs are redacted.\n")
        note = self.view_note_markdown()
        if note:
            lines.append(note)
        lines.append("## Visible conversation\n")
        for nid in self._visible_nodes:
            node = self.nodes.get(nid, {})
            role = "User" if node.get("role") == "user" else "Assistant"
            body = self._message_markdown(nid)
            if not body.strip():
                continue
            lines.append(f"### {role}\n\n{body}\n")
            wm = self.web_media_by_node.get(nid, [])
            if wm:
                verified = sum(1 for a in wm if a.status == "verified")
                lines.append(f"_Archived web media at this message: {verified}/{len(wm)} variants verified (gallery below)._")
        lines.append("\n## Extended data — thinking, tools, hidden and off-path nodes\n")
        if conv.get("branchCount"):
            lines.append("### Branches\n")
            for b in conv.get("branches") or []:
                lines.append(f"- Branch root `{b.get('rootNodeId')}`: {b.get('size')} node(s), parent on path: {b.get('parentOnPath')}")
            lines.append("")
        for nid in self.node_order:
            if nid not in self.active_set or nid in self._visible_nodes:
                continue
            lines.append(self._extended_block_md(nid))
        lines.append("\n## Files and media inventory\n")
        lines.append(self._asset_table_md())
        lines.append("\n## Archived web media\n")
        lines.append(self._web_media_md())
        lines.append("\n## References and links (unique)\n")
        uniq = self.links_doc.get("uniqueLinks") or []
        if not uniq:
            lines.append("_No external links were discovered._")
        else:
            for item in uniq:
                kinds = ", ".join(item.get("kinds", []))
                lines.append(f"- <{item.get('url')}> — {kinds} ({item.get('count')} occurrence(s))")
        return "\n".join(lines).rstrip() + "\n"

    # ---------------- plain text ----------------
    def render_txt(self, *, title: Optional[str] = None) -> str:
        src = self.normalized.get("source", {})
        out: list[str] = []
        out.append((title or src.get("title") or "ChatGPT Share").strip())
        out.append("=" * max(20, min(80, len(out[0]))))
        out.append(f"Source: {src.get('shareUrl')}")
        out.append(f"Model: {src.get('model')}")
        out.append("")
        for nid in self._visible_nodes:
            node = self.nodes.get(nid, {})
            role = "User" if node.get("role") == "user" else "Assistant"
            text = str(node.get("text") or "").strip()
            out.append(f"[{role}]")
            if text:
                out.append(text)
            atts = self._attachment_lines(nid, for_visible=True)
            if atts:
                out.append("Attachments / files:")
                for line in atts:
                    out.append(re.sub(r"^-\s*", "", line).replace("**", ""))
            out.append("")
        out.append("Files inventory:")
        for a in self.assets:
            if a.category == "web_media":
                continue
            name = a.original_name or (a.names[0] if a.names else a.asset_id)
            out.append(f"- {name} | {a.category}/{a.kind} | {a.status} | {a.storage_path or a.reason_code or ''}")
        return "\n".join(out).rstrip() + "\n"

    # ---------------- HTML ----------------
    def _html_message(self, node_id: str) -> str:
        node = self.nodes.get(node_id, {})
        role = "User" if node.get("role") == "user" else "Assistant"
        body = render_markdown_to_html(self._rewrite_text(node_id, str(node.get("text") or "")))
        att_lines = self._attachment_lines(node_id, for_visible=True)
        att_html = ""
        if att_lines:
            att_html = "<div class='attachments'><strong>Attachments / files</strong><ul>" + "".join(f"<li>{render_markdown_to_html(x[2:] if x.startswith('- ') else x)}</li>" for x in att_lines) + "</ul></div>"
        return f"<article class='message role-{node.get('role')}'><h2>{role}</h2><div class='body'>{body}</div>{att_html}</article>"

    def _html_extended(self) -> str:
        chunks: list[str] = []
        for nid in self.node_order:
            if nid not in self.active_set or nid in self._visible_nodes:
                continue
            node = self.nodes.get(nid, {})
            title = f"{node.get('role') or 'unknown'} · {node.get('contentType') or 'unknown'} · node {nid}"
            flags = []
            if node.get("hidden"):
                flags.append("hidden")
            if node.get("isPreamble"):
                flags.append("preamble")
            if not node.get("onCurrentPath"):
                flags.append("off-current-path branch")
            if flags:
                title += " · " + ", ".join(flags)
            text = str(node.get("text") or "")
            if node.get("contentType") == "code" and text:
                lang = ""
                content = node.get("content") or {}
                if isinstance(content, dict) and isinstance(content.get("language"), str):
                    lang = content["language"]
                body_html = f"<pre><code class='language-{html.escape(lang)}'>{html.escape(text)}</code></pre>"
            elif text:
                body_html = render_markdown_to_html(self._rewrite_text(nid, text))
            else:
                content = node.get("content")
                body_html = f"<pre><code>{html.escape(json.dumps(content, ensure_ascii=False, indent=2))}</code></pre>" if content else "<p><em>No textual content.</em></p>"
            att_lines = self._attachment_lines(nid, for_visible=False)
            if att_lines:
                body_html += "<div class='attachments'><strong>Attachments / files</strong><ul>" + "".join(f"<li>{render_markdown_to_html(x[2:])}</li>" for x in att_lines) + "</ul></div>"
            chunks.append(f"<details><summary>{html.escape(title)}</summary><div class='extended-body'>{body_html}</div></details>")
        return "\n".join(chunks)

    def _html_gallery(self) -> str:
        web_assets = [a for a in self.assets if a.category == "web_media"]
        if not web_assets:
            return "<p><em>No web media candidates were discovered.</em></p>"
        by_group: dict[str, list[Asset]] = {}
        for a in web_assets:
            key = a.parent_media_id or a.extra.get("logicalMediaId") or a.asset_id
            by_group.setdefault(key, []).append(a)
        parts: list[str] = []
        for gid, group in by_group.items():
            first = group[0]
            title = first.extra.get("title") or first.extra.get("label") or gid
            src_page = first.extra.get("sourcePageUrl")
            link = f" <a class='external-link' href='{html.escape(src_page)}' target='_blank' rel='noopener noreferrer nofollow'>source</a>" if src_page else ""
            figs: list[str] = []
            for a in sorted(group, key=lambda x: (x.variant_role or "", x.asset_id)):
                if a.status == "verified" and a.storage_path and a.kind == "image":
                    figs.append(f"<figure><img src='{_rel_url(a.storage_path)}' alt='{html.escape(a.original_name or a.asset_id)}' loading='lazy'><figcaption>{html.escape(a.variant_role or 'image')} · verified · {fmt_bytes(a.size_actual)} · {html.escape(a.storage_path or '')}</figcaption></figure>")
                else:
                    figs.append(f"<figure class='missing'><div class='media-placeholder'>[media {a.status}{' — ' + html.escape(a.reason_code) if a.reason_code else ''}]</div><figcaption>{html.escape(a.variant_role or 'image')} · {html.escape(a.original_name or a.asset_id)}</figcaption></figure>")
            parts.append(f"<section class='media-group'><h3>{html.escape(title)}{link}</h3><div class='gallery'>{''.join(figs)}</div></section>")
        return "\n".join(parts)

    def render_html(self, *, title: Optional[str] = None) -> str:
        src = self.normalized.get("source", {})
        conv = self.normalized.get("conversation", {})
        counts = conv.get("counts", {})
        page_title = (title or src.get("title") or "ChatGPT Share").strip()
        # RTL detection from visible text
        all_text = "\n".join(str(self.nodes.get(n, {}).get("text") or "") for n in self._visible_nodes)
        rtl_chars = sum(1 for ch in all_text if "\u0600" <= ch <= "\u06ff" or "\u0750" <= ch <= "\u077f" or "\ufb50" <= ch <= "\ufdff")
        latin_chars = sum(1 for ch in all_text if ("a" <= ch.lower() <= "z"))
        is_rtl = rtl_chars > 50 and rtl_chars > latin_chars
        lang = "fa" if is_rtl and rtl_chars > latin_chars else "en"
        direction = "rtl" if is_rtl else "ltr"
        messages_html = "\n".join(self._html_message(n) for n in self._visible_nodes if str(self.nodes.get(n, {}).get("text") or "").strip() or self._attachment_lines(n))
        inventory_rows = "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(x))}</td>" for x in [
                a.asset_id, a.category, a.kind, a.variant_role or "", a.original_name or (a.names[0] if a.names else ""), a.status,
                fmt_bytes(a.size_actual if a.size_actual is not None else a.size_declared), a.storage_path or "", a.reason_code or "",
            ]) + "</tr>"
            for a in self.assets
        )
        refs_items = "".join(
            f"<li><a class='external-link' href='{html.escape(str(it.get('url')))}' target='_blank' rel='noopener noreferrer nofollow'>{html.escape(str(it.get('url')))}</a> <span class='muted'>— {html.escape(', '.join(it.get('kinds', [])))} ({it.get('count')})</span></li>"
            for it in (self.links_doc.get("uniqueLinks") or [])
        )
        css = """
:root { color-scheme: light dark; --bg:#f7f7f5; --fg:#1f2328; --card:#ffffff; --muted:#6b7280; --border:#d9dce1; --accent:#0b5fff; --code:#f2f4f7; --warn:#b45309; }
@media (prefers-color-scheme: dark) { :root { --bg:#111418; --fg:#e6e8eb; --card:#181c22; --muted:#9aa3af; --border:#2b313a; --accent:#6ea8ff; --code:#0d1117; --warn:#fbbf24; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--fg); font-family: "Segoe UI", Tahoma, "Vazirmatn", "Noto Sans Arabic", system-ui, -apple-system, sans-serif; line-height:1.7; }
main { max-width: 1000px; margin: 0 auto; padding: 24px 16px 64px; }
header.meta, article.message, details, section.block, section.media-group { background:var(--card); border:1px solid var(--border); border-radius:12px; padding:16px 18px; margin:14px 0; }
h1 { font-size: 1.6rem; margin:.2em 0 .5em; }
h2 { font-size: 1.1rem; margin:.1em 0 .6em; color:var(--muted); font-weight:600; }
h3 { font-size: 1.0rem; margin:1em 0 .5em; }
a { color: var(--accent); text-decoration: none; } a:hover { text-decoration: underline; }
code, pre { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; direction: ltr; unicode-bidi: embed; }
code { background: var(--code); padding:2px 5px; border-radius:5px; }
pre { background: var(--code); padding:12px; border-radius:8px; overflow-x:auto; white-space:pre-wrap; word-break:break-word; }
pre code { padding:0; background:transparent; }
blockquote { margin:.6em 0; padding:.2em 1em; border-inline-start:4px solid var(--border); color:var(--muted); }
.table-wrap { overflow-x:auto; }
table { border-collapse:collapse; width:100%; font-size:.9rem; }
th, td { border:1px solid var(--border); padding:6px 8px; text-align:start; vertical-align:top; }
img { max-width:100%; height:auto; border-radius:8px; }
.attachments { margin-top:10px; font-size:.92rem; }
.attachments ul { margin:.3em 0; padding-inline-start:1.2em; }
details > summary { cursor:pointer; font-weight:600; color:var(--muted); }
.extended-body { margin-top:10px; }
.gallery { display:grid; grid-template-columns:repeat(auto-fill,minmax(180px,1fr)); gap:10px; }
figure { margin:0; border:1px solid var(--border); border-radius:8px; padding:6px; }
figcaption { font-size:.75rem; color:var(--muted); margin-top:4px; word-break:break-word; }
.media-placeholder { font-size:.8rem; color:var(--warn); padding:10px 4px; text-align:center; }
.muted { color:var(--muted); font-size:.85rem; }
.view-note { border:1px solid var(--warn); border-radius:8px; padding:10px 12px; margin:10px 0; font-size:.9rem; }
.meta-list { margin:.2em 0; padding-inline-start:1.1em; }
nav.toc { font-size:.9rem; margin: 10px 0; }
@media (max-width:600px){ main{padding:12px 8px 48px;} article.message, details, section.block, section.media-group{padding:12px;} }
"""
        html_doc = f"""<!DOCTYPE html>
<html lang="{lang}" dir="{direction}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>{html.escape(page_title)} — Offline Export</title>
<style>{css}</style>
</head>
<body>
<main>
<header class="meta">
<h1>{html.escape(page_title)}</h1>
<ul class="meta-list">
<li><strong>Source:</strong> <a class="external-link" href="{html.escape(str(src.get('shareUrl')))}" target="_blank" rel="noopener noreferrer nofollow">{html.escape(str(src.get('shareUrl')))}</a></li>
<li><strong>Conversation ID:</strong> {html.escape(str(src.get('conversationId')))}</li>
<li><strong>Model:</strong> {html.escape(str(src.get('model')))}</li>
<li><strong>Nodes:</strong> {conv.get('totalNodes')} total / {conv.get('currentPathLength')} on current path / {conv.get('offPathNodes')} off-path / {conv.get('branchCount')} branch(es)</li>
<li><strong>Rendered:</strong> {html.escape(utc_now_iso())}</li>
</ul>
<p class="muted">Offline viewer. No scripts, iframes, trackers or remote auto-loaded media are used. External links open only when clicked. Local file links point into this archive; see <code>report.json</code> for coverage and limitations.</p>
{self.view_note_html()}
<nav class="toc"><a href="#conversation">Conversation</a> · <a href="#extended">Extended data</a> · <a href="#files">Files inventory</a> · <a href="#web-media">Archived web media</a> · <a href="#references">References</a></nav>
</header>
<section id="conversation" class="block">
<h2>Visible conversation</h2>
{messages_html}
</section>
<section id="extended" class="block">
<h2>Extended data — thinking, tools, hidden and off-path nodes</h2>
{self._html_extended() or '<p><em>No additional nodes.</em></p>'}
</section>
<section id="files" class="block">
<h2>Files and media inventory</h2>
<div class="table-wrap"><table><thead><tr><th>Asset ID</th><th>Category</th><th>Kind</th><th>Variant</th><th>Original name</th><th>Status</th><th>Size</th><th>Path</th><th>Reason</th></tr></thead><tbody>{inventory_rows}</tbody></table></div>
</section>
<section id="web-media" class="block">
<h2>Archived web media</h2>
{self._html_gallery()}
</section>
<section id="references" class="block">
<h2>References and links</h2>
<ul>{refs_items or '<li><em>No external links discovered.</em></li>'}</ul>
</section>
</main>
</body>
</html>
"""
        return html_doc


def render_all(normalized: dict[str, Any], assets: list[Asset], links_doc: dict[str, Any], export_dir: Path, formats: tuple[str, ...], title: Optional[str] = None, view: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """Write requested text/markdown/html views into export_dir; returns summary dict."""
    r = Renderer(normalized, assets, links_doc, view=view)
    result: dict[str, Any] = {"formatStatus": {}, "files": {}}
    export_dir = Path(export_dir)
    if "md" in formats:
        visible = r.render_visible_markdown(title=title)
        full = r.render_full_markdown(title=title)
        p1 = export_dir / "conversation.visible.md"
        p2 = export_dir / "conversation.md"
        p1.write_text(visible, encoding="utf-8", newline="\n")
        p2.write_text(full, encoding="utf-8", newline="\n")
        result["formatStatus"]["md"] = "ok"
        result["files"]["md"] = ["conversation.visible.md", "conversation.md"]
    if "txt" in formats:
        p = export_dir / "conversation.txt"
        p.write_text(r.render_txt(title=title), encoding="utf-8", newline="\n")
        result["formatStatus"]["txt"] = "ok"
        result["files"]["txt"] = ["conversation.txt"]
    if "html" in formats:
        p = export_dir / "conversation.html"
        p.write_text(r.render_html(title=title), encoding="utf-8", newline="\n")
        result["formatStatus"]["html"] = "ok"
        result["files"]["html"] = ["conversation.html"]
    return result
