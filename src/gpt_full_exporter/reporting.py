"""Coverage math, machine-readable report and human-readable reports/READMEs."""
from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Iterable, Optional

from .i18n import t
from .models import Asset, STATUS_EXCLUDED, STATUS_FAILED, STATUS_PARTIAL, STATUS_REFERENCE_ONLY, STATUS_UNAVAILABLE, STATUS_VERIFIED, STATUS_DOWNLOADED, utc_now_iso
from .version import EXPORT_VERSION, REPORT_SCHEMA, SCHEMA_VERSION

VERIFIED_STATUSES = {STATUS_VERIFIED, STATUS_DOWNLOADED}


def _asset_status_counts(assets: Iterable[Asset]) -> dict[str, int]:
    c = Counter(a.status for a in assets)
    return dict(sorted(c.items()))


def _asset_category_counts(assets: Iterable[Asset]) -> dict[str, int]:
    c = Counter(a.category for a in assets)
    return dict(sorted(c.items()))


def _asset_kind_counts(assets: Iterable[Asset]) -> dict[str, int]:
    c = Counter(a.kind for a in assets)
    return dict(sorted(c.items()))


def determine_result_status(assets: list[Asset], selected_ids: set[str], excluded_ids: set[str], *, cancelled: bool = False, acquisition_warnings: Optional[list[dict[str, Any]]] = None) -> tuple[str, list[str]]:
    """Return (resultStatus, reasons).

    complete_within_discovered_scope only when every selected asset is verified
    (or there are no discovered assets at all). Excluded assets are recorded but
    they limit scope; their presence alone does not turn an otherwise complete
    selected scope into partial, but it is listed as a limitation reason.
    """
    reasons: list[str] = []
    selected_assets = [a for a in assets if a.asset_id in selected_ids]
    if cancelled:
        return "partial", ["cancelled"]
    if not assets:
        return "complete_within_discovered_scope", []
    if not selected_assets and excluded_ids:
        return "partial", ["all_assets_excluded_by_user"]
    bad = [a for a in selected_assets if a.status not in VERIFIED_STATUSES]
    if bad:
        statuses = Counter(a.status for a in bad)
        reason_codes = Counter(a.reason_code or a.status for a in bad)
        if statuses.get(STATUS_UNAVAILABLE):
            reasons.append("selected_assets_unavailable_at_source")
        if statuses.get(STATUS_FAILED):
            reasons.append("selected_assets_failed")
        if statuses.get(STATUS_PARTIAL):
            reasons.append("selected_assets_partial")
        if statuses.get(STATUS_REFERENCE_ONLY):
            reasons.append("selected_assets_reference_only")
        for code, _ in reason_codes.most_common(8):
            if code and code not in reasons:
                reasons.append(f"reason:{code}")
        return "partial", reasons
    # all selected verified
    if excluded_ids:
        reasons.append("excluded_by_user_scope")
    return "complete_within_discovered_scope", reasons


