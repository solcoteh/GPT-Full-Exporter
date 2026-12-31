"""Orchestration pipeline: scan -> plan -> download -> render -> verify -> package."""
from __future__ import annotations

import json
import logging
import os
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Callable, Optional

from .archive import (
    create_export_dir,
    create_zip,
    iter_archive_files,
    rel_posix,
    sha256_bytes,
    sha256_file,
    verify_zip,
    write_bytes,
    write_checksums,
    write_json,
    write_text,
)
from .config import ExportConfig, parse_formats
from .content_extract import extract_contents
from .discovery import DiscoveryResult, discover_assets
from .downloader import Downloader
from .errors import (
    ERR_CANCELLED,
    ERR_INVALID_ARGUMENT,
    ERR_SHARE_UNAVAILABLE,
    ERR_VERIFY_FAILED,
    EXIT_CANCELLED,
    EXIT_FATAL,
    EXIT_INVALID,
    EXIT_OK,
    EXIT_PARTIAL,
    CancelledError,
    ConfigError,
    DownloadError,
    ExporterError,
    InvalidInputError,
    SourceUnavailableError,
)
from .events import EventEmitter
from .graph import GraphInfo, analyze_graph
from .http_client import HttpClient
from .i18n import t
from .models import Asset, STATUS_DISCOVERED, STATUS_EXCLUDED, STATUS_FAILED, STATUS_PARTIAL, STATUS_REFERENCE_ONLY, STATUS_SELECTED, STATUS_UNAVAILABLE, STATUS_VERIFIED, STATUS_DOWNLOADING, STATUS_RESOLVING, utc_now_iso
from .normalize import build_links_document, build_normalized_conversation
from .pdf import generate_pdf
from .rendering import Renderer, render_all
from .reporting import (
    build_archive_readme_en,
    build_archive_readme_fa,
    build_report,
    determine_result_status,
    render_report_md,
)
from .selection import SelectionResult, SelectionSpec, ViewSpec, apply_selection, resolve_view
from .share_provider import AcquiredShare, acquire_share
from .storage import PathAllocator
from .url_policy import parse_share_url, redact_text, redact_url
from .verification import verify_archive
from .version import (
    ACQUISITION_VERSION,
    EXPORT_VERSION,
    LINKS_SCHEMA,
    MANIFEST_SCHEMA,
    PARSER_VERSION,
    REPORT_SCHEMA,
    STATE_SCHEMA,
)

logger = logging.getLogger("gpt_full_exporter.pipeline")


@dataclass
class ScanOutcome:
    config: ExportConfig
    acq: AcquiredShare
    graph: GraphInfo
    discovery: DiscoveryResult
    normalized: dict[str, Any]
    links_doc: dict[str, Any]
    warnings: list[dict[str, Any]]
    http: HttpClient

    @property
    def share_id(self) -> str:
        return self.acq.share.share_id

    @property
    def share_url(self) -> str:
        return self.acq.share.canonical_url


def _refresh_discovery_stats(discovery: DiscoveryResult) -> None:
    from collections import Counter
    counts = Counter(a.status for a in discovery.assets)
    discovery.stats["statuses"] = dict(sorted(counts.items()))
    discovery.stats["referenceOnlyAssets"] = counts.get(STATUS_REFERENCE_ONLY, 0)
    discovery.stats["assets"] = len(discovery.assets)


def scan_share(
    share_url: str,
    config: ExportConfig,
    emitter: Optional[EventEmitter] = None,
    cancel_event: Optional[threading.Event] = None,
) -> ScanOutcome:
    config = config.validated()
    parse_share_url(share_url)  # validate early with a clean error
    http = HttpClient(config)
    try:
        acq = acquire_share(share_url, config, http, emitter=emitter, cancel_event=cancel_event)
        graph = analyze_graph(acq.raw)
        discovery = discover_assets(acq.raw, graph)
        normalized = build_normalized_conversation(acq, graph, discovery)
        links_doc = build_links_document(acq, graph, discovery)
    except Exception:
        http.close()
        raise
    warnings: list[dict[str, Any]] = []
    warnings.extend(acq.warnings)
    warnings.extend(graph.warnings)
    warnings.extend(discovery.warnings)
    if emitter:
        for a in discovery.assets:
            emitter.emit("asset_discovered", assetId=a.asset_id, sourceId=a.source_id, category=a.category, kind=a.kind, variantRole=a.variant_role, name=a.original_name, status=a.status)
    return ScanOutcome(config=config, acq=acq, graph=graph, discovery=discovery, normalized=normalized, links_doc=links_doc, warnings=warnings, http=http)


def scan_to_json(outcome: ScanOutcome, *, locale: str = "en") -> dict[str, Any]:
    assets = outcome.discovery.assets
    return {
        "schemaVersion": "gpt-full-exporter.scan.v1",
        "exportVersion": EXPORT_VERSION,
        "scannedAt": utc_now_iso(),
        "source": {
            "provider": outcome.acq.share.provider,
            "shareId": outcome.share_id,
            "shareUrl": outcome.share_url,
            "title": outcome.acq.raw.get("title"),
            "model": outcome.acq.raw.get("default_model_slug"),
        },
        "acquisition": outcome.acq.to_public_dict(),
        "conversationCounts": outcome.graph.counts,
        "discovery": outcome.discovery.stats,
        "assets": [a.to_dict() for a in sorted(assets, key=lambda x: x.asset_id)],
        "links": {
            "occurrences": len(outcome.discovery.links),
            "uniqueUrls": outcome.discovery.stats.get("uniqueLinkUrls"),
            "fileReferenceOccurrences": outcome.discovery.stats.get("fileReferenceOccurrences"),
        },
        "logicalMediaGroups": outcome.discovery.logical_media,
        "warnings": outcome.warnings,
        "notes": [
            "scan does not download asset bodies; statuses reflect discovery only.",
            "Use 'gpt-full-exporter export' to download, verify and package everything.",
        ],
    }


