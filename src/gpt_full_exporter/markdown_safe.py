"""Safe, dependency-free Markdown-to-HTML conversion for offline viewing.

All raw HTML in message text is treated as untrusted text and escaped. Only a
small Markdown subset is converted. External images are never auto-loaded.
"""
from __future__ import annotations

import html
import re
from typing import Optional

_SAFE_REL_PREFIXES = ("files/", "assets/", "raw/", "extracted/", "branches/", "./", "../", "#")
_ESCAPED_CODE_RE = re.compile(r"`([^`\n]+)`")
_IMG_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+[\"'][^\"']*[\"'])?\)")
_BOLD_RE = re.compile(r"(\*\*|__)(.+?)\1")
_STRIKE_RE = re.compile(r"~~(.+?)~~")
_ITALIC_RE = re.compile(r"(?<![\w*])([*_])(?!\s)(.+?)(?<!\s)\1(?![\w*])")
_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")
_LIST_RE = re.compile(r"^\s*(?:([-*+])|(\d+)[.)])\s+(.*)$")
_HR_RE = re.compile(r"^\s*(?:-{3,}|\*{3,}|_{3,})\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(?:\|\s*:?-{2,}:?\s*)+\|?\s*$")


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


def _safe_href(url: str) -> Optional[str]:
    raw = html.unescape(url).strip()
    low = raw.lower()
    if not raw:
        return None
    if low.startswith(("javascript:", "data:", "vbscript:", "file:", "blob:")):
        return None
    if low.startswith(("http://", "https://", "mailto:")):
        return raw
    if low.startswith("//"):
        return None
    if raw.startswith("#") or raw.startswith(_SAFE_REL_PREFIXES):
        return raw
    # relative paths without a scheme are allowed only if they do not contain a colon scheme
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*:", raw):
        return None
    return raw


def _attr(value: str) -> str:
    return html.escape(value, quote=True)


def _inline(text: str) -> str:
    # Protect inline code spans first.
    code_bits: list[str] = []

    def _code_repl(m: re.Match[str]) -> str:
        code_bits.append(_esc(m.group(1)))
        return f"\x00CODE{len(code_bits) - 1}\x00"

    s = _ESCAPED_CODE_RE.sub(_code_repl, text)
    s = _esc(s)

    # Images: only local relative paths are embedded; remote images become placeholders.
    def _img_repl(m: re.Match[str]) -> str:
        alt = html.unescape(m.group(1))
        href = _safe_href(m.group(2))
        if href and href.startswith(("files/", "assets/", "raw/", "extracted/", "./")):
            return f'<img src="{_attr(href)}" alt="{_attr(alt)}" loading="lazy">'
        # Remote/data image: never auto-load in the offline viewer.
        alt_txt = alt or "image"
        if href and href.startswith(("http://", "https://")):
            return f'<span class="media-placeholder">[Image: {_esc(alt_txt)}]</span> <a class="external-link" href="{_attr(href)}" target="_blank" rel="noopener noreferrer nofollow">source</a>'
        return f'<span class="media-placeholder">[Image: {_esc(alt_txt)}]</span>'

    s = _IMG_RE.sub(_img_repl, s)

    # Links
    def _link_repl(m: re.Match[str]) -> str:
        label = m.group(1)
        href = _safe_href(m.group(2))
        if not href:
            return label
        if href.startswith(("http://", "https://")):
            return f'<a class="external-link" href="{_attr(href)}" target="_blank" rel="noopener noreferrer nofollow">{label}</a>'
        return f'<a href="{_attr(href)}">{label}</a>'

    # Work on escaped string. The label may contain **bold** etc; apply recursively lightly.
    s = _LINK_RE.sub(_link_repl, s)
    s = _BOLD_RE.sub(r"<strong>\2</strong>", s)
    s = _STRIKE_RE.sub(r"<del>\1</del>", s)
    s = _ITALIC_RE.sub(r"<em>\2</em>", s)
    # restore inline code
    for i, bit in enumerate(code_bits):
        s = s.replace(f"\x00CODE{i}\x00", f"<code>{bit}</code>")
    return s


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    # Split on unescaped pipes
    parts = re.split(r"(?<!\\)\|", s)
    return [p.strip().replace("\\|", "|") for p in parts]