def build_report(
    *,
    run_id: str,
    started_at: str,
    completed_at: Optional[str],
    config_public: dict[str, Any],
    acq_public: dict[str, Any],
    normalized: dict[str, Any],
    assets: list[Asset],
    selected_ids: set[str],
    excluded_ids: set[str],
    selection_reasons: dict[str, str],
    selection_warnings: list[dict[str, Any]],
    discovery_stats: dict[str, Any],
    links_count: int,
    unique_links_count: int,
    formats: tuple[str, ...],
    format_status: dict[str, Any],
    pdf_info: Optional[dict[str, Any]],
    zip_info: Optional[dict[str, Any]],
    extraction_info: Optional[dict[str, Any]],
    warnings: list[dict[str, Any]],
    cancelled: bool = False,
    archive_name: str = "",
    export_dir: str = "",
    view_resolved: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    selected_assets = [a for a in assets if a.asset_id in selected_ids]
    excluded_assets = [a for a in assets if a.asset_id in excluded_ids]
    status_counts = _asset_status_counts(assets)
    selected_status_counts = _asset_status_counts(selected_assets)
    verified_selected = [a for a in selected_assets if a.status in VERIFIED_STATUSES]
    failing_selected = [a for a in selected_assets if a.status not in VERIFIED_STATUSES]
    category_counts = _asset_category_counts(assets)
    kind_counts = _asset_kind_counts(assets)

    known_size_selected = sum(int(a.size_declared) for a in selected_assets if a.size_declared is not None)
    unknown_size_selected = sum(1 for a in selected_assets if a.size_declared is None and a.status != STATUS_REFERENCE_ONLY)
    downloaded_bytes = sum(int(a.size_actual or 0) for a in verified_selected)
    bytes_by_status: dict[str, int] = defaultdict(int)
    for a in assets:
        if a.size_actual is not None:
            bytes_by_status[a.status] += int(a.size_actual)

    result_status, result_reasons = determine_result_status(assets, selected_ids, excluded_ids, cancelled=cancelled)

    # Limitations derived from actual facts.
    limitations: list[dict[str, Any]] = []
    by_reason: dict[str, list[str]] = defaultdict(list)
    for a in failing_selected:
        by_reason[a.reason_code or a.status].append(a.asset_id)
    for code, ids in sorted(by_reason.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        if code in ("reference_only",):
            continue
        limitations.append({"code": code, "count": len(ids), "assetIds": ids})
    if any(a.status == STATUS_REFERENCE_ONLY for a in selected_assets):
        ids = [a.asset_id for a in selected_assets if a.status == STATUS_REFERENCE_ONLY]
        limitations.append({"code": STATUS_REFERENCE_ONLY, "count": len(ids), "assetIds": ids, "note": "Reference preserved; no downloadable identity exposed by the share snapshot."})
    if excluded_assets:
        limitations.append({"code": "excluded_by_user", "count": len(excluded_assets), "assetIds": [a.asset_id for a in excluded_assets], "note": "Excluded by selection; result completeness applies only to the selected scope."})
    if acq_public.get("method") in ("dom_fallback", "browser_fallback"):
        limitations.append({"code": "dom_fallback_used", "count": 1, "note": "Structured share data was unavailable; only visible DOM text was captured."})
    for w in warnings or []:
        if isinstance(w, dict) and w.get("code") in ("dom_fallback_used",):
            limitations.append({"code": w.get("code"), "count": 1, "note": w.get("message")})

    # Coverage formulas (documented in report + docs).
    total_assets = len(assets)
    selected_count = len(selected_assets)
    verified_count = len(verified_selected)
    asset_coverage = (verified_count / selected_count) if selected_count else (1.0 if total_assets == 0 else 0.0)
    downloadable_selected = [a for a in selected_assets if a.status != STATUS_REFERENCE_ONLY]
    dl_total = len(downloadable_selected)
    dl_verified = sum(1 for a in downloadable_selected if a.status in VERIFIED_STATUSES)
    downloadable_coverage = (dl_verified / dl_total) if dl_total else (1.0 if selected_count == 0 else 0.0)
    known_byte_coverage = (
        sum(int(a.size_actual or 0) for a in verified_selected if a.size_declared is not None and a.size_actual is not None)
        / known_size_selected
    ) if known_size_selected else None

    counts = {
        "assetsTotal": total_assets,
        "assetsSelected": selected_count,
        "assetsExcludedByUser": len(excluded_assets),
        "assetsVerified": verified_count,
        "assetsUnavailable": sum(1 for a in selected_assets if a.status == STATUS_UNAVAILABLE),
        "assetsFailed": sum(1 for a in selected_assets if a.status == STATUS_FAILED),
        "assetsPartial": sum(1 for a in selected_assets if a.status == STATUS_PARTIAL),
        "assetsReferenceOnly": sum(1 for a in selected_assets if a.status == STATUS_REFERENCE_ONLY),
        "assetsDiscoveredNotProcessed": sum(1 for a in selected_assets if a.status in ("discovered", "selected", "resolving", "downloading")),
        "statusCountsAll": status_counts,
        "statusCountsSelected": selected_status_counts,
        "categoryCounts": category_counts,
        "kindCounts": kind_counts,
        "distinctContentHashes": len({a.sha256 for a in assets if a.sha256}),
        "selectedKnownBytes": known_size_selected,
        "selectedUnknownSizeAssets": unknown_size_selected,
        "downloadedBytes": downloaded_bytes,
        "bytesByStatus": dict(sorted(bytes_by_status.items())),
        "linksOccurrences": links_count,
        "uniqueLinkUrls": unique_links_count,
        "logicalMediaGroups": discovery_stats.get("logicalMediaGroups"),
        "discoveryStats": discovery_stats,
        "referenceCount": discovery_stats.get("fileReferenceOccurrences"),
    }
    coverage = {
        "formulaAssetCoverage": "verified_selected_assets / selected_assets",
        "formulaDownloadableCoverage": "verified_selected_downloadable_assets / selected_downloadable_assets (reference_only excluded from denominator)",
        "formulaKnownByteCoverage": "sum(actual_bytes_of_verified_selected_with_known_declared_size) / sum(declared_bytes_of_selected_with_known_size); null when no selected asset has a declared size. Assets whose declared size is unknown at discovery (for example web media) are excluded from both numerator and denominator.",
        "assetCoverage": round(asset_coverage, 6),
        "downloadableAssetCoverage": round(downloadable_coverage, 6),
        "knownByteCoverage": round(known_byte_coverage, 6) if known_byte_coverage is not None else None,
        "denominatorScope": "assets discovered in the public share snapshot only; not private/deleted/redacted content",
    }
    fmt_status = dict(format_status or {})
    if "pdf" in formats and pdf_info:
        fmt_status["pdf"] = "ok" if pdf_info.get("ok") else "failed"
    report = {
        "schemaVersion": REPORT_SCHEMA,
        "exportVersion": EXPORT_VERSION,
        "generatedAt": utc_now_iso(),
        "run": {
            "runId": run_id,
            "toolVersion": EXPORT_VERSION,
            "startedAt": started_at,
            "completedAt": completed_at or utc_now_iso(),
            "cancelled": bool(cancelled),
            "archiveName": archive_name,
            "exportDir": export_dir,
            "formatsRequested": list(formats),
            "config": config_public,
        },
        "source": {
            "provider": acq_public.get("provider"),
            "shareId": acq_public.get("shareId"),
            "shareUrl": acq_public.get("shareUrl"),
            "title": normalized.get("source", {}).get("title"),
            "acquisitionMethod": acq_public.get("method"),
            "rawSha256": acq_public.get("rawSha256"),
            "rawBytes": acq_public.get("rawBytes"),
            "rawExactServerBytes": acq_public.get("rawExactServerBytes"),
        },
        "resultStatus": result_status,
        "resultReasons": result_reasons,
        "resultStatusDefinition": {
            "complete_within_discovered_scope": "Every selected asset in the discovered public-share scope is verified. This does not claim completeness of private, deleted, redacted or otherwise unavailable content.",
            "partial": "At least one selected asset is unavailable, failed, partial or reference_only, or the export was cancelled, or all assets were excluded by selection. Excluded assets are outside the selected scope and are reported as a limitation.",
            "unavailable": "The share itself or required data is not accessible.",
            "failed": "A fatal operational error prevented an archive from being built.",
        },
        "selection": {
            "spec": {
                "selected": selected_count,
                "excluded": len(excluded_assets),
                "excludedIds": sorted(excluded_ids),
                "excludedReasons": selection_reasons,
                "warnings": selection_warnings or [],
                "scopeNote": "Result status applies to the selected scope only. Excluded assets are never counted as verified.",
            },
            "view": view_resolved or {"spec": {"includeNodes": [], "excludeNodes": [], "mode": "all"}, "filtered": False},
        },
        "counts": counts,
        "coverage": coverage,
        "conversation": {
            "nodes": normalized.get("conversation", {}).get("totalNodes"),
            "currentPathNodes": normalized.get("conversation", {}).get("currentPathLength"),
            "offPathNodes": normalized.get("conversation", {}).get("offPathNodes"),
            "branches": normalized.get("conversation", {}).get("branchCount"),
            "messageCounts": normalized.get("conversation", {}).get("counts", {}).get("path"),
            "messageCountsAllNodes": normalized.get("conversation", {}).get("counts", {}).get("all"),
            "unknownContentTypes": normalized.get("conversation", {}).get("counts", {}).get("unknownContentTypes", {}),
        },
        "formats": fmt_status,
        "pdf": pdf_info,
        "zip": zip_info,
        "extraction": extraction_info,
        "acquisition": acq_public,
        "limitations": limitations,
        "warnings": warnings or [],
        "failingSelectedAssets": [
            {
                "assetId": a.asset_id,
                "originalName": a.original_name,
                "category": a.category,
                "kind": a.kind,
                "status": a.status,
                "reasonCode": a.reason_code,
                "reason": a.reason,
                "retryable": a.retryable,
                "references": len(a.references),
            }
            for a in failing_selected
        ],
        "verification": {"artifact": "verification.json", "note": "See verification.json and run 'gpt-full-exporter verify' for independent verification."},
    }
    return report


def render_report_md(report: dict[str, Any]) -> str:
    src = report.get("source", {})
    run = report.get("run", {})
    counts = report.get("counts", {})
    cov = report.get("coverage", {})
    status = report.get("resultStatus")
    lines: list[str] = []
    lines.append(f"# Export Report — {src.get('title') or src.get('shareId')}")
    lines.append("")
    lines.append(f"- **Result status:** `{status}`")
    reasons = report.get("resultReasons") or []
    if reasons:
        lines.append(f"- **Reasons:** {', '.join('`' + str(r) + '`' for r in reasons)}")
    lines.append(f"- **Source:** {src.get('shareUrl')}")
    lines.append(f"- **Share ID:** `{src.get('shareId')}`")
    lines.append(f"- **Acquisition method:** `{src.get('acquisitionMethod')}`")
    lines.append(f"- **Raw snapshot:** {src.get('rawBytes')} bytes, sha256 `{src.get('rawSha256')}`, exact server bytes: {src.get('rawExactServerBytes')}")
    lines.append(f"- **Run:** `{run.get('runId')}` — started {run.get('startedAt')} — completed {run.get('completedAt')}")
    lines.append(f"- **Archive:** `{run.get('archiveName')}` — `{run.get('exportDir')}`")
    lines.append("")
    lines.append("## What the status means")
    for k, v in (report.get("resultStatusDefinition") or {}).items():
        lines.append(f"- **`{k}`**: {v}")
    lines.append("")
    lines.append("## Scope and counts")
    lines.append(f"- Selected scope: **{counts.get('assetsSelected')}** asset(s); excluded by user: **{counts.get('assetsExcludedByUser')}**; total discovered: **{counts.get('assetsTotal')}**")
    lines.append(f"- Verified: **{counts.get('assetsVerified')}**; unavailable: **{counts.get('assetsUnavailable')}**; failed: **{counts.get('assetsFailed')}**; partial: **{counts.get('assetsPartial')}**; reference_only: **{counts.get('assetsReferenceOnly')}**")
    lines.append(f"- Coverage (selected scope): asset coverage **{cov.get('assetCoverage')}**, downloadable coverage **{cov.get('downloadableAssetCoverage')}**, known-byte coverage **{cov.get('knownByteCoverage')}**")
    lines.append(f"- Downloadable bytes verified: **{counts.get('downloadedBytes')}**; declared known bytes in selected scope: **{counts.get('selectedKnownBytes')}**; selected assets with unknown declared size: **{counts.get('selectedUnknownSizeAssets')}**")
    lines.append(f"- Distinct content hashes: **{counts.get('distinctContentHashes')}**; logical media groups: **{counts.get('logicalMediaGroups')}**; links occurrences: **{counts.get('linksOccurrences')}** ({counts.get('uniqueLinkUrls')} unique URLs)")
    lines.append("")
    lines.append("### Asset categories / kinds / statuses")
    for label, key in (("Categories", "categoryCounts"), ("Kinds", "kindCounts"), ("Selected statuses", "statusCountsSelected"), ("All statuses", "statusCountsAll")):
        d = counts.get(key) or {}
        lines.append(f"- **{label}:** " + (", ".join(f"{k}={v}" for k, v in d.items()) if d else "none"))
    lines.append("")
    lines.append("## Conversation counts")
    conv = report.get("conversation") or {}
    mc = conv.get("messageCounts") or {}
    lines.append(f"- Nodes: **{conv.get('nodes')}** total / **{conv.get('currentPathNodes')}** on current path / **{conv.get('offPathNodes')}** off-path / **{conv.get('branches')}** branch(es)")
    lines.append(f"- Current-path message counts: " + (", ".join(f"{k}={v}" for k, v in mc.items() if not isinstance(v, dict)) if mc else "n/a"))
    unk = conv.get("unknownContentTypes") or {}
    lines.append(f"- Unknown content types: " + (", ".join(f"{k}={v}" for k, v in unk.items()) if unk else "none"))
    lines.append("")
    lines.append("## Formats")
    for k, v in (report.get("formats") or {}).items():
        lines.append(f"- `{k}`: **{v}**")
    if report.get("pdf"):
        lines.append(f"- PDF detail: {report.get('pdf')}")
    if report.get("zip"):
        lines.append(f"- ZIP detail: {report.get('zip')}")
    lines.append("")
    lines.append("## Coverage formulas")
    for k in ("formulaAssetCoverage", "formulaDownloadableCoverage", "formulaKnownByteCoverage", "denominatorScope"):
        lines.append(f"- **{k}:** {cov.get(k)}")
    lines.append("")
    lines.append("## Limitations and failures (not counted as success)")
    lims = report.get("limitations") or []
    if not lims:
        lines.append("_No source limitations were recorded within the discovered scope._")
    else:
        for l in lims:
            ids = l.get("assetIds") or []
            lines.append(f"- **{l.get('code')}** × {l.get('count')}" + (f" — assets: {', '.join(ids[:20])}" + (" …" if len(ids) > 20 else "") if ids else "") + (f" — {l.get('note')}" if l.get("note") else ""))
    failing = report.get("failingSelectedAssets") or []
    if failing:
        lines.append("")
        lines.append("### Failing / unavailable selected assets")
        lines.append("| Asset | Name | Category | Kind | Status | Reason | Retryable |")
        lines.append("|---|---|---|---|---|---|---|")
        for f in failing:
            lines.append(f"| {f.get('assetId')} | {str(f.get('originalName') or '').replace('|', '\\|')} | {f.get('category')} | {f.get('kind')} | {f.get('status')} | {f.get('reasonCode') or ''}: {str(f.get('reason') or '').replace('|', '\\|')[:120]} | {f.get('retryable')} |")
    lines.append("")
    lines.append("## Acquisition methods")
    for att in (report.get("acquisition", {}) or {}).get("attempts", []):
        lines.append(f"- `{att.get('method')}` → **{att.get('status')}**" + (f" (http {att.get('httpStatus')}, {att.get('bytes')} bytes, {att.get('durationMs')} ms)" if att.get("status") == "success" else f" — {att.get('errorCode')}: {str(att.get('error') or '')[:120]}"))
    lines.append("")
    if report.get("warnings"):
        lines.append("## Warnings")
        for w in report["warnings"]:
            lines.append(f"- `{w.get('code')}`: {str(w.get('message') or w)[:300]}")
        lines.append("")
    lines.append("## Next steps")
    if status == "complete_within_discovered_scope":
        lines.append("- The selected discovered scope is complete and verified. Keep `checksums.sha256` and `manifest.json` with the archive.")
    else:
        lines.append("- Review the limitations table; for retryable failures run `gpt-full-exporter resume <export-dir>/.state/state.json --retry-failed` (or re-export).")
        lines.append("- Source-blocked items (for example `source_safety_check_failed`) cannot be fetched by any client; they are documented rather than silently dropped.")
    lines.append("- Run `gpt-full-exporter verify <archive-folder-or-zip>` to re-check checksums, manifest, local links and ZIP integrity.")
    return "\n".join(lines).rstrip() + "\n"


def build_archive_readme_en(report: dict[str, Any], manifest: dict[str, Any], assets: list[Asset]) -> str:
    src = report.get("source", {})
    lines = [
        f"# {src.get('title') or 'ChatGPT Share Export'}",
        "",
        f"- **Source URL:** {src.get('shareUrl')}",
        f"- **Share ID:** `{src.get('shareId')}`",
        f"- **Exported:** {report.get('run', {}).get('completedAt') or utc_now_iso()}",
        f"- **Tool:** GPT-Full-Exporter {EXPORT_VERSION}",
        f"- **Result status:** `{report.get('resultStatus')}`" + (f" ({', '.join(report.get('resultReasons') or [])})" if report.get("resultReasons") else ""),
        "",
        "## What is in this archive",
        "",
        "| Path | Purpose |",
        "|---|---|",
        "| `conversation.visible.md` | Readable main conversation (visible user/assistant turns) with local links for verified files |",
        "| `conversation.md` | Full readable view: visible conversation + thinking, tool calls/outputs, hidden/internal nodes, branches, inventory, web media and references |",
        "| `conversation.html` | Safe offline viewer (no scripts, no remote auto-load); open it in any modern browser |",
        "| `conversation.txt` | Simple plain-text transcript |",
        "| `conversation.pdf` | Optional local PDF rendering of the offline HTML (when requested and available) |",
        "| `conversation.json` | Normalized, lossless-oriented structured conversation (nodes, messages, assets summary, counts, acquisition) |",
        "| `manifest.json` | Complete inventory: every discovered asset/reference with status, path, hashes and provenance |",
        "| `links.json` | All discovered URLs/link occurrences and file reference mappings |",
        "| `report.json` / `report.md` | Machine- and human-readable completeness/coverage report, limitations and failures |",
        "| `verification.json` | Result of independent verification run on this archive |",
        "| `checksums.sha256` | SHA-256 of every archive file (except itself) |",
        "| `raw/share-response.json` | Exact raw bytes returned by the public share data endpoint (if acquired); private/local-only |",
        "| `raw/page.html` | Public share page snapshot (optional, for debugging; not rendered as trusted content) |",
        "| `raw/sources-index.json` | Acquisition methods, timestamps, parser versions and artifacts provenance |",
        "| `files/` | Original files: `uploaded/`, `generated/`, `other/` (PDF, DOCX, HTML, media, archives, etc. — arbitrary extensions preserved) |",
        "| `assets/` | Web media discovered in the conversation (`external-media/images|video|audio|other/`) and inline data files (`inline/`) |",
        "| `extracted/` | Optional derived extraction (only with `--extract-contents`); originals in `files/` are never modified |",
        "| `logs/export.log` | Sanitized run log (no cookies, tokens or signed URLs) |",
        "",
        "## Offline viewing",
        "",
        "1. Extract the ZIP (if you downloaded the ZIP) or open this folder directly.",
        "2. Open `conversation.html` in a browser for a safe offline read; it uses only local CSS and local archived files. External links are plain links and are not loaded automatically.",
        "3. For reading in a Markdown app, open `conversation.visible.md` (main view) or `conversation.md` (everything).",
        "4. Verify integrity any time with: `gpt-full-exporter verify <this-folder-or-zip>`",
        "",
        "## Important interpretation notes",
        "",
        "- `complete_within_discovered_scope` means every **selected asset discovered in the public share snapshot** was downloaded and verified. It is **not** a claim about private/deleted/redacted content or what the original account may contain.",
        "- `unavailable` / `failed` / `reference_only` assets are kept in the inventory with their exact reason. They are never silently dropped or counted as downloaded.",
        "- `reference_only` means a link such as a sandbox path exists, but the public share exposes no downloadable file identity for it.",
        "- `excluded_by_user` assets were left out by selection; the result status applies only to the selected scope.",
        "- Web-search result thumbnails/full hosted images and generated image widgets are archived as web media variants when legitimately downloadable. External `original_content_url` provenance is recorded as a reference, not downloaded by default.",
        "- Raw HTML/JS/SVG/PDF/office files are untrusted data. They are stored as-is under `files/` and are **never executed or rendered inline**; the offline viewer escapes message HTML and never runs scripts.",
        "- Signed/expiring URLs and credentials are redacted from reports/logs. `raw/` files may contain the data the public share exposed; treat the archive as private.",
        "",
        "## Status summary",
        "",
        f"- Discovered assets: **{report.get('counts', {}).get('assetsTotal')}**; selected: **{report.get('counts', {}).get('assetsSelected')}**; excluded by user: **{report.get('counts', {}).get('assetsExcludedByUser')}**",
        f"- Verified: **{report.get('counts', {}).get('assetsVerified')}**; unavailable: **{report.get('counts', {}).get('assetsUnavailable')}**; failed: **{report.get('counts', {}).get('assetsFailed')}**; partial: **{report.get('counts', {}).get('assetsPartial')}**; reference_only: **{report.get('counts', {}).get('assetsReferenceOnly')}**",
        "",
        "See `report.md` and `manifest.json` for the full per-asset table and reasons.",
        "",
        "## Privacy and non-affiliation",
        "",
        "GPT-Full-Exporter is a local-first tool and is not affiliated with, endorsed by, or sponsored by OpenAI. It only processes Share data that the public link exposes and that the user is authorized to archive. No data is uploaded to third-party services by this tool; no telemetry is included.",
        "",
    ]
    return "\n".join(lines)


def build_archive_readme_fa(report: dict[str, Any], manifest: dict[str, Any], assets: list[Asset]) -> str:
    src = report.get("source", {})
    lines = [
        f"# {src.get('title') or 'خروجی Share ChatGPT'}",
        "",
        f"- **لینک منبع:** {src.get('shareUrl')}",
        f"- **شناسه Share:** `{src.get('shareId')}`",
        f"- **زمان خروجی:** {report.get('run', {}).get('completedAt') or utc_now_iso()}",
        f"- **ابزار:** GPT-Full-Exporter {EXPORT_VERSION}",
        f"- **وضعیت نتیجه:** `{report.get('resultStatus')}`" + (f" ({', '.join(report.get('resultReasons') or [])})" if report.get("resultReasons") else ""),
        "",
        "## داخل این آرشیو چیست؟",
        "",
        "| مسیر | توضیح |",
        "|---|---|",
        "| `conversation.visible.md` | نمای خوانای مکالمه قابل مشاهده (پیام‌های کاربر و دستیار) + لینک محلی فایل‌های تأییدشده |",
        "| `conversation.md` | نمای کامل: مکالمه قابل مشاهده + thinking، tool call/output، پیام‌های hidden، شاخه‌ها، فهرست دارایی‌ها، رسانه وب و ارجاعات |",
        "| `conversation.html` | نمایشگر آفلاین امن (بدون اسکریپت و بدون بارگذاری خودکار از اینترنت) |",
        "| `conversation.txt` | متن ساده و خوانا |",
        "| `conversation.pdf` | PDF محلی اختیاری (در صورت درخواست و موجود بودن موتور PDF) |",
        "| `conversation.json` | داده ساختاری نرمال‌شده و lossless-oriented (نودها، پیام‌ها، خلاصه دارایی‌ها، شمارش‌ها، روش دریافت) |",
        "| `manifest.json` | فهرست کامل همه دارایی‌ها/ارجاعات با وضعیت، مسیر، هش و منشأ |",
        "| `links.json` | همه URLها/ارجاعات لینکی و نگاشت ارجاع فایل‌ها |",
        "| `report.json` / `report.md` | گزارش ماشینی و خوانای کامل بودن، پوشش، محدودیت‌ها و خطاها |",
        "| `verification.json` | نتیجه بررسی مستقل سلامت آرشیو |",
        "| `checksums.sha256` | SHA-256 همه فایل‌های آرشیو (به‌جز خودش) |",
        "| `raw/share-response.json` | بایت خام دقیق پاسخ API عمومی Share (در صورت دریافت)؛ خصوصی و محلی |",
        "| `raw/page.html` | snapshot صفحه عمومی Share (اختیاری، برای عیب‌یابی؛ به‌عنوان محتوای مورد اعتماد رندر نمی‌شود) |",
        "| `raw/sources-index.json` | روش‌های دریافت، زمان‌ها، نسخه parser و منشأ خام |",
        "| `files/` | فایل‌های اصلی در `uploaded/`، `generated/`، `other/` (هر پسوندی؛ بدون تغییر) |",
        "| `assets/` | رسانه وب کشف‌شده (`external-media/...`) و فایل‌های inline (`inline/`) |",
        "| `extracted/` | استخراج مشتق اختیاری (فقط با `--extract-contents`)؛ اصل فایل‌ها در `files/` دست‌نخورده می‌ماند |",
        "| `logs/export.log` | لاگ پاک‌سازی‌شده (بدون کوکی، توکن یا URL امضاشده) |",
        "",
        "## مشاهده آفلاین",
        "",
        "۱. ZIP را باز کن یا مستقیم پوشه را باز کن.",
        "۲. برای مطالعه امن و آفلاین `conversation.html` را در مرورگر باز کن؛ CSS و فایل‌ها همه محلی هستند و هیچ درخواست شبکه‌ای خودکار انجام نمی‌شود.",
        "۳. برای مطالعه در برنامه‌های Markdown، `conversation.visible.md` (نمای اصلی) یا `conversation.md` (همه‌چیز) را باز کن.",
        "۴. برای بررسی مجدد سلامت: `gpt-full-exporter verify <پوشه-یا-zip>`",
        "",
        "## نکات مهم تفسیر نتیجه",
        "",
        "- `complete_within_discovered_scope` یعنی همه دارایی‌های انتخاب‌شده در دامنه قابل مشاهده Share عمومی دانلود و تأیید شده‌اند؛ ادعایی درباره محتوای خصوصی، حذف‌شده یا redactشده نیست.",
        "- موارد `unavailable`، `failed` و `reference_only` با دلیل دقیق در فهرست می‌مانند و هیچ‌وقت مخفیانه حذف یا موفق حساب نمی‌شوند.",
        "- `reference_only` یعنی ارجاعی مثل مسیر sandbox وجود دارد ولی Share عمومی شناسه فایل قابل دانلودی ارائه نکرده است.",
        "- `excluded_by_user` یعنی طبق انتخاب کاربر حذف شده؛ وضعیت نتیجه فقط برای دامنه انتخاب‌شده معتبر است.",
        "- فایل‌های HTML/JS/SVG/PDF/Office داده غیرقابل اعتمادند؛ دست‌نخورده ذخیره می‌شوند و هرگز اجرا یا inline رندر نمی‌شوند.",
        "- URLهای امضاشده/موقت در گزارش‌ها و لاگ‌ها redact می‌شوند. پوشه `raw/` ممکن است داده واقعی Share را داشته باشد؛ آرشیو را خصوصی نگه دار.",
        "- این ابزار وابسته رسمی به OpenAI نیست و فقط روی داده‌ای کار می‌کند که لینک عمومی Share در اختیار کاربر قرار می‌دهد.",
        "",
        "## خلاصه وضعیت",
        "",
        f"- دارایی‌های کشف‌شده: **{report.get('counts', {}).get('assetsTotal')}**؛ انتخاب‌شده: **{report.get('counts', {}).get('assetsSelected')}**؛ حذف‌شده توسط کاربر: **{report.get('counts', {}).get('assetsExcludedByUser')}**",
        f"- تأییدشده: **{report.get('counts', {}).get('assetsVerified')}**؛ در دسترس نبودن: **{report.get('counts', {}).get('assetsUnavailable')}**؛ ناموفق: **{report.get('counts', {}).get('assetsFailed')}**؛ ناقص: **{report.get('counts', {}).get('assetsPartial')}**؛ reference_only: **{report.get('counts', {}).get('assetsReferenceOnly')}**",
        "",
        "جدول کامل هر دارایی و دلایل در `report.md` و `manifest.json` است.",
        "",
    ]
    return "\n".join(lines)