class RunLog:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write(self, level: str, message: str) -> None:
        msg = redact_text(str(message))
        self.lines.append(f"{utc_now_iso()} [{level.upper()}] {msg}")

    def flush_to(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        write_text(path, "\n".join(self.lines) + ("\n" if self.lines else ""))


def _compact_asset_state(asset: Asset) -> dict[str, Any]:
    return {
        "status": asset.status,
        "storagePath": asset.storage_path,
        "sizeActual": asset.size_actual,
        "sha256": asset.sha256,
        "mimeDetected": asset.mime_detected,
        "mimeDeclared": asset.mime_declared,
        "sizeDeclared": asset.size_declared,
        "sizeVerified": asset.size_verified,
        "hashVerified": asset.hash_verified,
        "reasonCode": asset.reason_code,
        "reason": asset.reason,
        "retryable": asset.retryable,
        "download": asset.download,
        "validation": asset.validation,
    }


def _state_write(path: Path, state: dict[str, Any]) -> None:
    write_json(path, state)


def _restore_asset_from_state(asset: Asset, st: dict[str, Any], export_dir: Path) -> bool:
    """Restore verified asset if file on disk matches state; returns True if restored verified."""
    status = st.get("status")
    path = st.get("storagePath")
    sha = st.get("sha256")
    if status in (STATUS_VERIFIED, "downloaded") and path:
        p = export_dir / str(path).replace("/", os.sep)
        if p.exists() and p.is_file():
            try:
                actual_sha = sha256_file(p)
            except Exception:
                actual_sha = None
            if actual_sha and sha and actual_sha.lower() == str(sha).lower():
                asset.status = STATUS_VERIFIED
                asset.storage_path = path
                asset.size_actual = st.get("sizeActual", p.stat().st_size)
                asset.sha256 = actual_sha
                asset.mime_detected = st.get("mimeDetected")
                asset.mime_declared = st.get("mimeDeclared") or asset.mime_declared
                asset.size_declared = st.get("sizeDeclared", asset.size_declared)
                asset.size_verified = st.get("sizeVerified")
                asset.hash_verified = st.get("hashVerified")
                asset.download = st.get("download") or {}
                asset.validation = st.get("validation") or {}
                asset.reason_code = None
                asset.reason = None
                asset.retryable = False
                return True
    return False


def _apply_selection_statuses(assets: list[Asset], sel: SelectionResult, *, log: Optional[RunLog] = None) -> None:
    for a in assets:
        if a.asset_id in sel.excluded:
            a.set_status(STATUS_EXCLUDED, reason_code="excluded_by_user", reason=sel.reasons.get(a.asset_id, "excluded_by_user"), retryable=False)
        elif a.asset_id in sel.selected:
            if a.status == STATUS_REFERENCE_ONLY:
                continue
            if a.status not in (STATUS_VERIFIED,):
                a.set_status(STATUS_SELECTED, reason_code=None, reason=None, retryable=None)


def _build_manifest(
    *,
    run_id: str,
    archive_name: str,
    export_dir: Path,
    formats: tuple[str, ...],
    normalized: dict[str, Any],
    links_doc: dict[str, Any],
    assets: list[Asset],
    selection: SelectionResult,
    discovery: DiscoveryResult,
    acq: AcquiredShare,
    outputs: list[str],
    started_at: str,
    report: dict[str, Any],
    view_resolved: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    from collections import Counter
    status_counts = dict(sorted(Counter(a.status for a in assets).items()))
    category_counts = dict(sorted(Counter(a.category for a in assets).items()))
    kind_counts = dict(sorted(Counter(a.kind for a in assets).items()))
    raw_info = {
        "path": "raw/share-response.json",
        "bytes": len(acq.raw_bytes),
        "sha256": acq.raw_sha256,
        "exactServerBytes": acq.raw_exact_server_bytes,
        "acquisitionMethod": acq.method,
        "parserVersion": acq.parser_version,
    }
    if acq.page_html is not None:
        raw_info["pageHtml"] = {
            "path": "raw/page.html",
            "bytes": len(acq.page_html),
            "sha256": sha256_bytes(acq.page_html),
        }
    sel_manifest = selection.spec.to_dict()
    sel_manifest["view"] = view_resolved or {"spec": ViewSpec().to_dict(), "filtered": False}
    manifest = {
        "schemaVersion": MANIFEST_SCHEMA,
        "exportVersion": EXPORT_VERSION,
        "generatedAt": utc_now_iso(),
        "runId": run_id,
        "source": normalized.get("source", {}),
        "archive": {
            "name": archive_name,
            "exportDirName": export_dir.name,
            "formats": list(formats),
            "outputs": sorted(set(outputs)),
            "createdAt": started_at,
            "completedAt": utc_now_iso(),
            "resultStatus": report.get("resultStatus"),
            "resultReasons": report.get("resultReasons"),
        },
        "selection": sel_manifest,
        "counts": {
            "conversation": normalized.get("conversation", {}).get("counts", {}),
            "assets": {
                "total": len(assets),
                "selected": selection.selected_count,
                "excluded": selection.excluded_count,
                "statusCounts": status_counts,
                "categoryCounts": category_counts,
                "kindCounts": kind_counts,
                "verified": sum(1 for a in assets if a.status in (STATUS_VERIFIED, "downloaded")),
            },
            "links": {
                "occurrences": len(discovery.links),
                "uniqueUrls": len({l["url"] for l in discovery.links}),
                "logicalMediaGroups": len(discovery.logical_media),
            },
        },
        "assets": [a.to_dict() for a in sorted(assets, key=lambda x: x.asset_id)],
        "logicalMediaGroups": discovery.logical_media,
        "links": {
            "path": "links.json",
            "schemaVersion": LINKS_SCHEMA,
            "occurrences": len(links_doc.get("links", [])),
            "uniqueUrls": len(links_doc.get("uniqueLinks", [])),
            "fileReferences": len(links_doc.get("fileReferences", [])),
        },
        "raw": raw_info,
        "documents": {
            "conversation": "conversation.json",
            "visibleMarkdown": "conversation.visible.md",
            "fullMarkdown": "conversation.md",
            "html": "conversation.html",
            "text": "conversation.txt",
            "pdf": "conversation.pdf",
            "reportJson": "report.json",
            "reportMd": "report.md",
            "links": "links.json",
            "verification": "verification.json",
            "checksums": "checksums.sha256",
        },
        "notes": [
            "All paths are relative to the archive root and use forward slashes.",
            "statusCounts and assets are the authoritative inventory; excluded_by_user and unavailable/reference_only never count as verified.",
            "Signed URLs are never persisted; sourceUrl for sensitive media is redacted.",
        ],
    }
    return manifest


def _write_sources_index(acq: AcquiredShare) -> dict[str, Any]:
    sources = [{
        "id": "share-response",
        "path": "raw/share-response.json",
        "kind": "structured_share_payload",
        "acquisitionMethod": acq.method,
        "bytes": len(acq.raw_bytes),
        "sha256": acq.raw_sha256,
        "exactServerBytes": acq.raw_exact_server_bytes,
        "parserVersion": acq.parser_version,
        "acquiredAt": utc_now_iso(),
    }]
    if acq.page_html is not None:
        sources.append({
            "id": "page-html",
            "path": "raw/page.html",
            "kind": "public_page_snapshot",
            "bytes": len(acq.page_html),
            "sha256": sha256_bytes(acq.page_html),
            "note": "Saved as untrusted raw snapshot for debugging; never rendered as trusted content.",
        })
    doc = {
        "schemaVersion": "gpt-full-exporter.sources.v1",
        "exportVersion": EXPORT_VERSION,
        "generatedAt": utc_now_iso(),
        "source": {"provider": acq.share.provider, "shareId": acq.share.share_id, "shareUrl": acq.share.canonical_url},
        "acquisitionVersion": ACQUISITION_VERSION,
        "parserVersion": PARSER_VERSION,
        "method": acq.method,
        "attempts": acq.attempts,
        "artifacts": sources,
        "warnings": acq.warnings,
        "safetyNotes": [
            "No account credentials, cookies, Authorization headers or signed URLs are stored here.",
            "Raw response is local-only; inspect privacy before sharing.",
        ],
    }
    return doc


def _finalize_export(
    *,
    outcome: ScanOutcome,
    assets: list[Asset],
    selection: SelectionResult,
    formats: tuple[str, ...],
    export_dir: Path,
    archive_name: str,
    run_id: str,
    started_at: str,
    emitter: Optional[EventEmitter],
    log: RunLog,
    cancelled: bool = False,
    view_resolved: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    config = outcome.config
    acq = outcome.acq
    graph = outcome.graph
    discovery = outcome.discovery
    _refresh_discovery_stats(discovery)
    # Build final normalized + links documents using final statuses.
    normalized = build_normalized_conversation(acq, graph, discovery)
    links_doc = build_links_document(acq, graph, discovery)
    raw_dir = export_dir / "raw"
    raw_dir.mkdir(parents=True, exist_ok=True)
    write_bytes(raw_dir / "share-response.json", acq.raw_bytes)
    if acq.page_html is not None:
        write_bytes(raw_dir / "page.html", acq.page_html)
    write_json(raw_dir / "sources-index.json", _write_sources_index(acq))
    write_json(export_dir / "conversation.json", normalized)
    write_json(export_dir / "links.json", links_doc)

    # Render views (optional message/branch filter is render-only; JSON/inventory stay complete)
    render_info = render_all(normalized, assets, links_doc, export_dir, formats, title=(acq.raw.get("title") or None), view=view_resolved)
    format_status: dict[str, Any] = dict(render_info.get("formatStatus") or {})
    if "json" in formats:
        format_status["json"] = "ok"
    warnings: list[dict[str, Any]] = list(outcome.warnings)
    for vw in (view_resolved or {}).get("warnings") or []:
        if vw not in warnings:
            warnings.append(vw)
    pdf_info: Optional[dict[str, Any]] = None
    outputs: list[str] = ["conversation.json", "links.json", "manifest.json", "report.json", "report.md", "README.md", "README.fa.md"]
    outputs.extend(render_info.get("files", {}).get("md", []))
    outputs.extend(render_info.get("files", {}).get("txt", []))
    outputs.extend(render_info.get("files", {}).get("html", []))
    if "pdf" in formats:
        renderer = Renderer(normalized, assets, links_doc, view=view_resolved)
        html_path = export_dir / "conversation.html"
        tmp_html = None
        try:
            if "html" not in formats or not html_path.exists():
                tmp_html = export_dir / ".work" / "pdf-source.html"
                tmp_html.parent.mkdir(parents=True, exist_ok=True)
                tmp_html.write_text(renderer.render_html(title=(acq.raw.get("title") or None)), encoding="utf-8", newline="\n")
                html_path = tmp_html
            pdf_path = export_dir / "conversation.pdf"
            pdf_info = generate_pdf(html_path, pdf_path, config)
            if pdf_info.get("ok"):
                format_status["pdf"] = "ok"
                outputs.append("conversation.pdf")
                log.write("INFO", f"PDF generated via {pdf_info.get('engine')} ({pdf_info.get('bytes')} bytes)")
            else:
                format_status["pdf"] = "failed"
                warnings.append({"code": pdf_info.get("errorCode") or "pdf_engine_unavailable", "message": f"PDF was requested but could not be generated: {pdf_info.get('error')}"})
                log.write("WARN", f"PDF generation failed: {pdf_info.get('error')}")
                try:
                    if pdf_path.exists():
                        pdf_path.unlink()
                except Exception:
                    pass
        finally:
            if tmp_html is not None:
                try:
                    tmp_html.unlink()
                except Exception:
                    pass
    # Optional derived extraction
    extraction_info: Optional[dict[str, Any]] = None
    if config.extract_contents:
        extraction_info = extract_contents(export_dir, assets, config, logger=log)
        log.write("INFO", f"Optional extraction: processed={extraction_info.get('assetsProcessed')} ok={extraction_info.get('ok')} blockedOrFailed={extraction_info.get('blockedOrFailed')}")
        # compact for report
        extraction_report = {
            "requested": True,
            "assetsProcessed": extraction_info.get("assetsProcessed"),
            "ok": extraction_info.get("ok"),
            "blockedOrFailed": extraction_info.get("blockedOrFailed"),
            "index": extraction_info.get("index"),
            "items": [
                {k: v for k, v in it.items() if k not in ("entries",)}
                for it in (extraction_info.get("items") or [])
            ],
        }
    else:
        extraction_report = None

    zip_requested = "zip" in formats
    zip_name = f"{archive_name}.zip"
    zip_path = export_dir.parent / zip_name
    # Do not overwrite an existing zip without permission: collision-safe sibling name.
    if zip_requested:
        n = 1
        while zip_path.exists():
            n += 1
            zip_path = export_dir.parent / f"{archive_name}-{n}.zip"

    report = build_report(
        run_id=run_id,
        started_at=started_at,
        completed_at=utc_now_iso(),
        config_public=config.public_dict(),
        acq_public=acq.to_public_dict(),
        normalized=normalized,
        assets=assets,
        selected_ids=selection.selected,
        excluded_ids=selection.excluded,
        selection_reasons=selection.reasons,
        selection_warnings=selection.warnings,
        discovery_stats=discovery.stats,
        links_count=len(discovery.links),
        unique_links_count=len({l["url"] for l in discovery.links}),
        formats=formats,
        format_status=format_status,
        pdf_info=pdf_info,
        zip_info={"requested": zip_requested, "targetName": zip_path.name if zip_requested else None, "note": "ZIP created after report/checksums; verify separately."} if zip_requested else None,
        extraction_info=extraction_report,
        warnings=warnings,
        cancelled=cancelled,
        archive_name=archive_name,
        export_dir=str(export_dir),
        view_resolved=view_resolved,
    )
    write_json(export_dir / "report.json", report)
    write_text(export_dir / "report.md", render_report_md(report))
    manifest = _build_manifest(
        run_id=run_id,
        archive_name=archive_name,
        export_dir=export_dir,
        formats=formats,
        normalized=normalized,
        links_doc=links_doc,
        assets=assets,
        selection=selection,
        discovery=discovery,
        acq=acq,
        outputs=outputs,
        started_at=started_at,
        report=report,
        view_resolved=view_resolved,
    )
    write_json(export_dir / "manifest.json", manifest)
    write_text(export_dir / "README.md", build_archive_readme_en(report, manifest, assets))
    write_text(export_dir / "README.fa.md", build_archive_readme_fa(report, manifest, assets))
    log.write("INFO", f"Export finalized: status={report.get('resultStatus')} verified={report.get('counts', {}).get('assetsVerified')}/{report.get('counts', {}).get('assetsSelected')} archive={export_dir.name}")
    log.flush_to(export_dir / "logs" / "export.log")
    if emitter:
        emitter.emit("render_completed", formats=list(formats), formatStatus=format_status)

    # Checksums + independent folder verification + verification.json + recomputed checksums (includes verification.json)
    checksum_info = write_checksums(export_dir)
    verification = verify_archive(export_dir, strict=config.strict_verify)
    write_json(export_dir / "verification.json", verification)
    checksum_info = write_checksums(export_dir)
    if emitter:
        emitter.emit("verification_completed", target="folder", ok=verification.get("ok"), errors=len(verification.get("errors", [])))

    zip_info: Optional[dict[str, Any]] = None
    zip_verification: Optional[dict[str, Any]] = None
    if zip_requested:
        try:
            zip_info = create_zip(export_dir, zip_path)
            zip_verification = verify_archive(zip_path, strict=config.strict_verify)
            zip_info["verificationOk"] = bool(zip_verification.get("ok"))
            if emitter:
                emitter.emit("archive_created", path=str(zip_path), bytes=zip_info.get("bytes"), sha256=zip_info.get("sha256"), entries=zip_info.get("entries"), verified=zip_info.get("verified"))
                emitter.emit("verification_completed", target="zip", ok=zip_verification.get("ok"), errors=len(zip_verification.get("errors", [])))
            log.write("INFO", f"ZIP created: {zip_path.name} entries={zip_info.get('entries')} bytes={zip_info.get('bytes')} verified={zip_info.get('verified')} folderVerify={zip_verification.get('ok')}")
        except Exception as exc:
            zip_info = {"path": str(zip_path), "name": zip_path.name, "verified": False, "error": f"{type(exc).__name__}: {exc}"}
            warnings.append({"code": "zip_creation_failed", "message": zip_info["error"]})
            log.write("ERROR", f"ZIP creation failed: {type(exc).__name__}: {exc}")
            if emitter:
                emitter.emit("warning", code="zip_creation_failed", message=zip_info["error"])

    result_status = report.get("resultStatus")
    return {
        "ok": result_status == "complete_within_discovered_scope" and not cancelled,
        "status": result_status,
        "resultReasons": report.get("resultReasons", []),
        "cancelled": bool(cancelled),
        "archiveName": archive_name,
        "exportDir": str(export_dir),
        "zipPath": str(zip_path) if zip_info else None,
        "zip": zip_info,
        "zipVerification": zip_verification,
        "verification": verification,
        "formats": format_status,
        "pdf": pdf_info,
        "checksums": checksum_info,
        "report": report,
        "manifestPath": str(export_dir / "manifest.json"),
        "reportPath": str(export_dir / "report.json"),
        "counts": report.get("counts"),
        "warnings": warnings,
        "outputs": outputs,
        "normalized": normalized,
        "linksDoc": links_doc,
        "manifest": manifest,
    }


def export_share(
    share_url: str,
    config: ExportConfig,
    selection: Optional[SelectionSpec] = None,
    *,
    interactive: bool = False,
    emitter: Optional[EventEmitter] = None,
    cancel_event: Optional[threading.Event] = None,
    emit: bool = True,
    view: Optional[ViewSpec] = None,
    pause_event: Optional[threading.Event] = None,
) -> dict[str, Any]:
    config = config.validated()
    run_id = uuid.uuid4().hex[:16]
    started_at = utc_now_iso()
    selection_spec = selection or SelectionSpec()
    log = RunLog()
    em = emitter or EventEmitter(run_id)
    run_id = em.run_id
    cancel_event = cancel_event or threading.Event()
    outcome: Optional[ScanOutcome] = None
    export_dir: Optional[Path] = None
    state_path: Optional[Path] = None
    state: dict[str, Any] = {}
    try:
        log.write("INFO", f"Export started shareId={parse_share_url(share_url).share_id} runId={run_id}")
        outcome = scan_share(share_url, config, emitter=em, cancel_event=cancel_event)
        assets = outcome.discovery.assets
        formats = config.formats
        archive_name_override = config.archive_name
        if interactive:
            selection_spec, formats, archive_name_override = _interactive_choose(outcome, config)
        sel = apply_selection(assets, selection_spec)
        view_spec = view or ViewSpec()
        view_resolved = resolve_view(outcome.normalized.get("nodes") or {}, view_spec)
        # Choose archive directory
        export_dir, archive_name = create_export_dir(config.output_root, archive_name_override, outcome.acq.raw.get("title"), outcome.share_id)
        state_path = export_dir / ".state" / "state.json"
        state = {
            "schemaVersion": STATE_SCHEMA,
            "exportVersion": EXPORT_VERSION,
            "runId": run_id,
            "shareUrl": outcome.share_url,
            "shareId": outcome.share_id,
            "exportDir": str(export_dir.resolve()),
            "archiveName": archive_name,
            "outputRoot": str(Path(config.output_root).resolve()),
            "config": config.public_dict(),
            "selection": selection_spec.to_dict(),
            "view": view_resolved,
            "selectedIds": sorted(sel.selected),
            "excludedIds": sorted(sel.excluded),
            "selectionReasons": sel.reasons,
            "formats": list(formats),
            "startedAt": started_at,
            "phase": "downloading",
            "status": "running",
            "acquisition": outcome.acq.to_public_dict(),
            "rawSha256": outcome.acq.raw_sha256,
            "assets": {},
        }
        _state_write(state_path, state)
        log.write("INFO", f"Output directory: {export_dir}")
        log.write("INFO", f"Selection: selected={sel.selected_count} excluded={sel.excluded_count}; formats={','.join(formats)}")
        if emitter or emit:
            for a in assets:
                if a.asset_id in sel.excluded:
                    em.emit("asset_excluded", assetId=a.asset_id, name=a.original_name, reason=sel.reasons.get(a.asset_id, "excluded_by_user"))
        _apply_selection_statuses(assets, sel, log=log)
        # Reserve paths and download
        allocator = PathAllocator(export_dir)
        dl = Downloader(
            config, outcome.http, share_id=outcome.share_id, share_url=outcome.share_url,
            export_dir=export_dir, allocator=allocator, emitter=em, cancel_event=cancel_event,
            pause_event=pause_event,
        )
        dl.plan_paths(assets, sel.selected)
        state_lock = threading.Lock()

        def _on_update(asset: Asset) -> None:
            with state_lock:
                state.setdefault("assets", {})[asset.asset_id] = _compact_asset_state(asset)
                try:
                    _state_write(state_path, state)
                except Exception:
                    logger.exception("Failed to persist state")
                if asset.status == STATUS_VERIFIED:
                    log.write("INFO", f"verified {asset.asset_id} {asset.original_name or ''} bytes={asset.size_actual} path={asset.storage_path}")
                elif asset.status in (STATUS_UNAVAILABLE, STATUS_FAILED, STATUS_PARTIAL):
                    log.write("WARN", f"{asset.status} {asset.asset_id} {asset.original_name or ''} reason={asset.reason_code}")

        dl.update_callback = _on_update
        cancelled = False
        try:
            dl.download_many(assets, sel.selected)
        except CancelledError:
            cancelled = True
            log.write("WARN", "Download cancelled by user; preserving partial state")
            for a in assets:
                if a.asset_id in sel.selected and a.status in (STATUS_DISCOVERED, STATUS_SELECTED, STATUS_DOWNLOADING, STATUS_RESOLVING, STATUS_PARTIAL):
                    if a.status != STATUS_PARTIAL:
                        a.set_status(STATUS_PARTIAL, reason_code="cancelled", reason="Export cancelled before download completed", retryable=True)
                    state.setdefault("assets", {})[a.asset_id] = _compact_asset_state(a)
        with state_lock:
            for a in assets:
                if a.asset_id in sel.selected:
                    state.setdefault("assets", {})[a.asset_id] = _compact_asset_state(a)
            _state_write(state_path, state)
        # Finalize even for cancelled export to preserve an inspectable partial archive
        final = _finalize_export(
            outcome=outcome, assets=assets, selection=sel, formats=formats, export_dir=export_dir,
            archive_name=archive_name, run_id=run_id, started_at=started_at, emitter=em, log=log, cancelled=cancelled,
            view_resolved=view_resolved,
        )
        # Update state with final info
        with state_lock:
            state["phase"] = "completed" if not cancelled else "cancelled"
            state["status"] = final["status"]
            state["completedAt"] = utc_now_iso()
            state["result"] = {k: final.get(k) for k in ("ok", "status", "resultReasons", "archiveName", "exportDir", "zipPath", "formats", "counts")}
            state["verificationOk"] = final.get("verification", {}).get("ok")
            state["zipOk"] = (final.get("zip") or {}).get("verified")
            _state_write(state_path, state)
        final["statePath"] = str(state_path)
        final["runId"] = run_id
        final["events"] = em.snapshot() if emit else []
        if cancelled:
            final["exitCode"] = EXIT_CANCELLED
            final["ok"] = False
            if emitter:
                em.emit("cancelled", exportDir=str(export_dir), statePath=str(state_path))
        else:
            final["exitCode"] = EXIT_OK if final["status"] == "complete_within_discovered_scope" else EXIT_PARTIAL
            if emitter:
                em.emit("completed", status=final["status"], exportDir=str(export_dir), zipPath=final.get("zipPath"), ok=final["ok"])
        # strip large internal docs from CLI result? Keep them available but caller can decide; we include in dict for API.
        return final
    except ExporterError as exc:
        if export_dir is not None and state_path is not None:
            try:
                state["phase"] = "failed"
                state["status"] = "failed"
                state["error"] = exc.to_dict()
                _state_write(state_path, state)
                log.write("ERROR", f"{exc.code}: {exc.message}")
                log.flush_to(export_dir / "logs" / "export.log")
            except Exception:
                pass
        if emitter:
            em.emit("error", code=exc.code, message=redact_text(exc.message), retryable=exc.retryable)
        raise
    except KeyboardInterrupt:
        if export_dir is not None and state_path is not None:
            try:
                state["phase"] = "cancelled"
                state["status"] = "cancelled"
                _state_write(state_path, state)
                log.write("WARN", "Interrupted by user (KeyboardInterrupt); state preserved")
                log.flush_to(export_dir / "logs" / "export.log")
            except Exception:
                pass
        raise CancelledError("Export interrupted by user")
    finally:
        if outcome is not None:
            try:
                outcome.http.close()
            except Exception:
                pass


def _interactive_choose(outcome: ScanOutcome, config: ExportConfig) -> tuple[SelectionSpec, tuple[str, ...], Optional[str]]:
    io = config.interactive_io
    inp = io if io is not None else sys.stdin
    out = sys.stderr
    locale = config.locale
    assets = sorted(outcome.discovery.assets, key=lambda a: a.asset_id)
    print(t("interactive.header", locale), file=out)
    for a in assets[:200]:
        print(f"  {a.asset_id} | {a.category:9s} | {a.kind:8s} | {a.status:14s} | {a.original_name or ''}", file=out)
    if len(assets) > 200:
        print(f"  ... ({len(assets) - 200} more; use non-interactive flags for full control)", file=out)

    def ask(key: str, **kw: Any) -> str:
        try:
            print(t(key, locale, **kw), end="", file=out, flush=True)
            line = inp.readline()
            return (line or "").strip()
        except Exception:
            return ""

    inc_types = ask("interactive.prompt_types")
    exc_types = ask("interactive.prompt_exclude_types")
    exc_ids = ask("interactive.prompt_exclude_ids")
    fmt_line = ask("interactive.prompt_formats", defaults=",".join(config.formats))
    name = ask("interactive.prompt_name")
    spec = SelectionSpec(
        include_types=tuple(x.strip().lower() for x in inc_types.split(",") if x.strip()),
        exclude_types=tuple(x.strip().lower() for x in exc_types.split(",") if x.strip()),
        exclude_ids=tuple(x.strip() for x in exc_ids.split(",") if x.strip()),
    )
    formats = parse_formats(fmt_line) if fmt_line else config.formats
    return spec, formats, (name or config.archive_name)


def _resume_config_from_state(state: dict[str, Any], config_overrides: Optional[ExportConfig]) -> ExportConfig:
    pub = state.get("config") or {}
    from .config import ExportConfig as EC, parse_formats
    # Build defaults; do not trust redacted proxy/credentials.
    overrides = config_overrides
    kwargs: dict[str, Any] = {}
    if overrides is not None:
        # Use explicit CLI resume overrides where provided; keep state values for the rest.
        kwargs["proxy"] = overrides.proxy
        kwargs["json_output"] = overrides.json_output
        kwargs["locale"] = overrides.locale
        kwargs["log_level"] = overrides.log_level
        kwargs["strict_verify"] = overrides.strict_verify
        kwargs["retry_failed_on_resume"] = overrides.retry_failed_on_resume
        kwargs["concurrency"] = overrides.concurrency
        kwargs["timeout"] = overrides.timeout
        kwargs["api_base"] = overrides.api_base
        kwargs["allow_private_network"] = overrides.allow_private_network
        kwargs["browser_fallback"] = overrides.browser_fallback
        kwargs["pdf_engine"] = overrides.pdf_engine
        kwargs["max_extract_bytes"] = overrides.max_extract_bytes
        kwargs["max_extract_files"] = overrides.max_extract_files
        kwargs["max_extract_depth"] = overrides.max_extract_depth
        kwargs["max_compression_ratio"] = overrides.max_compression_ratio
    formats = tuple(pub.get("formats") or parse_formats(None))
    cfg = ExportConfig(
        output_root=Path(pub.get("output_root") or "exports"),
        archive_name=state.get("archiveName"),
        formats=formats,
        proxy=kwargs.pop("proxy", None),
        timeout=kwargs.pop("timeout", pub.get("timeout", 30.0)),
        connect_timeout=pub.get("connect_timeout", 15.0),
        concurrency=kwargs.pop("concurrency", pub.get("concurrency", 4)),
        retries=pub.get("retries", 3),
        request_delay=pub.get("request_delay", 0.0),
        locale=kwargs.pop("locale", pub.get("locale", "en")),
        json_output=kwargs.pop("json_output", False),
        non_interactive=True,
        log_level=kwargs.pop("log_level", "INFO"),
        extract_contents=pub.get("extract_contents", False),
        ocr_enabled=bool(pub.get("ocr_enabled", False)),
        transcribe_media=bool(pub.get("transcribe_media", False)),
        whisper_model=str(pub.get("whisper_model") or "small"),
        strict_verify=kwargs.pop("strict_verify", pub.get("strict_verify", True)),
        retry_failed_on_resume=kwargs.pop("retry_failed_on_resume", False),
        keep_page_snapshot=pub.get("keep_page_snapshot", True),
        browser_fallback=kwargs.pop("browser_fallback", pub.get("browser_fallback", True)),
        api_base=kwargs.pop("api_base", "https://chatgpt.com"),
        allow_private_network=kwargs.pop("allow_private_network", False),
        pdf_engine=kwargs.pop("pdf_engine", None),
        max_extract_bytes=kwargs.pop("max_extract_bytes", pub.get("max_extract_bytes", 200 * 1024 * 1024)),
        max_extract_files=kwargs.pop("max_extract_files", pub.get("max_extract_files", 5000)),
        max_extract_depth=kwargs.pop("max_extract_depth", pub.get("max_extract_depth", 3)),
        max_compression_ratio=kwargs.pop("max_compression_ratio", pub.get("max_compression_ratio", 100)),
    ).validated()
    return cfg


def resume_export(state_or_dir: str | Path, config_overrides: Optional[ExportConfig] = None, emitter: Optional[EventEmitter] = None, *, pause_event: Optional[threading.Event] = None) -> dict[str, Any]:
    p = Path(state_or_dir)
    state_path = p / ".state" / "state.json" if p.is_dir() else p
    if not state_path.exists():
        raise InvalidInputError(ERR_INVALID_ARGUMENT, f"State file not found: {state_path}")
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise InvalidInputError(ERR_INVALID_ARGUMENT, f"State file is not valid JSON: {state_path}") from exc
    if state.get("schemaVersion") != STATE_SCHEMA:
        raise InvalidInputError(ERR_INVALID_ARGUMENT, f"Unsupported state schema: {state.get('schemaVersion')}")
    if state_path.name == "state.json" and state_path.parent.name == ".state":
        # The archive folder may have been moved/copied; the state file's own location is authoritative.
        export_dir = state_path.parent.parent
    else:
        export_dir = Path(state.get("exportDir") or (state_path.parent.parent))
    if not export_dir.exists():
        raise InvalidInputError(ERR_INVALID_ARGUMENT, f"Export directory recorded in state does not exist: {export_dir}")
    state["exportDir"] = str(export_dir.resolve())
    config = _resume_config_from_state(state, config_overrides)
    share_url = state.get("shareUrl")
    if not share_url:
        raise InvalidInputError(ERR_INVALID_ARGUMENT, "State file has no shareUrl")
    run_id = emitter.run_id if emitter else uuid.uuid4().hex[:16]
    em = emitter or EventEmitter(run_id)
    log = RunLog()
    log.write("INFO", f"Resume started from {state_path} runId={em.run_id}")
    http = HttpClient(config)
    outcome: Optional[ScanOutcome] = None
    try:
        raw_path = export_dir / "raw" / "share-response.json"
        if raw_path.exists() and state.get("rawSha256") and sha256_file(raw_path).lower() == str(state.get("rawSha256")).lower():
            raw_bytes = raw_path.read_bytes()
            raw = json.loads(raw_bytes.decode("utf-8"))
            page_bytes = None
            page_path = export_dir / "raw" / "page.html"
            if page_path.exists():
                page_bytes = page_path.read_bytes()
            share = parse_share_url(share_url)
            acq = AcquiredShare(
                share=share,
                raw=raw,
                raw_bytes=raw_bytes,
                raw_sha256=sha256_bytes(raw_bytes),
                raw_exact_server_bytes=bool((state.get("acquisition") or {}).get("rawExactServerBytes", True)),
                method=str((state.get("acquisition") or {}).get("method") or "resume_raw_snapshot"),
                parser_version=str((state.get("acquisition") or {}).get("parserVersion") or PARSER_VERSION),
                attempts=[],
                page_html=page_bytes,
                page_html_sha256=sha256_bytes(page_bytes) if page_bytes is not None else None,
                warnings=[],
            )
            graph = analyze_graph(acq.raw)
            discovery = discover_assets(acq.raw, graph)
            normalized = build_normalized_conversation(acq, graph, discovery)
            links_doc = build_links_document(acq, graph, discovery)
            warnings: list[dict[str, Any]] = list(acq.warnings) + list(graph.warnings) + list(discovery.warnings)
            outcome = ScanOutcome(config=config, acq=acq, graph=graph, discovery=discovery, normalized=normalized, links_doc=links_doc, warnings=warnings, http=http)
        else:
            outcome = scan_share(share_url, config, emitter=em)
            acq = outcome.acq
            export_dir = export_dir  # keep existing dir
        assets = outcome.discovery.assets
        # Reapply state outcomes.
        prev = state.get("assets") or {}
        for a in assets:
            st = prev.get(a.asset_id)
            if not isinstance(st, dict):
                continue
            if _restore_asset_from_state(a, st, export_dir):
                continue
            status = st.get("status")
            if status == STATUS_EXCLUDED:
                a.set_status(STATUS_EXCLUDED, reason_code="excluded_by_user", reason=st.get("reason") or "excluded_by_user", retryable=False)
            elif status == STATUS_REFERENCE_ONLY:
                a.set_status(STATUS_REFERENCE_ONLY, reason_code=a.reason_code or "sandbox_path_without_file_id", reason=a.reason, retryable=False)
            elif status == STATUS_UNAVAILABLE:
                retryable = bool(st.get("retryable"))
                if retryable and config.retry_failed_on_resume:
                    a.set_status(STATUS_SELECTED, reason_code=None, reason=None, retryable=None)
                else:
                    a.set_status(STATUS_UNAVAILABLE, reason_code=st.get("reasonCode"), reason=st.get("reason"), retryable=retryable)
            elif status in (STATUS_FAILED, STATUS_PARTIAL, STATUS_SELECTED, STATUS_DOWNLOADING, STATUS_RESOLVING, STATUS_DISCOVERED):
                # retry failed/partial/incomplete on resume
                a.set_status(STATUS_SELECTED, reason_code=None, reason=None, retryable=None)
                # restore partial download metadata for progress/info
                if st.get("download"):
                    a.download = dict(st.get("download") or {})
        # Selection: state lists; apply selection spec to any new assets if raw changed.
        spec = SelectionSpec(
            include_types=tuple((state.get("selection") or {}).get("includeTypes") or ()),
            exclude_types=tuple((state.get("selection") or {}).get("excludeTypes") or ()),
            include_ids=tuple((state.get("selection") or {}).get("includeIds") or ()),
            exclude_ids=tuple((state.get("selection") or {}).get("excludeIds") or ()),
        )
        sel = apply_selection(assets, spec)
        # Preserve explicit excludedIds from state even if spec differs.
        state_excluded = set(state.get("excludedIds") or [])
        state_selected = set(state.get("selectedIds") or [])
        if state_excluded or state_selected:
            for a in assets:
                if a.asset_id in state_excluded:
                    sel.excluded.add(a.asset_id)
                    sel.selected.discard(a.asset_id)
                    sel.reasons.setdefault(a.asset_id, (state.get("selectionReasons") or {}).get(a.asset_id, "excluded_by_user"))
                elif a.asset_id in state_selected and a.asset_id not in sel.excluded:
                    sel.selected.add(a.asset_id)
        # For assets already verified from state, ensure selected set keeps them selected & verified.
        for a in assets:
            if a.asset_id in sel.selected and a.status == STATUS_VERIFIED:
                continue
            if a.asset_id in sel.excluded and a.status != STATUS_VERIFIED:
                if a.status != STATUS_EXCLUDED:
                    a.set_status(STATUS_EXCLUDED, reason_code="excluded_by_user", reason=sel.reasons.get(a.asset_id, "excluded_by_user"), retryable=False)
            elif a.asset_id in sel.selected and a.status not in (STATUS_UNAVAILABLE, STATUS_REFERENCE_ONLY, STATUS_VERIFIED, STATUS_EXCLUDED):
                a.set_status(STATUS_SELECTED, reason_code=None, reason=None, retryable=None)
        formats = tuple(state.get("formats") or config.formats)
        archive_name = state.get("archiveName") or export_dir.name
        view_spec = ViewSpec.from_dict(state.get("view") if isinstance(state.get("view"), dict) else None)
        view_resolved = resolve_view(outcome.normalized.get("nodes") or {}, view_spec)
        started_at = state.get("startedAt") or utc_now_iso()
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state["phase"] = "downloading"
        state["status"] = "running"
        state["resumedAt"] = utc_now_iso()
        _state_write(state_path, state)
        allocator = PathAllocator(export_dir)
        # Reserve existing verified storage paths first.
        for a in assets:
            if a.status == STATUS_VERIFIED and a.storage_path:
                allocator.reserve_existing(a.storage_path)
        dl = Downloader(config, http, share_id=outcome.share_id, share_url=outcome.share_url, export_dir=export_dir, allocator=allocator, emitter=em, pause_event=pause_event)
        dl.plan_paths(assets, sel.selected)
        state_lock = threading.Lock()

        def _on_update(asset: Asset) -> None:
            with state_lock:
                state.setdefault("assets", {})[asset.asset_id] = _compact_asset_state(asset)
                try:
                    _state_write(state_path, state)
                except Exception:
                    logger.exception("Failed to persist state during resume")

        dl.update_callback = _on_update
        cancelled = False
        try:
            dl.download_many(assets, sel.selected)
        except CancelledError:
            cancelled = True
            for a in assets:
                if a.asset_id in sel.selected and a.status in (STATUS_SELECTED, STATUS_DISCOVERED, STATUS_DOWNLOADING, STATUS_RESOLVING, STATUS_PARTIAL):
                    if a.status != STATUS_PARTIAL:
                        a.set_status(STATUS_PARTIAL, reason_code="cancelled", reason="Export cancelled before download completed", retryable=True)
                    state.setdefault("assets", {})[a.asset_id] = _compact_asset_state(a)
        with state_lock:
            for a in assets:
                if a.asset_id in sel.selected:
                    state.setdefault("assets", {})[a.asset_id] = _compact_asset_state(a)
            _state_write(state_path, state)
        final = _finalize_export(
            outcome=outcome, assets=assets, selection=sel, formats=formats, export_dir=export_dir,
            archive_name=archive_name, run_id=em.run_id, started_at=started_at, emitter=em, log=log, cancelled=cancelled,
            view_resolved=view_resolved,
        )
        with state_lock:
            state["phase"] = "completed" if not cancelled else "cancelled"
            state["status"] = final["status"]
            state["completedAt"] = utc_now_iso()
            state["result"] = {k: final.get(k) for k in ("ok", "status", "resultReasons", "archiveName", "exportDir", "zipPath", "formats", "counts")}
            state["verificationOk"] = final.get("verification", {}).get("ok")
            state["zipOk"] = (final.get("zip") or {}).get("verified")
            _state_write(state_path, state)
        final["statePath"] = str(state_path)
        final["runId"] = em.run_id
        final["events"] = em.snapshot()
        final["resumed"] = True
        if cancelled:
            final["exitCode"] = EXIT_CANCELLED
            final["ok"] = False
            em.emit("cancelled", exportDir=str(export_dir), statePath=str(state_path))
        else:
            final["exitCode"] = EXIT_OK if final["status"] == "complete_within_discovered_scope" else EXIT_PARTIAL
            em.emit("completed", status=final["status"], exportDir=str(export_dir), zipPath=final.get("zipPath"), ok=final["ok"])
        return final
    finally:
        try:
            http.close()
        except Exception:
            pass


def batch_export(input_path: str | Path, config: ExportConfig, selection: Optional[SelectionSpec] = None, *, emitter: Optional[EventEmitter] = None, cancel_event: Optional[threading.Event] = None, view: Optional[ViewSpec] = None) -> dict[str, Any]:
    config = config.validated()
    p = Path(input_path)
    if not p.exists():
        raise InvalidInputError(ERR_INVALID_ARGUMENT, f"Batch input file not found: {p}")
    try:
        lines = p.read_text(encoding="utf-8-sig").splitlines()
    except Exception as exc:
        raise InvalidInputError(ERR_INVALID_ARGUMENT, f"Cannot read batch input file: {p}") from exc
    run_id = emitter.run_id if emitter else uuid.uuid4().hex[:16]
    em = emitter or EventEmitter(run_id)
    items: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    valid_entries: list[tuple[int, str, str, str]] = []  # (lineNo, raw, shareId, canonicalUrl)
    for idx, raw_line in enumerate(lines, 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            ref = parse_share_url(line)
        except ExporterError as exc:
            items.append({"line": idx, "input": redact_url(line)[:200], "status": "invalid", "errorCode": exc.code, "error": exc.message, "exitCode": EXIT_INVALID})
            continue
        if ref.canonical_url in seen:
            items.append({"line": idx, "input": ref.canonical_url, "shareId": ref.share_id, "status": "skipped_duplicate", "duplicateOfLine": seen[ref.canonical_url], "exitCode": EXIT_OK})
            continue
        seen[ref.canonical_url] = idx
        valid_entries.append((idx, line, ref.share_id, ref.canonical_url))
    if em:
        em.emit("scan_started", batch=True, inputLines=len(lines), validItems=len(valid_entries))
    complete = partial = failed = invalid = duplicates = 0
    # For batch, per-item auto naming; ignore config.archive_name to avoid collisions.
    per_config = replace(config, archive_name=None)
    for counter, (line_no, raw, share_id, canonical) in enumerate(valid_entries, 1):
        if cancel_event is not None and cancel_event.is_set():
            items.append({"line": line_no, "input": canonical, "shareId": share_id, "status": "cancelled", "exitCode": EXIT_CANCELLED})
            break
        if em:
            em.emit("batch_item_started", index=counter, total=len(valid_entries), shareId=share_id)
        try:
            res = export_share(canonical, per_config, selection=selection, interactive=False, emitter=None, cancel_event=cancel_event, emit=False, view=view)
            st = res.get("status")
            exit_code = res.get("exitCode", EXIT_PARTIAL)
            items.append({
                "line": line_no,
                "input": canonical,
                "shareId": share_id,
                "status": st,
                "resultStatus": st,
                "exitCode": exit_code,
                "archiveName": res.get("archiveName"),
                "exportDir": res.get("exportDir"),
                "zipPath": res.get("zipPath"),
                "counts": res.get("counts"),
                "resultReasons": res.get("resultReasons"),
                "verificationOk": (res.get("verification") or {}).get("ok"),
                "zipVerificationOk": (res.get("zipVerification") or {}).get("ok"),
            })
            if st == "complete_within_discovered_scope" and not res.get("cancelled"):
                complete += 1
            elif res.get("cancelled"):
                partial += 1
            else:
                partial += 1
        except CancelledError:
            items.append({"line": line_no, "input": canonical, "shareId": share_id, "status": "cancelled", "exitCode": EXIT_CANCELLED})
            partial += 1
            break
        except ExporterError as exc:
            failed += 1
            items.append({"line": line_no, "input": canonical, "shareId": share_id, "status": "failed", "exitCode": exc.exit_code, "errorCode": exc.code, "error": redact_text(exc.message)})
        except Exception as exc:
            failed += 1
            items.append({"line": line_no, "input": canonical, "shareId": share_id, "status": "failed", "exitCode": EXIT_FATAL, "errorCode": "internal_error", "error": f"{type(exc).__name__}: {exc}"})
        if em:
            em.emit("batch_item_completed", index=counter, total=len(valid_entries), shareId=share_id, status=items[-1].get("status"))
    invalid = sum(1 for it in items if it.get("status") == "invalid")
    duplicates = sum(1 for it in items if it.get("status") == "skipped_duplicate")
    cancelled_any = any(it.get("status") == "cancelled" for it in items) or (cancel_event is not None and cancel_event.is_set())
    processed = complete + partial + failed
    if cancelled_any:
        overall_exit = EXIT_CANCELLED
    elif processed == 0 and invalid > 0 and duplicates == 0:
        overall_exit = EXIT_INVALID
    elif processed == 0 and not items:
        overall_exit = EXIT_INVALID
    elif complete == processed and invalid == 0 and duplicates == 0 and processed > 0:
        overall_exit = EXIT_OK
    elif failed == processed and partial == 0 and complete == 0 and processed > 0:
        overall_exit = EXIT_FATAL
    else:
        overall_exit = EXIT_PARTIAL if (partial or complete or failed or invalid) else EXIT_OK
    result = {
        "ok": overall_exit == EXIT_OK,
        "status": "complete" if overall_exit == EXIT_OK else ("cancelled" if overall_exit == EXIT_CANCELLED else "partial" if overall_exit == EXIT_PARTIAL else "failed"),
        "exitCode": overall_exit,
        "summary": {"total": len(items), "complete": complete, "partialOrUnavailable": partial, "failed": failed, "invalid": invalid, "skippedDuplicate": duplicates},
        "items": items,
        "input": str(p),
    }
    if em:
        em.emit("completed", status=result["status"], summary=result["summary"], ok=result["ok"])
    return result


def result_for_cli(result: dict[str, Any]) -> dict[str, Any]:
    """Remove very large internal documents from CLI JSON output while keeping all key facts."""
    if not isinstance(result, dict):
        return result
    out = {k: v for k, v in result.items() if k not in ("normalized", "linksDoc", "manifest", "report", "events")}
    if "report" in result and isinstance(result["report"], dict):
        # include compact report summary only
        rep = result["report"]
        out["reportSummary"] = {
            "resultStatus": rep.get("resultStatus"),
            "resultReasons": rep.get("resultReasons"),
            "counts": rep.get("counts"),
            "coverage": rep.get("coverage"),
            "conversation": rep.get("conversation"),
            "formats": rep.get("formats"),
            "limitations": rep.get("limitations"),
            "failingSelectedAssets": rep.get("failingSelectedAssets"),
        }
    if "events" in result:
        out["eventCount"] = len(result.get("events") or [])
    return out