def _is_table_start(lines: list[str], i: int) -> bool:
    if i + 1 >= len(lines):
        return False
    if "|" not in lines[i]:
        return False
    return bool(_TABLE_SEP_RE.match(lines[i + 1]))


def _render_blocks(text: str) -> list[str]:
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        # blank
        if not line.strip():
            i += 1
            continue
        # fenced code
        m = re.match(r"^\s*(```+|~~~+)\s*([A-Za-z0-9_+.-]*)\s*$", line)
        if m:
            fence = m.group(1)[0] * len(m.group(1))
            lang = m.group(2) or ""
            buf: list[str] = []
            i += 1
            while i < n:
                if lines[i].strip().startswith(fence[0] * len(fence)) and lines[i].strip().strip(fence[0]) == "":
                    i += 1
                    break
                buf.append(lines[i])
                i += 1
            cls = f' class="language-{_attr(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>{_esc(chr(10).join(buf))}</code></pre>")
            continue
        # heading
        m = _HEADING_RE.match(line)
        if m:
            level = min(6, len(m.group(1)))
            out.append(f"<h{level}>{_inline(m.group(2).strip())}</h{level}>")
            i += 1
            continue
        # hr
        if _HR_RE.match(line):
            out.append("<hr>")
            i += 1
            continue
        # table
        if _is_table_start(lines, i):
            header = _split_table_row(lines[i])
            i += 2
            rows: list[list[str]] = []
            while i < n and lines[i].strip() and "|" in lines[i]:
                rows.append(_split_table_row(lines[i]))
                i += 1
            th = "".join(f"<th>{_inline(c)}</th>" for c in header)
            body = ""
            for row in rows:
                cells = row + [""] * (len(header) - len(row))
                body += "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in cells[: len(header)]) + "</tr>"
            out.append(f'<div class="table-wrap"><table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>')
            continue
        # blockquote
        if re.match(r"^\s*>\s?", line):
            buf: list[str] = []
            while i < n and re.match(r"^\s*>\s?", lines[i]):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i], count=1))
                i += 1
            inner = "\n".join(buf)
            out.append("<blockquote>" + "".join(_render_blocks(inner)) + "</blockquote>")
            continue
        # list
        if _LIST_RE.match(line):
            ordered = bool(re.match(r"^\s*\d+[.)]\s+", line))
            items: list[str] = []
            while i < n and _LIST_RE.match(lines[i]):
                mm = _LIST_RE.match(lines[i])
                assert mm is not None
                txt = mm.group(3)
                i += 1
                # continuation lines indented (basic)
                cont: list[str] = []
                while i < n and lines[i].startswith(("  ", "\t")) and lines[i].strip() and not _LIST_RE.match(lines[i]):
                    cont.append(lines[i].strip())
                    i += 1
                if cont:
                    txt += " " + " ".join(cont)
                items.append(f"<li>{_inline(txt)}</li>")
            tag = "ol" if ordered else "ul"
            out.append(f"<{tag}>" + "".join(items) + f"</{tag}>")
            continue
        # paragraph: collect until blank or a block starter
        buf = [line]
        i += 1
        while i < n and lines[i].strip():
            nxt = lines[i]
            if _HEADING_RE.match(nxt) or _HR_RE.match(nxt) or re.match(r"^\s*(```+|~~~+)", nxt) or _is_table_start(lines, i) or _LIST_RE.match(nxt) or re.match(r"^\s*>\s?", nxt):
                break
            buf.append(nxt)
            i += 1
        out.append("<p>" + "<br>\n".join(_inline(x) for x in buf) + "</p>")
    return out


def render_markdown_to_html(text: str) -> str:
    """Return a safe HTML fragment. No scripts/iframes/event handlers are emitted."""
    if not text:
        return ""
    return "\n".join(_render_blocks(text))
