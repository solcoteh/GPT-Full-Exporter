"""Tiny dependency-free i18n layer for CLI messages.

Code, module names, event types, error codes and tests stay English; important
CLI messages and archive READMEs are available in English and Persian.
"""
from __future__ import annotations

from typing import Any

DEFAULT_LOCALE = "en"
SUPPORTED_LOCALES = ("en", "fa")

_MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "app.tagline": "Local-first archival exporter for public ChatGPT Share conversations",
        "scan.started": "Scanning share: {url}",
        "scan.source_acquired": "Source acquired via {method} ({bytes} bytes, sha256 {sha})",
        "scan.assets_discovered": "Discovered {assets} asset(s) and {links} link reference(s)",
        "scan.done": "Scan complete: {nodes} nodes, {user} user messages, {assistant} assistant replies, {assets} assets",
        "export.started": "Starting export: {share_id}",
        "export.output_dir": "Output directory: {path}",
        "export.asset_verified": "Verified {asset_id}: {name} ({bytes} bytes)",
        "export.asset_unavailable": "{asset_id}: {name} unavailable ({reason})",
        "export.asset_failed": "{asset_id}: {name} failed ({reason})",
        "export.asset_excluded": "{asset_id}: {name} excluded by selection ({reason})",
        "export.completed": "Export {status}: {archive}",
        "export.status.complete_within_discovered_scope": "complete within discovered scope",
        "export.status.partial": "partial",
        "export.status.unavailable": "unavailable",
        "export.status.failed": "failed",
        "export.status.cancelled": "cancelled",
        "export.summary": "Verified {verified}/{selected} selected assets; unavailable {unavailable}; failed {failed}; excluded {excluded}",
        "export.zip_created": "ZIP created and verified: {path} ({bytes} bytes)",
        "verify.ok": "Verification passed: {target}",
        "verify.failed": "Verification failed: {target} ({errors} error(s))",
        "batch.started": "Batch started: {count} input line(s)",
        "batch.duplicate": "Duplicate link skipped: {url}",
        "batch.item_done": "Batch item {index}/{total}: {status}",
        "batch.done": "Batch complete: {complete} complete, {partial} partial/unavailable, {failed} failed, {invalid} invalid",
        "resume.started": "Resuming export from {state}",
        "interactive.header": "Discovered assets:",
        "interactive.prompt_types": "Include types (comma separated, blank = all): ",
        "interactive.prompt_exclude_types": "Exclude types (comma separated, blank = none): ",
        "interactive.prompt_exclude_ids": "Exclude asset ids/names (comma separated, blank = none): ",
        "interactive.prompt_formats": "Formats (comma separated, blank = default {defaults}): ",
        "interactive.prompt_name": "Archive name (blank = auto): ",
        "cancelled": "Operation cancelled. Partial state was preserved where possible.",
        "error.invalid_share_url": "Invalid ChatGPT Share URL: {value}",
        "error.unsupported_url": "Unsupported URL: {value}",
        "error.proxy_unavailable": "SOCKS proxy support is not installed. Install the 'socks' extra (PySocks).",
        "error.pdf_unavailable": "PDF generation is unavailable: {reason}",
        "warnings.count": "{count} warning(s); see report.json/logs",
    },
    "fa": {
        "app.tagline": "ابزار محلی آرشیو و استخراج کامل مکالمات Share عمومی ChatGPT",
        "scan.started": "در حال اسکن لینک Share: {url}",
        "scan.source_acquired": "منبع از روش {method} دریافت شد ({bytes} بایت، sha256 {sha})",
        "scan.assets_discovered": "{assets} دارایی و {links} ارجاع لینک کشف شد",
        "scan.done": "اسکن کامل شد: {nodes} گره، {user} پیام کاربر، {assistant} پاسخ دستیار، {assets} دارایی",
        "export.started": "شروع خروجی برای {share_id}",
        "export.output_dir": "پوشه خروجی: {path}",
        "export.asset_verified": "تأیید شد {asset_id}: {name} ({bytes} بایت)",
        "export.asset_unavailable": "{asset_id}: {name} در دسترس نیست ({reason})",
        "export.asset_failed": "{asset_id}: {name} ناموفق ({reason})",
        "export.asset_excluded": "{asset_id}: {name} طبق انتخاب حذف شد ({reason})",
        "export.completed": "خروجی {status}: {archive}",
        "export.status.complete_within_discovered_scope": "کامل در دامنه کشف‌شده",
        "export.status.partial": "ناقص/محدود",
        "export.status.unavailable": "در دسترس نیست",
        "export.status.failed": "ناموفق",
        "export.status.cancelled": "لغو شد",
        "export.summary": "تأییدشده {verified}/{selected} دارایی انتخاب‌شده؛ در دسترس نبودن {unavailable}؛ ناموفق {failed}؛ حذف‌شده {excluded}",
        "export.zip_created": "فایل ZIP ساخته و بررسی شد: {path} ({bytes} بایت)",
        "verify.ok": "بررسی سلامت موفق بود: {target}",
        "verify.failed": "بررسی سلامت ناموفق بود: {target} ({errors} خطا)",
        "batch.started": "اجرای دسته‌ای شروع شد: {count} خط ورودی",
        "batch.duplicate": "لینک تکراری نادیده گرفته شد: {url}",
        "batch.item_done": "آیتم {index}/{total} دسته: {status}",
        "batch.done": "دسته کامل شد: {complete} کامل، {partial} ناقص/در دسترس نبودن، {failed} ناموفق، {invalid} نامعتبر",
        "resume.started": "ادامه خروجی از {state}",
        "interactive.header": "دارایی‌های کشف‌شده:",
        "interactive.prompt_types": "انواع را وارد کن (با ویرگول، خالی = همه): ",
        "interactive.prompt_exclude_types": "انواع مستثنی (با ویرگول، خالی = هیچ): ",
        "interactive.prompt_exclude_ids": "شناسه/نام‌های مستثنی (با ویرگول، خالی = هیچ): ",
        "interactive.prompt_formats": "فرمت‌ها (با ویرگول، خالی = پیش‌فرض {defaults}): ",
        "interactive.prompt_name": "نام آرشیو (خالی = خودکار): ",
        "cancelled": "عملیات لغو شد. وضعیت ناقص تا حد امکان حفظ شد.",
        "error.invalid_share_url": "لینک Share نامعتبر است: {value}",
        "error.unsupported_url": "لینک پشتیبانی نمی‌شود: {value}",
        "error.proxy_unavailable": "پشتیبانی از پروکسی SOCKS نصب نیست. افزونه socks (PySocks) را نصب کن.",
        "error.pdf_unavailable": "ساخت PDF در دسترس نیست: {reason}",
        "warnings.count": "{count} هشدار؛ جزئیات در report.json و logs",
    },
}


def t(key: str, locale: str = DEFAULT_LOCALE, **kwargs: Any) -> str:
    loc = locale if locale in _MESSAGES else DEFAULT_LOCALE
    template = _MESSAGES.get(loc, {}).get(key)
    if template is None:
        template = _MESSAGES[DEFAULT_LOCALE].get(key, key)
    try:
        return template.format(**kwargs)
    except Exception:
        return template
