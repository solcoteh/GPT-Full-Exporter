"""Phase 2 desktop GUI (modern CustomTkinter dark dashboard) for GPT-Full-Exporter.

The GUI is a thin layer over the Phase 1 Core API: scan_share -> per-share
selection -> export_share with EventEmitter progress, cooperative pause/cancel,
resume_export and verify_archive. It never reimplements downloading or parsing.

CustomTkinter is an optional dependency (pip install -e ".[gui]"); core CLI and
tests do not require it.
"""
from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .config import ExportConfig, SUPPORTED_FORMATS
from .errors import ExporterError
from .events import EventEmitter
from .pipeline import export_share, resume_export, scan_share, scan_to_json
from .selection import SelectionSpec, ViewSpec
from .url_policy import parse_share_url
from .verification import verify_archive

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    _TK_IMPORT_ERROR: Optional[Exception] = None
except Exception as _exc:  # pragma: no cover - depends on Python build
    tk = None  # type: ignore[assignment]
    filedialog = messagebox = ttk = None  # type: ignore[assignment]
    _TK_IMPORT_ERROR = _exc

try:
    import customtkinter as ctk
    _CTK_IMPORT_ERROR: Optional[Exception] = None
except Exception as _exc:  # pragma: no cover - optional dependency
    ctk = None  # type: ignore[assignment]
    _CTK_IMPORT_ERROR = _exc

# Modern dark dashboard palette
C = {
    "bg": "#080d1a",
    "panel": "#101829",
    "card": "#0c1424",
    "card2": "#131e34",
    "input": "#0a1120",
    "border": "#22314f",
    "border_hi": "#334a75",
    "text": "#e9f0ff",
    "muted": "#93a4c7",
    "faint": "#5f7196",
    "accent": "#7c5cff",
    "accent_hover": "#9278ff",
    "cyan": "#22d3ee",
    "cyan_hover": "#3ee0f7",
    "green": "#22c55e",
    "amber": "#f59e0b",
    "amber_hover": "#fbb43a",
    "red": "#ef4444",
    "red_hover": "#f86b6b",
    "ghost_hover": "#1a2742",
}

GUI_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "title": "GPT-Full-Exporter — Archive Studio",
        "brand": "GPT Full Exporter",
        "tagline": "Local-first archival studio for public ChatGPT Share links",
        "pill_local": "● Local-first · No telemetry",
        "pill_proxy": "◆ SOCKS5 only",
        "pill_safe": "✓ Offline verification",
        "section_source": "1 · Source",
        "section_options": "2 · Options",
        "section_inventory": "3 · Inventory",
        "section_run": "4 · Run & verify",
        "links": "Share link(s) — one per line",
        "scan_hint": "Paste one public Share URL per line; comments (#) and blank lines are ignored.",
        "proxy": "SOCKS5 proxy (optional)",
        "proxy_host": "IP / host",
        "proxy_port": "Port",
        "proxy_hint": "Only SOCKS5 is supported. Leave blank for a direct connection.",
        "output": "Output folder",
        "browse": "Browse…",
        "archive_name": "Archive name (blank = auto)",
        "formats": "Formats",
        "options": "Local derived extraction",
        "extract": "Extract archives",
        "ocr": "OCR images",
        "transcribe": "Transcribe media",
        "whisper_model": "Whisper",
        "pdf_engine": "PDF engine",
        "view_filter": "Render-only message / branch filter",
        "include_nodes": "Include paths ending at",
        "exclude_nodes": "Exclude subtrees at",
        "scan": "Scan links",
        "export": "Export selected",
        "pause": "Pause",
        "resume_download": "Resume",
        "cancel": "Cancel",
        "resume_state": "Resume state…",
        "verify": "Verify…",
        "open_folder": "Open folder",
        "open_report": "Report",
        "open_zip": "ZIP",
        "select_all": "All",
        "select_none": "None",
        "search": "Search",
        "search_placeholder": "Filter by name, kind, status…",
        "filter": "Category",
        "all": "all",
        "share": "Share",
        "activity": "Activity log",
        "status_ready": "Ready. Add one or more public Share links and press Scan links.",
        "no_links": "Enter at least one Share link.",
        "invalid_links": "Some links are invalid: {detail}",
        "scanning": "Scanning {count} link(s)…",
        "scan_done": "Scan finished: {ok} ok, {bad} failed.",
        "exporting": "Exporting {current}/{total}: {url}",
        "paused": "Paused — downloads are held. Press Resume to continue.",
        "resumed": "Resumed.",
        "cancelling": "Cancelling — partial state will be preserved…",
        "no_selection": "No assets selected for {url}. Select at least one asset or Scan again.",
        "export_done": "Export finished: {status}; verified {verified}/{selected}; unavailable {unavailable}; failed {failed}.",
        "export_error": "Export error: {error}",
        "scan_error": "Scan error for {url}: {error}",
        "verify_result": "Verification {status} for {target} (errors={errors}).",
        "select": "Sel",
        "asset_id": "Asset ID",
        "category": "Category",
        "kind": "Kind",
        "variant": "Variant",
        "name": "Name",
        "asset_status": "Status",
        "size": "Size",
        "reason": "Reason",
        "node": "Node",
        "selected_summary": "{selected}/{total} assets selected on this Share · {shown} shown",
        "chip_assets": "{n} assets",
        "chip_selected": "{n} selected",
        "chip_visible": "{n} shown",
        "proxy_invalid": "SOCKS5 proxy needs both IP/host and a port 1–65535 (only SOCKS5 is supported).",
        "formats_invalid": "Choose at least one format.",
        "resume_pick": "Choose a state.json or an export folder to resume",
        "verify_pick": "Choose an export folder or ZIP to verify",
        "verify_pick_file": "ZIP files (*.zip);;All files (*.*)",
        "cancelled": "Cancelled. Partial state preserved where possible.",
        "gui_unavailable": "GUI unavailable: {reason}. Install with: python -m pip install -e \".[gui]\"",
    },
    "fa": {
        "title": "GPT-Full-Exporter — استودیوی آرشیو",
        "brand": "GPT Full Exporter",
        "tagline": "استودیوی آرشیو محلی برای لینک‌های Share عمومی ChatGPT",
        "pill_local": "● محلی · بدون تله‌متری",
        "pill_proxy": "◆ فقط SOCKS5",
        "pill_safe": "✓ بررسی آفلاین",
        "section_source": "۱ · منبع",
        "section_options": "۲ · گزینه‌ها",
        "section_inventory": "۳ · فهرست دارایی‌ها",
        "section_run": "۴ · اجرا و بررسی",
        "links": "لینک‌های Share — هر خط یک لینک",
        "scan_hint": "هر خط یک لینک Share عمومی؛ خط خالی و کامنت # نادیده گرفته می‌شود.",
        "proxy": "پروکسی SOCKS5 (اختیاری)",
        "proxy_host": "IP / میزبان",
        "proxy_port": "پورت",
        "proxy_hint": "فقط SOCKS5 پشتیبانی می‌شود. برای اتصال مستقیم خالی بگذارید.",
        "output": "پوشه خروجی",
        "browse": "انتخاب…",
        "archive_name": "نام آرشیو (خالی = خودکار)",
        "formats": "فرمت‌ها",
        "options": "استخراج مشتق محلی",
        "extract": "استخراج آرشیوها",
        "ocr": "OCR تصاویر",
        "transcribe": "متن‌سازی رسانه",
        "whisper_model": "Whisper",
        "pdf_engine": "موتور PDF",
        "view_filter": "فیلتر نمایش پیام / شاخه",
        "include_nodes": "شامل مسیرهای منتهی به",
        "exclude_nodes": "حذف زیرشاخه‌های",
        "scan": "اسکن لینک‌ها",
        "export": "خروجی انتخاب‌شده‌ها",
        "pause": "توقف موقت",
        "resume_download": "ادامه",
        "cancel": "لغو",
        "resume_state": "ادامه از state…",
        "verify": "بررسی…",
        "open_folder": "بازکردن پوشه",
        "open_report": "گزارش",
        "open_zip": "ZIP",
        "select_all": "همه",
        "select_none": "هیچ",
        "search": "جست‌وجو",
        "search_placeholder": "فیلتر بر اساس نام، نوع، وضعیت…",
        "filter": "دسته",
        "all": "همه",
        "share": "Share",
        "activity": "لاگ فعالیت",
        "status_ready": "آماده است. لینک Share را وارد کنید و اسکن را بزنید.",
        "no_links": "حداقل یک لینک Share وارد کنید.",
        "invalid_links": "برخی لینک‌ها نامعتبرند: {detail}",
        "scanning": "در حال اسکن {count} لینک…",
        "scan_done": "اسکن تمام شد: {ok} موفق، {bad} ناموفق.",
        "exporting": "خروجی {current}/{total}: {url}",
        "paused": "متوقف شد — دانلودها نگه داشته شدند. برای ادامه دکمه ادامه را بزنید.",
        "resumed": "ادامه یافت.",
        "cancelling": "در حال لغو — وضعیت برای ادامه حفظ می‌شود…",
        "no_selection": "هیچ دارایی‌ای برای {url} انتخاب نشده است.",
        "export_done": "خروجی تمام شد: {status}؛ تأییدشده {verified}/{selected}؛ در دسترس نبودن {unavailable}؛ ناموفق {failed}.",
        "export_error": "خطای خروجی: {error}",
        "scan_error": "خطای اسکن برای {url}: {error}",
        "verify_result": "نتیجه بررسی {status} برای {target} (خطاها={errors}).",
        "select": "انتخاب",
        "asset_id": "شناسه",
        "category": "دسته",
        "kind": "نوع",
        "variant": "نسخه",
        "name": "نام",
        "asset_status": "وضعیت",
        "size": "حجم",
        "reason": "دلیل",
        "node": "گره",
        "selected_summary": "{selected}/{total} دارایی انتخاب‌شده · {shown} نمایش",
        "chip_assets": "{n} دارایی",
        "chip_selected": "{n} انتخاب",
        "chip_visible": "{n} نمایش",
        "proxy_invalid": "پروکسی SOCKS5 به IP/میزبان و پورت ۱ تا ۶۵۵۳۵ نیاز دارد (فقط SOCKS5 پشتیبانی می‌شود).",
        "formats_invalid": "حداقل یک فرمت انتخاب کنید.",
        "resume_pick": "یک state.json یا پوشه خروجی برای ادامه انتخاب کنید",
        "verify_pick": "پوشه خروجی یا ZIP برای بررسی انتخاب کنید",
        "verify_pick_file": "فایل‌های ZIP (*.zip);;همه فایل‌ها (*.*)",
        "cancelled": "لغو شد. وضعیت ناقص تا حد امکان حفظ شد.",
        "gui_unavailable": "رابط گرافیکی در دسترس نیست: {reason}. نصب: python -m pip install -e \".[gui]\"",
    },
}


@dataclass
class ShareInventory:
    url: str
    inventory: Optional[dict[str, Any]] = None
    error: Optional[str] = None
    selected: set[str] = field(default_factory=set)


class GuiController:
    """Headless-testable state/logic of the GUI (no Tk dependency)."""

    def __init__(self, locale: str = "en") -> None:
        self.locale = locale if locale in GUI_TEXT else "en"
        self.shares: list[ShareInventory] = []
        self.active_index: int = 0
        self.cancel_event = threading.Event()
        self.pause_event = threading.Event()
        self.busy = False
        self.last_results: list[dict[str, Any]] = []
        self.last_export_dir: Optional[str] = None
        self.last_zip_path: Optional[str] = None
        self.last_report_path: Optional[str] = None
        self.last_state_path: Optional[str] = None

    def t(self, key: str, **kwargs: Any) -> str:
        table = GUI_TEXT.get(self.locale) or GUI_TEXT["en"]
        template = table.get(key) or GUI_TEXT["en"].get(key, key)
        try:
            return template.format(**kwargs)
        except Exception:
            return template

    def set_locale(self, locale: str) -> None:
        if locale in GUI_TEXT:
            self.locale = locale

    def add_scan(self, url: str, inventory: Optional[dict[str, Any]], error: Optional[str] = None) -> None:
        item = ShareInventory(url=url, inventory=inventory, error=error)
        if inventory:
            item.selected = {a.get("assetId") for a in (inventory.get("assets") or []) if a.get("assetId")}
        self.shares.append(item)
        if len(self.shares) == 1:
            self.active_index = 0

    def reset_scans(self) -> None:
        self.shares = []
        self.active_index = 0

    def active(self) -> Optional[ShareInventory]:
        if not self.shares:
            return None
        idx = max(0, min(self.active_index, len(self.shares) - 1))
        return self.shares[idx]

    def active_assets(self) -> list[dict[str, Any]]:
        sh = self.active()
        if not sh or not sh.inventory:
            return []
        return list(sh.inventory.get("assets") or [])

    def categories(self) -> list[str]:
        vals = {str(a.get("category") or "") for a in self.active_assets()}
        vals.update(str(a.get("kind") or "") for a in self.active_assets())
        return sorted(v for v in vals if v)

    def filtered_assets(self, search: str = "", category: str = "") -> list[dict[str, Any]]:
        q = (search or "").strip().lower()
        cat = (category or "").strip().lower()
        out: list[dict[str, Any]] = []
        for a in self.active_assets():
            if cat and cat != "all" and cat not in (str(a.get("category") or "").lower(), str(a.get("kind") or "").lower()):
                continue
            if q:
                hay = " ".join([
                    str(a.get("assetId") or ""), str(a.get("category") or ""), str(a.get("kind") or ""),
                    str(a.get("originalName") or ""), str(a.get("variantRole") or ""),
                    str(a.get("status") or ""), str(a.get("reasonCode") or ""), str(a.get("sourceId") or ""),
                    " ".join(str(x) for x in (a.get("references") or [])[:1]),
                ]).lower()
                if q not in hay:
                    continue
            out.append(a)
        return out

    def toggle(self, asset_id: str) -> None:
        sh = self.active()
        if not sh:
            return
        if asset_id in sh.selected:
            sh.selected.discard(asset_id)
        else:
            sh.selected.add(asset_id)

    def set_selected(self, asset_id: str, checked: bool) -> None:
        sh = self.active()
        if not sh:
            return
        if checked:
            sh.selected.add(asset_id)
        else:
            sh.selected.discard(asset_id)

    def select_all(self, asset_ids: Optional[list[str]] = None) -> None:
        sh = self.active()
        if not sh:
            return
        ids = asset_ids if asset_ids is not None else [a.get("assetId") for a in self.active_assets() if a.get("assetId")]
        sh.selected.update(ids)

    def clear_all(self) -> None:
        sh = self.active()
        if sh:
            sh.selected.clear()

    def selected_count(self) -> int:
        sh = self.active()
        return len(sh.selected) if sh else 0

    def selected_count_for(self, index: int) -> int:
        if 0 <= index < len(self.shares):
            return len(self.shares[index].selected)
        return 0

    def selection_spec(self, index: Optional[int] = None) -> SelectionSpec:
        if not self.shares:
            return SelectionSpec()
        idx = self.active_index if index is None else index
        sh = self.shares[max(0, min(idx, len(self.shares) - 1))]
        all_ids = sorted(str(a.get("assetId")) for a in ((sh.inventory or {}).get("assets") or []) if a.get("assetId"))
        selected = sorted(str(x) for x in sh.selected if x)
        if set(selected) == set(all_ids):
            return SelectionSpec()
        if not selected:
            return SelectionSpec(exclude_ids=tuple(all_ids))
        return SelectionSpec(include_ids=tuple(selected))

    @staticmethod
    def _split_tokens(text: str) -> tuple[str, ...]:
        out: list[str] = []
        for chunk in (text or "").replace("\n", ",").split(","):
            for tok in chunk.split():
                tok = tok.strip()
                if tok and tok not in out:
                    out.append(tok)
        return tuple(out)

    def view_spec(self, include_text: str = "", exclude_text: str = "") -> ViewSpec:
        return ViewSpec(include_nodes=self._split_tokens(include_text), exclude_nodes=self._split_tokens(exclude_text))

    def build_config(
        self,
        *,
        output_root: str,
        archive_name: str = "",
        formats: Optional[list[str]] = None,
        proxy_host: str = "",
        proxy_port: str = "",
        extract_contents: bool = False,
        ocr: bool = False,
        transcribe: bool = False,
        whisper_model: str = "small",
        pdf_engine: str = "",
        concurrency: int = 4,
        timeout: float = 60.0,
        retries: int = 3,
        locale: Optional[str] = None,
        api_base: str = "https://chatgpt.com",
        allow_private_network: bool = False,
        browser_fallback: bool = True,
    ) -> ExportConfig:
        fmt = [f for f in (formats if formats is not None else ["json", "md", "html", "txt", "zip"]) if f in SUPPORTED_FORMATS]
        if not fmt:
            raise ValueError(self.t("formats_invalid"))
        host = (proxy_host or "").strip()
        port = (proxy_port or "").strip()
        proxy: Optional[str] = None
        if host or port:
            if not host or not port or "://" in host or not port.isdigit() or not (1 <= int(port) <= 65535):
                raise ValueError(self.t("proxy_invalid"))
            # GUI uses SOCKS5 with remote DNS resolution (socks5h) to the user-supplied IP/port only.
            proxy = f"socks5h://{host}:{int(port)}"
        extract = bool(extract_contents or ocr or transcribe)
        return ExportConfig(
            output_root=Path(output_root),
            archive_name=(archive_name.strip() or None),
            formats=tuple(fmt),
            proxy=proxy,
            timeout=float(timeout),
            concurrency=int(concurrency),
            retries=int(retries),
            locale=(locale or self.locale),
            non_interactive=True,
            extract_contents=extract,
            ocr_enabled=bool(ocr),
            transcribe_media=bool(transcribe),
            whisper_model=(whisper_model.strip() or "small"),
            pdf_engine=(pdf_engine.strip() or None),
            browser_fallback=bool(browser_fallback),
            api_base=api_base,
            allow_private_network=bool(allow_private_network),
        ).validated()

    def record_result(self, res: dict[str, Any]) -> None:
        self.last_results.append(res)
        self.last_export_dir = res.get("exportDir") or self.last_export_dir
        self.last_zip_path = res.get("zipPath") or self.last_zip_path
        self.last_report_path = res.get("reportPath") or self.last_report_path
        self.last_state_path = res.get("statePath") or self.last_state_path


def _build_tree_style() -> None:
    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure(
        "Modern.Treeview",
        background=C["card"],
        fieldbackground=C["card"],
        foreground=C["text"],
        borderwidth=0,
        rowheight=36,
        font=("Segoe UI", 10),
    )
    style.configure(
        "Modern.Treeview.Heading",
        background=C["card2"],
        foreground=C["muted"],
        relief="flat",
        borderwidth=0,
        padding=(10, 9),
        font=("Segoe UI", 9, "bold"),
    )
    style.map("Modern.Treeview.Heading", background=[("active", "#1c2b48")], foreground=[("active", C["text"])])
    style.map(
        "Modern.Treeview",
        background=[("selected", "#2a3f6f")],
        foreground=[("selected", "#ffffff")],
    )
    style.configure("Modern.Vertical.TScrollbar", background="#24345a", troughcolor=C["card"], bordercolor=C["card"], arrowcolor=C["muted"], darkcolor="#24345a", lightcolor="#24345a")
    style.configure("Modern.Horizontal.TScrollbar", background="#24345a", troughcolor=C["card"], bordercolor=C["card"], arrowcolor=C["muted"], darkcolor="#24345a", lightcolor="#24345a")


class ExporterApp:
    """Modern CustomTkinter dashboard around GuiController + Core API."""

    def __init__(self, root: Any, controller: GuiController, initial_output: str = "exports") -> None:
        if ctk is None:
            raise RuntimeError(f"customtkinter is not installed: {_CTK_IMPORT_ERROR}")
        self.root = root
        self.c = controller
        self.q: "queue.Queue[tuple]" = queue.Queue()
        self.worker: Optional[threading.Thread] = None
        self._labels: list[tuple[Any, str]] = []
        self._buttons: list[tuple[Any, str]] = []
        self._checkbuttons: list[tuple[Any, str]] = []
        self._section_titles: list[tuple[Any, str]] = []
        self._hint_labels: list[tuple[Any, str]] = []
        self._tree_items: dict[str, str] = {}
        self._speed_sample: dict[str, tuple[float, int]] = {}
        self._share_values: list[str] = []
        self._category_values: list[str] = ["all"]
        self._export_total = 0
        self._export_current = 0
        self.output_var = tk.StringVar(value=initial_output)
        self.archive_var = tk.StringVar(value="")
        self.proxy_host_var = tk.StringVar(value="")
        self.proxy_port_var = tk.StringVar(value="")
        self.search_var = tk.StringVar(value="")
        self.category_var = tk.StringVar(value="all")
        self.share_var = tk.StringVar(value="")
        self.whisper_var = tk.StringVar(value="small")
        self.pdf_engine_var = tk.StringVar(value="")
        self.include_nodes_var = tk.StringVar(value="")
        self.exclude_nodes_var = tk.StringVar(value="")
        self.locale_var = tk.StringVar(value=self.c.locale)
        self.fmt_vars: dict[str, Any] = {f: tk.BooleanVar(value=f in ("json", "md", "html", "txt", "zip")) for f in SUPPORTED_FORMATS}
        self.extract_var = tk.BooleanVar(value=False)
        self.ocr_var = tk.BooleanVar(value=False)
        self.transcribe_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value=self.c.t("status_ready"))
        self.progress_var = tk.DoubleVar(value=0.0)
        self.font_title = ctk.CTkFont(family="Segoe UI", size=23, weight="bold")
        self.font_brand_mark = ctk.CTkFont(family="Segoe UI", size=22, weight="bold")
        self.font_section = ctk.CTkFont(family="Segoe UI", size=13, weight="bold")
        self.font_body = ctk.CTkFont(family="Segoe UI", size=12)
        self.font_small = ctk.CTkFont(family="Segoe UI", size=11)
        self.font_mono = ctk.CTkFont(family="Cascadia Mono", size=11)
        self.root.configure(fg_color=C["bg"])
        self.root.title(self.c.t("title"))
        self.root.geometry("1440x920")
        self.root.minsize(1180, 760)
        _build_tree_style()
        self._build_ui()
        self._apply_locale()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.after(100, self._poll)

    # ---------------- small helpers ----------------
    def _label(self, parent: Any, key: str, *, font: Any = None, color: Optional[str] = None, **kw: Any) -> Any:
        w = ctk.CTkLabel(parent, text=self.c.t(key), font=font or self.font_body, text_color=color or C["text"], anchor="w", **kw)
        self._labels.append((w, key))
        return w

    def _section(self, parent: Any, key: str) -> Any:
        w = ctk.CTkLabel(parent, text=self.c.t(key), font=self.font_section, text_color=C["cyan"], anchor="w")
        self._section_titles.append((w, key))
        return w

    def _button(self, parent: Any, key: str, command: Any, *, style: str = "ghost", **kw: Any) -> Any:
        palette = {
            "primary": (C["accent"], C["accent_hover"], "#ffffff"),
            "cyan": (C["cyan"], C["cyan_hover"], "#04131c"),
            "amber": (C["amber"], C["amber_hover"], "#1b1300"),
            "red": (C["red"], C["red_hover"], "#ffffff"),
            "ghost": (C["card2"], C["ghost_hover"], C["text"]),
            "outline": (C["panel"], C["ghost_hover"], C["text"]),
        }[style]
        opts: dict[str, Any] = dict(
            command=command, corner_radius=10, height=36,
            fg_color=palette[0], hover_color=palette[1], text_color=palette[2],
            border_width=1 if style in ("ghost", "outline") else 0, border_color=C["border"],
            font=self.font_body,
        )
        opts.update(kw)
        w = ctk.CTkButton(parent, text=self.c.t(key), **opts)
        self._buttons.append((w, key))
        return w

    def _check(self, parent: Any, key: str, var: Any) -> Any:
        w = ctk.CTkCheckBox(
            parent, text=self.c.t(key), variable=var, onvalue=True, offvalue=False,
            font=self.font_small, text_color=C["text"], fg_color=C["accent"], hover_color=C["accent_hover"],
            border_color=C["border_hi"], checkmark_color="#ffffff", checkbox_width=20, checkbox_height=20,
            corner_radius=6, border_width=2,
        )
        self._checkbuttons.append((w, key))
        return w

    def _divider(self, parent: Any) -> Any:
        f = ctk.CTkFrame(parent, height=1, fg_color=C["border"], corner_radius=0)
        return f

    def _chip(self, parent: Any, key: str, fg: str, text_color: str) -> Any:
        lbl = ctk.CTkLabel(
            parent, text="", font=self.font_small, text_color=text_color, fg_color=fg,
            corner_radius=12, padx=10, height=26,
        )
        self._chips[key] = lbl  # type: ignore[attr-defined]
        return lbl

    def _stat_chip(self, parent: Any, key: str) -> Any:
        lbl = ctk.CTkLabel(parent, text="", font=self.font_small, text_color=C["text"], fg_color=C["card2"], corner_radius=11, padx=10, height=26)
        self._stat_chips[key] = lbl  # type: ignore[attr-defined]
        return lbl

    # ---------------- UI construction ----------------
    def _build_ui(self) -> None:
        root = self.root
        # Header
        header = ctk.CTkFrame(root, fg_color="transparent", height=88)
        header.pack(fill="x", padx=20, pady=(14, 4))
        brand_row = ctk.CTkFrame(header, fg_color="transparent")
        brand_row.pack(side="left", fill="y")
        mark = ctk.CTkLabel(brand_row, text="G", width=50, height=50, corner_radius=16, fg_color=C["accent"], text_color="#ffffff", font=self.font_brand_mark)
        mark.pack(side="left", padx=(0, 12))
        title_col = ctk.CTkFrame(brand_row, fg_color="transparent")
        title_col.pack(side="left")
        self.brand_label = ctk.CTkLabel(title_col, text=self.c.t("brand"), font=self.font_title, text_color=C["text"], anchor="w")
        self.brand_label.pack(anchor="w")
        self.tagline_label = self._label(title_col, "tagline", font=self.font_small, color=C["muted"])
        self.tagline_label.pack(anchor="w")
        right = ctk.CTkFrame(header, fg_color="transparent")
        right.pack(side="right", fill="y")
        self._chips: dict[str, Any] = {}
        self._chip(right, "pill_local", "#102a2b", "#5eead4").pack(side="left", padx=4)
        self._chip(right, "pill_proxy", "#1b2348", "#a5b4fc").pack(side="left", padx=4)
        self._chip(right, "pill_safe", "#1a2b1f", "#86efac").pack(side="left", padx=4)
        self.locale_seg = ctk.CTkSegmentedButton(right, values=["English", "فارسی"], command=self._on_locale_segment, font=self.font_small, height=32, corner_radius=10, fg_color=C["card"], selected_color=C["accent"], selected_hover_color=C["accent_hover"], unselected_color=C["card2"], unselected_hover_color=C["ghost_hover"], text_color=C["text"])
        self.locale_seg.pack(side="left", padx=(14, 0))
        self.locale_seg.set("فارسی" if self.c.locale == "fa" else "English")

        # Body: left controls + right dashboard
        body = ctk.CTkFrame(root, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=20, pady=(4, 16))
        body.grid_columnconfigure(0, weight=0)
        body.grid_columnconfigure(1, weight=1)
        body.grid_rowconfigure(0, weight=1)

        left = ctk.CTkScrollableFrame(
            body, width=382, corner_radius=18, fg_color=C["panel"], border_width=1, border_color=C["border"],
            scrollbar_button_color=C["border_hi"], scrollbar_button_hover_color=C["accent"],
        )
        left.grid(row=0, column=0, sticky="nsw", padx=(0, 14))
        left.grid_columnconfigure(0, weight=1)

        # Source section
        self._section(left, "section_source").grid(row=0, column=0, sticky="w", padx=14, pady=(14, 4))
        self._label(left, "links", font=self.font_body).grid(row=1, column=0, sticky="w", padx=14, pady=(4, 2))
        self.links_text = ctk.CTkTextbox(left, height=96, corner_radius=12, fg_color=C["input"], border_width=1, border_color=C["border"], text_color=C["text"], font=self.font_body, wrap="none")
        self.links_text.grid(row=2, column=0, sticky="ew", padx=14)
        hint = self._label(left, "scan_hint", font=self.font_small, color=C["faint"], justify="left", wraplength=330)
        self._hint_labels.append((hint, "scan_hint"))
        hint.grid(row=3, column=0, sticky="w", padx=14, pady=(4, 6))
        self.scan_btn = self._button(left, "scan", self._start_scan, style="primary", height=40)
        self.scan_btn.grid(row=4, column=0, sticky="ew", padx=14, pady=(0, 8))
        self._divider(left).grid(row=5, column=0, sticky="ew", padx=14, pady=8)

        # Options section
        self._section(left, "section_options").grid(row=6, column=0, sticky="w", padx=14, pady=(2, 4))
        r = 7
        self._label(left, "output", font=self.font_small, color=C["muted"]).grid(row=r, column=0, sticky="w", padx=14)
        r += 1
        out_row = ctk.CTkFrame(left, fg_color="transparent")
        out_row.grid(row=r, column=0, sticky="ew", padx=14, pady=(2, 6))
        ctk.CTkEntry(out_row, textvariable=self.output_var, height=34, corner_radius=10, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).pack(side="left", fill="x", expand=True)
        self._button(out_row, "browse", self._browse_output, style="ghost", width=78, height=34).pack(side="left", padx=(8, 0))
        r += 1
        self._label(left, "archive_name", font=self.font_small, color=C["muted"]).grid(row=r, column=0, sticky="w", padx=14)
        r += 1
        ctk.CTkEntry(left, textvariable=self.archive_var, height=34, corner_radius=10, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).grid(row=r, column=0, sticky="ew", padx=14, pady=(2, 8))
        r += 1
        self._label(left, "formats", font=self.font_small, color=C["muted"]).grid(row=r, column=0, sticky="w", padx=14)
        r += 1
        fmt_frame = ctk.CTkFrame(left, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        fmt_frame.grid(row=r, column=0, sticky="ew", padx=14, pady=(2, 8))
        for i, f in enumerate(SUPPORTED_FORMATS):
            cb = ctk.CTkCheckBox(fmt_frame, text=f, variable=self.fmt_vars[f], onvalue=True, offvalue=False, font=self.font_small, text_color=C["text"], fg_color=C["cyan"], hover_color=C["cyan_hover"], border_color=C["border_hi"], checkmark_color="#04131c", checkbox_width=18, checkbox_height=18, corner_radius=5, width=70)
            cb.grid(row=i // 3, column=i % 3, sticky="w", padx=10, pady=6)
        r += 1
        proxy_frame = ctk.CTkFrame(left, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        proxy_frame.grid(row=r, column=0, sticky="ew", padx=14, pady=(0, 8))
        self._label(proxy_frame, "proxy", font=self.font_small, color=C["text"]).grid(row=0, column=0, columnspan=4, sticky="w", padx=10, pady=(8, 2))
        self._label(proxy_frame, "proxy_host", font=self.font_small, color=C["muted"]).grid(row=1, column=0, sticky="w", padx=(10, 4), pady=2)
        ctk.CTkEntry(proxy_frame, textvariable=self.proxy_host_var, width=150, height=32, placeholder_text="127.0.0.1", corner_radius=8, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).grid(row=1, column=1, sticky="w", pady=2)
        self._label(proxy_frame, "proxy_port", font=self.font_small, color=C["muted"]).grid(row=1, column=2, sticky="e", padx=(10, 4), pady=2)
        ctk.CTkEntry(proxy_frame, textvariable=self.proxy_port_var, width=72, height=32, placeholder_text="10808", corner_radius=8, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).grid(row=1, column=3, sticky="w", padx=(0, 10), pady=2)
        ph = self._label(proxy_frame, "proxy_hint", font=self.font_small, color=C["faint"], wraplength=330, justify="left")
        self._hint_labels.append((ph, "proxy_hint"))
        ph.grid(row=2, column=0, columnspan=4, sticky="w", padx=10, pady=(2, 8))
        proxy_frame.grid_columnconfigure(1, weight=1)
        r += 1
        ext_frame = ctk.CTkFrame(left, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        ext_frame.grid(row=r, column=0, sticky="ew", padx=14, pady=(2, 8))
        ext_frame.grid_columnconfigure(1, weight=1)
        self._label(ext_frame, "options", font=self.font_small, color=C["text"]).grid(row=0, column=0, columnspan=4, sticky="w", padx=10, pady=(8, 2))
        self._check(ext_frame, "extract", self.extract_var).grid(row=1, column=0, sticky="w", padx=10, pady=3)
        self._check(ext_frame, "ocr", self.ocr_var).grid(row=1, column=1, sticky="w", padx=6, pady=3)
        self._check(ext_frame, "transcribe", self.transcribe_var).grid(row=2, column=0, columnspan=2, sticky="w", padx=10, pady=3)
        small_row = ctk.CTkFrame(ext_frame, fg_color="transparent")
        small_row.grid(row=3, column=0, columnspan=4, sticky="ew", padx=10, pady=(2, 8))
        self._label(small_row, "whisper_model", font=self.font_small, color=C["muted"]).pack(side="left")
        ctk.CTkEntry(small_row, textvariable=self.whisper_var, width=78, height=30, corner_radius=8, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).pack(side="left", padx=(4, 10))
        self._label(small_row, "pdf_engine", font=self.font_small, color=C["muted"]).pack(side="left")
        ctk.CTkEntry(small_row, textvariable=self.pdf_engine_var, width=72, height=30, corner_radius=8, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).pack(side="left", padx=(4, 0))
        r += 1
        view_frame = ctk.CTkFrame(left, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        view_frame.grid(row=r, column=0, sticky="ew", padx=14, pady=(0, 14))
        self._label(view_frame, "view_filter", font=self.font_small, color=C["text"], wraplength=330, justify="left").pack(anchor="w", padx=10, pady=(8, 2))
        self._label(view_frame, "include_nodes", font=self.font_small, color=C["muted"]).pack(anchor="w", padx=10)
        ctk.CTkEntry(view_frame, textvariable=self.include_nodes_var, height=32, corner_radius=8, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).pack(fill="x", padx=10, pady=(2, 6))
        self._label(view_frame, "exclude_nodes", font=self.font_small, color=C["muted"]).pack(anchor="w", padx=10)
        ctk.CTkEntry(view_frame, textvariable=self.exclude_nodes_var, height=32, corner_radius=8, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small).pack(fill="x", padx=10, pady=(2, 10))

        # Right dashboard
        right = ctk.CTkFrame(body, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)

        inv = ctk.CTkFrame(right, fg_color=C["panel"], corner_radius=18, border_width=1, border_color=C["border"])
        inv.grid(row=0, column=0, sticky="nsew")
        inv.grid_columnconfigure(0, weight=1)
        inv.grid_rowconfigure(2, weight=1)
        inv_header = ctk.CTkFrame(inv, fg_color="transparent")
        inv_header.grid(row=0, column=0, sticky="ew", padx=16, pady=(14, 4))
        self._section(inv_header, "section_inventory").pack(side="left")
        self._stat_chips: dict[str, Any] = {}
        self._stat_chip(inv_header, "chip_assets").pack(side="right", padx=4)
        self._stat_chip(inv_header, "chip_selected").pack(side="right", padx=4)
        self._stat_chip(inv_header, "chip_visible").pack(side="right", padx=4)
        # Toolbar
        bar = ctk.CTkFrame(inv, fg_color="transparent")
        bar.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        self.share_combo = ctk.CTkComboBox(bar, variable=self.share_var, values=[""], command=lambda _v: self._change_share(), height=34, corner_radius=10, fg_color=C["card"], border_color=C["border"], button_color=C["accent"], button_hover_color=C["accent_hover"], text_color=C["text"], dropdown_fg_color=C["card2"], dropdown_hover_color=C["ghost_hover"], dropdown_text_color=C["text"], font=self.font_small, state="readonly", width=330)
        self.share_combo.pack(side="left", padx=(0, 8))
        self.search_entry = ctk.CTkEntry(bar, textvariable=self.search_var, placeholder_text=self.c.t("search_placeholder"), width=210, height=34, corner_radius=10, fg_color=C["input"], border_color=C["border"], text_color=C["text"], font=self.font_small)
        self.search_entry.pack(side="left", padx=(0, 8))
        self.search_var.trace_add("write", lambda *_a: self._refresh_tree())
        self.category_combo = ctk.CTkComboBox(bar, variable=self.category_var, values=["all"], command=lambda _v: self._refresh_tree(), width=120, height=34, corner_radius=10, fg_color=C["input"], border_color=C["border"], button_color=C["card2"], button_hover_color=C["ghost_hover"], text_color=C["text"], dropdown_fg_color=C["card2"], dropdown_hover_color=C["ghost_hover"], dropdown_text_color=C["text"], font=self.font_small, state="readonly")
        self.category_combo.pack(side="left", padx=(0, 8))
        self._button(bar, "select_all", lambda: self._select_visible(True), style="ghost", width=74, height=34).pack(side="left", padx=2)
        self._button(bar, "select_none", lambda: self._select_visible(False), style="ghost", width=74, height=34).pack(side="left", padx=2)
        # Table
        table_holder = ctk.CTkFrame(inv, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        table_holder.grid(row=2, column=0, sticky="nsew", padx=16, pady=(0, 6))
        table_holder.grid_rowconfigure(0, weight=1)
        table_holder.grid_columnconfigure(0, weight=1)
        table_inner = tk.Frame(table_holder, bg=C["card"], highlightthickness=0)
        table_inner.grid(row=0, column=0, sticky="nsew", padx=2, pady=2)
        table_inner.grid_rowconfigure(0, weight=1)
        table_inner.grid_columnconfigure(0, weight=1)
        cols = ("select", "assetId", "category", "kind", "variant", "name", "asset_status", "size", "reason", "node")
        self._cols = cols
        self.tree = ttk.Treeview(table_inner, columns=cols, show="headings", selectmode="browse", style="Modern.Treeview")
        widths = {"select": 40, "assetId": 82, "category": 82, "kind": 66, "variant": 72, "name": 220, "asset_status": 86, "size": 78, "reason": 110, "node": 110}
        for col in cols:
            self.tree.heading(col, text=col)
            self.tree.column(col, width=widths[col], minwidth=40, anchor="w", stretch=(col in ("name", "reason")))
        vsb = ttk.Scrollbar(table_inner, orient="vertical", command=self.tree.yview, style="Modern.Vertical.TScrollbar")
        hsb = ttk.Scrollbar(table_inner, orient="horizontal", command=self.tree.xview, style="Modern.Horizontal.TScrollbar")
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        self.tree.tag_configure("odd", background="#101a30")
        self.tree.tag_configure("even", background=C["card"])
        self.tree.tag_configure("ok", foreground="#86efac")
        self.tree.tag_configure("warn", foreground="#fbbf24")
        self.tree.tag_configure("bad", foreground="#fca5a5")
        self.tree.bind("<Button-1>", self._on_tree_click)
        self.tree.bind("<space>", self._on_tree_space)
        self.summary_label = ctk.CTkLabel(inv, text="", font=self.font_small, text_color=C["muted"], anchor="w")
        self.summary_label.grid(row=3, column=0, sticky="w", padx=18, pady=(0, 10))

        # Run & verify card
        run = ctk.CTkFrame(right, fg_color=C["panel"], corner_radius=18, border_width=1, border_color=C["border"])
        run.grid(row=1, column=0, sticky="ew", pady=(12, 0))
        run.grid_columnconfigure(0, weight=1)
        run_header = ctk.CTkFrame(run, fg_color="transparent")
        run_header.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 4))
        self._section(run_header, "section_run").pack(side="left")
        actions = ctk.CTkFrame(run, fg_color="transparent")
        actions.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 6))
        self.export_btn = self._button(actions, "export", self._start_export, style="primary", width=170, height=40)
        self.export_btn.pack(side="left")
        self.pause_btn = self._button(actions, "pause", self._toggle_pause, style="amber", width=92, height=40)
        self.pause_btn.pack(side="left", padx=(8, 0))
        self.cancel_btn = self._button(actions, "cancel", self._cancel, style="red", width=86, height=40)
        self.cancel_btn.pack(side="left", padx=(8, 0))
        self.resume_btn = self._button(actions, "resume_state", self._resume_from_state, style="ghost", width=126, height=40)
        self.resume_btn.pack(side="left", padx=(8, 0))
        self.verify_btn = self._button(actions, "verify", self._verify_any, style="ghost", width=100, height=40)
        self.verify_btn.pack(side="left", padx=(8, 0))
        self.open_zip_btn = self._button(actions, "open_zip", lambda: self._open_path(self.c.last_zip_path), style="outline", width=68, height=40)
        self.open_zip_btn.pack(side="right")
        self.open_report_btn = self._button(actions, "open_report", lambda: self._open_path(self.c.last_report_path), style="outline", width=82, height=40)
        self.open_report_btn.pack(side="right", padx=(0, 6))
        self.open_folder_btn = self._button(actions, "open_folder", lambda: self._open_path(self.c.last_export_dir), style="outline", width=110, height=40)
        self.open_folder_btn.pack(side="right", padx=(0, 6))
        self.progress = ctk.CTkProgressBar(run, variable=self.progress_var, height=10, corner_radius=6, fg_color=C["card"], progress_color=C["cyan"])
        self.progress.grid(row=2, column=0, sticky="ew", padx=16, pady=(2, 6))
        self.status_label = ctk.CTkLabel(run, textvariable=self.status_var, font=self.font_small, text_color=C["muted"], anchor="w", justify="left", wraplength=900)
        self.status_label.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 8))
        log_box = ctk.CTkFrame(run, fg_color=C["card"], corner_radius=12, border_width=1, border_color=C["border"])
        log_box.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 14))
        log_head = ctk.CTkLabel(log_box, text=self.c.t("activity"), font=self.font_small, text_color=C["faint"], anchor="w")
        log_head.pack(anchor="w", padx=10, pady=(6, 0))
        self._labels.append((log_head, "activity"))
        self.log_text = ctk.CTkTextbox(log_box, height=104, corner_radius=8, fg_color=C["input"], border_width=0, text_color="#b9c7e6", font=self.font_mono, wrap="word")
        self.log_text.pack(fill="x", padx=8, pady=(4, 8))
        self.log_text.configure(state="disabled")
        self._set_result_buttons(False)
        self._set_busy(False)

    # ---------------- localization / helpers ----------------
    def _on_locale_segment(self, value: str) -> None:
        self.locale_var.set("fa" if value == "فارسی" else "en")
        self._change_locale()

    def _apply_locale(self) -> None:
        if hasattr(self, "brand_label"):
            self.brand_label.configure(text=self.c.t("brand"))
        self.root.title(self.c.t("title"))
        for w, key in self._labels:
            try:
                w.configure(text=self.c.t(key))
            except Exception:
                pass
        for w, key in self._buttons:
            try:
                w.configure(text=self.c.t(key))
            except Exception:
                pass
        for w, key in self._checkbuttons:
            try:
                w.configure(text=self.c.t(key))
            except Exception:
                pass
        for w, key in self._section_titles:
            try:
                w.configure(text=self.c.t(key))
            except Exception:
                pass
        for key, w in getattr(self, "_chips", {}).items():
            try:
                w.configure(text=self.c.t(key))
            except Exception:
                pass
        col_keys = {"select": "select", "assetId": "asset_id", "category": "category", "kind": "kind", "variant": "variant", "name": "name", "asset_status": "asset_status", "size": "size", "reason": "reason", "node": "node"}
        for col in getattr(self, "_cols", ()):
            try:
                self.tree.heading(col, text=self.c.t(col_keys.get(col, col)))
            except Exception:
                pass
        try:
            self.search_entry.configure(placeholder_text=self.c.t("search_placeholder"))
        except Exception:
            pass
        try:
            self.locale_seg.set("فارسی" if self.locale_var.get() == "fa" else "English")
        except Exception:
            pass
        self._update_share_combo()
        self._refresh_tree()
        if not self.c.busy:
            self.status_var.set(self.c.t("status_ready"))

    def _change_locale(self) -> None:
        self.c.set_locale(self.locale_var.get())
        self._apply_locale()

    def _log(self, msg: str) -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", msg + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self.c.busy = busy
        state = "disabled" if busy else "normal"
        for b in (self.scan_btn, self.export_btn, self.resume_btn, self.verify_btn):
            try:
                b.configure(state=state)
            except Exception:
                pass
        try:
            self.pause_btn.configure(state="normal" if busy else "disabled")
            self.cancel_btn.configure(state="normal" if busy else "disabled")
        except Exception:
            pass

    def _set_result_buttons(self, enabled: bool) -> None:
        st = "normal" if enabled else "disabled"
        for b in (self.open_folder_btn, self.open_report_btn, self.open_zip_btn):
            try:
                b.configure(state=st)
            except Exception:
                pass

    def _update_share_combo(self) -> None:
        vals = []
        for sh in self.c.shares:
            if sh.error:
                vals.append(f"{sh.url} [error]")
            else:
                title = ((sh.inventory or {}).get("source") or {}).get("title") or ""
                vals.append(f"{sh.url} — {title[:44]}")
        self._share_values = vals or [""]
        self.share_combo.configure(values=self._share_values)
        if vals:
            idx = max(0, min(self.c.active_index, len(vals) - 1))
            self.share_var.set(vals[idx])
        else:
            self.share_var.set("")
        cats = ["all"] + self.c.categories()
        self._category_values = cats
        self.category_combo.configure(values=cats)
        if self.category_var.get() not in cats:
            self.category_var.set("all")

    def _change_share(self) -> None:
        val = self.share_var.get()
        if val in self._share_values:
            self.c.active_index = self._share_values.index(val)
            self._update_share_combo()

    def _refresh_tree(self) -> None:
        for iid in self.tree.get_children():
            self.tree.delete(iid)
        sh = self.c.active()
        rows = self.c.filtered_assets(self.search_var.get(), self.category_var.get())
        for i, a in enumerate(rows):
            aid = str(a.get("assetId") or "")
            refs = a.get("references") or []
            node = str(refs[0].get("nodeId") or "") if refs else ""
            checked = "☑" if (sh and aid in sh.selected) else "☐"
            size = a.get("sizeActual") if a.get("sizeActual") is not None else a.get("sizeDeclared")
            vals = (checked, aid, a.get("category") or "", a.get("kind") or "", a.get("variantRole") or "", a.get("originalName") or "", a.get("status") or "", "—" if size is None else size, a.get("reasonCode") or "", node)
            status = str(a.get("status") or "")
            tag = "odd" if i % 2 else "even"
            if status in ("unavailable", "reference_only", "partial"):
                st_tag = "warn"
            elif status == "failed":
                st_tag = "bad"
            elif status == "verified":
                st_tag = "ok"
            else:
                st_tag = ""
            self.tree.insert("", "end", iid=aid, values=vals, tags=(tag, st_tag) if st_tag else (tag,))
        total = len(sh.selected) if sh else 0
        alln = len(sh.inventory.get("assets") or []) if sh and sh.inventory else 0
        self.summary_label.configure(text=self.c.t("selected_summary", selected=total, total=alln, shown=len(rows)))
        try:
            self._stat_chips["chip_assets"].configure(text=self.c.t("chip_assets", n=alln))
            self._stat_chips["chip_selected"].configure(text=self.c.t("chip_selected", n=total))
            self._stat_chips["chip_visible"].configure(text=self.c.t("chip_visible", n=len(rows)))
        except Exception:
            pass

    def _on_tree_click(self, event: Any) -> Optional[str]:
        if self.tree.identify_region(event.x, event.y) != "cell":
            return None
        if self.tree.identify_column(event.x) == "#1":
            iid = self.tree.identify_row(event.y)
            if iid:
                self.c.toggle(iid)
                self._refresh_tree()
                return "break"
        return None

    def _on_tree_space(self, _event: Any) -> str:
        sel = self.tree.selection()
        if sel:
            self.c.toggle(sel[0])
            self._refresh_tree()
        return "break"

    def _select_visible(self, checked: bool) -> None:
        ids = [str(a.get("assetId")) for a in self.c.filtered_assets(self.search_var.get(), self.category_var.get()) if a.get("assetId")]
        if checked:
            self.c.select_all(ids)
        else:
            sh = self.c.active()
            if sh:
                for i in ids:
                    sh.selected.discard(i)
        self._refresh_tree()

    def _browse_output(self) -> None:
        d = filedialog.askdirectory(initialdir=self.output_var.get() or ".")
        if d:
            self.output_var.set(d)

    def _collect_config(self, *, archive_name: Optional[str] = None) -> ExportConfig:
        formats = [f for f, var in self.fmt_vars.items() if var.get()]
        return self.c.build_config(
            output_root=self.output_var.get().strip() or "exports",
            archive_name=self.archive_var.get().strip() if archive_name is None else archive_name,
            formats=formats,
            proxy_host=self.proxy_host_var.get(),
            proxy_port=self.proxy_port_var.get(),
            extract_contents=bool(self.extract_var.get()),
            ocr=bool(self.ocr_var.get()),
            transcribe=bool(self.transcribe_var.get()),
            whisper_model=self.whisper_var.get() or "small",
            pdf_engine=self.pdf_engine_var.get() or "",
            locale=self.locale_var.get() or self.c.locale,
        )

    # ---------------- worker actions (same logic as Phase 1 thin GUI) ----------------
    def _start_scan(self) -> None:
        if self.c.busy:
            return
        raw_lines = [ln.strip() for ln in self.links_text.get("1.0", "end").splitlines() if ln.strip() and not ln.strip().startswith("#")]
        if not raw_lines:
            messagebox.showwarning(self.c.t("title"), self.c.t("no_links"))
            return
        try:
            cfg = self._collect_config()
        except Exception as exc:
            messagebox.showerror(self.c.t("title"), str(exc))
            return
        self.c.reset_scans()
        self._update_share_combo()
        self._refresh_tree()
        self._set_busy(True)
        self.c.cancel_event.clear()
        self.c.pause_event.clear()
        self.status_var.set(self.c.t("scanning", count=len(raw_lines)))
        self._log(self.status_var.get())

        def worker() -> None:
            ok = bad = 0
            for line in raw_lines:
                try:
                    ref = parse_share_url(line)
                except ExporterError as exc:
                    bad += 1
                    self.q.put(("scan_item", line, None, f"{exc.code}: {exc.message}"))
                    continue
                outcome = None
                try:
                    outcome = scan_share(ref.canonical_url, cfg, cancel_event=self.c.cancel_event)
                    inventory = scan_to_json(outcome, locale=cfg.locale)
                    ok += 1
                    self.q.put(("scan_item", ref.canonical_url, inventory, None))
                except ExporterError as exc:
                    bad += 1
                    self.q.put(("scan_item", ref.canonical_url, None, f"{exc.code}: {exc.message}"))
                except Exception as exc:
                    bad += 1
                    self.q.put(("scan_item", line, None, f"{type(exc).__name__}: {exc}"))
                finally:
                    if outcome is not None:
                        try:
                            outcome.http.close()
                        except Exception:
                            pass
            self.q.put(("scan_done", ok, bad))

        self.worker = threading.Thread(target=worker, name="gfe-gui-scan", daemon=True)
        self.worker.start()

    def _start_export(self) -> None:
        if self.c.busy:
            return
        valid = [i for i, sh in enumerate(self.c.shares) if sh.inventory and not sh.error]
        if not valid:
            messagebox.showwarning(self.c.t("title"), self.c.t("no_links"))
            return
        try:
            base_cfg = self._collect_config()
        except Exception as exc:
            messagebox.showerror(self.c.t("title"), str(exc))
            return
        for i in valid:
            if self.c.selected_count_for(i) == 0:
                messagebox.showwarning(self.c.t("title"), self.c.t("no_selection", url=self.c.shares[i].url))
                return
        view = self.c.view_spec(self.include_nodes_var.get(), self.exclude_nodes_var.get())
        self.c.last_results = []
        self._set_result_buttons(False)
        self._set_busy(True)
        self.c.cancel_event.clear()
        self.c.pause_event.clear()
        self.pause_btn.configure(text=self.c.t("pause"))
        self._speed_sample.clear()
        self._export_total = len(valid)
        self._export_current = 0

        def worker() -> None:
            for counter, idx in enumerate(valid, 1):
                sh = self.c.shares[idx]
                self.q.put(("export_progress", counter, len(valid), sh.url, "start", 0.0))
                cfg = base_cfg
                if len(valid) > 1 and base_cfg.archive_name:
                    from dataclasses import replace
                    cfg = replace(base_cfg, archive_name=None)
                spec = self.c.selection_spec(idx)
                emitter = EventEmitter(f"gui-{uuid.uuid4().hex[:8]}", callback=lambda ev: self.q.put(("export_event", ev)))
                try:
                    res = export_share(sh.url, cfg, selection=spec, view=view, emitter=emitter, cancel_event=self.c.cancel_event, pause_event=self.c.pause_event, emit=True)
                    self.q.put(("export_item_done", res))
                except ExporterError as exc:
                    self.q.put(("export_item_error", sh.url, f"{exc.code}: {exc.message}", exc.to_dict()))
                except Exception as exc:
                    self.q.put(("export_item_error", sh.url, f"{type(exc).__name__}: {exc}", None))
                if self.c.cancel_event.is_set():
                    break
            self.q.put(("export_done",))

        self.worker = threading.Thread(target=worker, name="gfe-gui-export", daemon=True)
        self.worker.start()

    def _toggle_pause(self) -> None:
        if not self.c.busy:
            return
        if self.c.pause_event.is_set():
            self.c.pause_event.clear()
            self.pause_btn.configure(text=self.c.t("pause"))
            self.status_var.set(self.c.t("resumed"))
            self._log(self.c.t("resumed"))
        else:
            self.c.pause_event.set()
            self.pause_btn.configure(text=self.c.t("resume_download"))
            self.status_var.set(self.c.t("paused"))
            self._log(self.c.t("paused"))

    def _cancel(self) -> None:
        if not self.c.busy:
            return
        self.c.pause_event.clear()
        self.c.cancel_event.set()
        self.status_var.set(self.c.t("cancelling"))
        self._log(self.c.t("cancelling"))

    def _resume_from_state(self) -> None:
        if self.c.busy:
            return
        path = filedialog.askopenfilename(title=self.c.t("resume_pick"), filetypes=[("state.json", "state.json"), ("All files", "*.*")])
        if not path:
            folder = filedialog.askdirectory(title=self.c.t("resume_pick"))
            if not folder:
                return
            path = folder
        try:
            overrides = self._collect_config()
        except Exception as exc:
            messagebox.showerror(self.c.t("title"), str(exc))
            return
        self.c.last_results = []
        self._set_busy(True)
        self.c.cancel_event.clear()
        self.c.pause_event.clear()
        self.pause_btn.configure(text=self.c.t("pause"))
        self._log(self.c.t("resume_state") + f" {path}")

        def worker() -> None:
            emitter = EventEmitter(f"gui-resume-{uuid.uuid4().hex[:8]}", callback=lambda ev: self.q.put(("export_event", ev)))
            try:
                res = resume_export(path, config_overrides=overrides, emitter=emitter, pause_event=self.c.pause_event)
                self.q.put(("export_item_done", res))
            except ExporterError as exc:
                self.q.put(("export_item_error", path, f"{exc.code}: {exc.message}", exc.to_dict()))
            except Exception as exc:
                self.q.put(("export_item_error", path, f"{type(exc).__name__}: {exc}", None))
            finally:
                self.q.put(("export_done",))

        self.worker = threading.Thread(target=worker, name="gfe-gui-resume", daemon=True)
        self.worker.start()

    def _verify_any(self) -> None:
        if self.c.busy:
            return
        path = filedialog.askopenfilename(title=self.c.t("verify_pick"), filetypes=[("ZIP", "*.zip"), ("All files", "*.*")])
        if not path:
            path = filedialog.askdirectory(title=self.c.t("verify_pick"))
        if not path:
            return
        self._set_busy(True)

        def worker() -> None:
            try:
                res = verify_archive(path)
                self.q.put(("verify_done", path, res))
            except Exception as exc:
                self.q.put(("verify_done", path, {"ok": False, "errors": [{"code": "internal_error", "message": str(exc)}]}))

        self.worker = threading.Thread(target=worker, name="gfe-gui-verify", daemon=True)
        self.worker.start()

    # ---------------- queue pump ----------------
    def _poll(self) -> None:
        try:
            while True:
                msg = self.q.get_nowait()
                kind = msg[0]
                if kind == "scan_item":
                    _, url, inv, err = msg
                    self.c.add_scan(url, inv, err)
                    if err:
                        self._log(self.c.t("scan_error", url=url, error=err))
                    else:
                        self._log(f"scan ok: {url} ({inv.get('discovery', {}).get('assets')} assets)")
                    self._update_share_combo()
                    self._refresh_tree()
                elif kind == "scan_done":
                    _, ok, bad = msg
                    self._set_busy(False)
                    self.status_var.set(self.c.t("scan_done", ok=ok, bad=bad))
                    self._log(self.status_var.get())
                    self._refresh_tree()
                elif kind == "export_progress":
                    _, cur, total, url, phase, pct = msg
                    self._export_current = cur
                    self._export_total = total
                    self.status_var.set(self.c.t("exporting", current=cur, total=total, url=url))
                    self._log(self.status_var.get())
                    self.progress_var.set(0.0)
                elif kind == "export_event":
                    self._handle_export_event(msg[1])
                elif kind == "export_item_done":
                    res = msg[1]
                    self.c.record_result(res)
                    c = res.get("counts") or {}
                    line = self.c.t("export_done", status=res.get("status"), verified=c.get("assetsVerified", 0), selected=c.get("assetsSelected", 0), unavailable=c.get("assetsUnavailable", 0), failed=c.get("assetsFailed", 0))
                    self._log(line)
                    if res.get("exportDir"):
                        self._log(f"  folder: {res.get('exportDir')}")
                    if res.get("zipPath"):
                        self._log(f"  zip: {res.get('zipPath')}")
                    self._log(f"  verification: {(res.get('verification') or {}).get('ok')}")
                elif kind == "export_item_error":
                    _, url, err, _ = msg
                    self._log(self.c.t("export_error", error=f"{url}: {err}"))
                elif kind == "export_done":
                    self._set_busy(False)
                    self.c.pause_event.clear()
                    self.pause_btn.configure(text=self.c.t("pause"))
                    self._set_result_buttons(bool(self.c.last_export_dir))
                    self.progress_var.set(1.0 if self.c.last_export_dir else 0.0)
                    if self.c.last_results:
                        last = self.c.last_results[-1]
                        cc = last.get("counts") or {}
                        self.status_var.set(self.c.t(
                            "export_done", status=last.get("status") or "unknown",
                            verified=cc.get("assetsVerified", 0), selected=cc.get("assetsSelected", 0),
                            unavailable=cc.get("assetsUnavailable", 0), failed=cc.get("assetsFailed", 0),
                        ))
                    elif self.c.cancel_event.is_set():
                        self.status_var.set(self.c.t("cancelled"))
                elif kind == "verify_done":
                    _, path, res = msg
                    self._set_busy(False)
                    ok = bool(res.get("ok"))
                    nerr = len(res.get("errors") or [])
                    line = self.c.t("verify_result", status="OK" if ok else "FAILED", target=path, errors=nerr)
                    self._log(line)
                    self.status_var.set(line)
                    if ok:
                        messagebox.showinfo(self.c.t("title"), line)
                    else:
                        messagebox.showerror(self.c.t("title"), line + "\n" + "\n".join(f"- {e.get('code')}: {e.get('message')}" for e in (res.get("errors") or [])[:8]))
        except queue.Empty:
            pass
        except Exception as exc:
            self._log(f"GUI internal error: {type(exc).__name__}: {exc}")
        try:
            self.root.after(100, self._poll)
        except Exception:
            pass

    def _handle_export_event(self, ev: dict[str, Any]) -> None:
        typ = ev.get("type")
        p = ev.get("payload") or {}
        if typ == "download_progress":
            bid = str(p.get("assetId") or "?")
            now = time.monotonic()
            b = int(p.get("bytesDownloaded") or 0)
            total = p.get("totalBytes")
            prev = self._speed_sample.get(bid)
            speed = 0.0
            if prev and now > prev[0]:
                speed = max(0.0, (b - prev[1]) / (now - prev[0]))
            self._speed_sample[bid] = (now, b)
            pct = p.get("percent")
            if pct is None and total:
                pct = (b * 100.0 / total) if total else None
            if pct is not None:
                self.progress_var.set(max(0.0, min(1.0, float(pct) / 100.0)))
            status = f"{p.get('name') or bid}: {b} bytes"
            if total:
                status += f" / {total} ({float(pct or 0):.1f}%)"
            if speed > 0:
                status += f" · {speed/1024:.0f} KiB/s"
            self.status_var.set(status)
        elif typ == "asset_verified":
            self._log(f"verified {p.get('assetId')}: {p.get('name') or ''} ({p.get('bytes')} bytes)")
        elif typ == "asset_unavailable":
            self._log(f"unavailable {p.get('assetId')}: {p.get('name') or ''} ({p.get('reasonCode')})")
        elif typ == "asset_failed":
            self._log(f"failed {p.get('assetId')}: {p.get('name') or ''} ({p.get('reasonCode')})")
        elif typ == "warning":
            self._log(f"warning: {p.get('code')}: {p.get('message')}")
        elif typ == "error":
            self._log(f"error: {p.get('code')}: {p.get('message')}")

    # ---------------- misc ----------------
    def _open_path(self, path: Optional[str]) -> None:
        if not path:
            return
        p = Path(path)
        if not p.exists():
            messagebox.showwarning(self.c.t("title"), f"Not found: {path}")
            return
        try:
            if os.name == "nt":
                os.startfile(str(p))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(p)])
            else:
                subprocess.Popen(["xdg-open", str(p)])
        except Exception as exc:
            messagebox.showerror(self.c.t("title"), str(exc))

    def _on_close(self) -> None:
        if self.c.busy:
            if not messagebox.askyesno(self.c.t("title"), "A task is running. Cancel and close?"):
                return
            self.c.cancel_event.set()
            self.c.pause_event.clear()
        try:
            self.root.destroy()
        except Exception:
            pass


def main(argv: Optional[list[str]] = None, *, initial_output: Optional[str] = None, locale: str = "en") -> int:
    """Launch the modern CustomTkinter GUI. Returns process exit code."""
    if ctk is None:
        print(f"GUI unavailable: customtkinter is not installed ({_CTK_IMPORT_ERROR}). Install with: python -m pip install -e \".[gui]\"", file=sys.stderr)
        return 1
    ctk.set_appearance_mode("dark")
    try:
        root = ctk.CTk()
    except Exception as exc:
        print(f"GUI unavailable: could not open a display ({type(exc).__name__}: {exc}).", file=sys.stderr)
        return 1
    controller = GuiController(locale=locale)
    app = ExporterApp(root, controller, initial_output=initial_output or "exports")
    if argv:
        links = [a for a in argv if not a.startswith("-")]
        if links:
            app.links_text.insert("1.0", "\n".join(links))
    root.mainloop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv[1:]))
