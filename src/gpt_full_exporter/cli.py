"""Command-line interface for GPT-Full-Exporter."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Optional

from . import __version__
from .config import (
    DEFAULT_FORMATS,
    ExportConfig,
    SUPPORTED_FORMATS,
    parse_csv,
    parse_formats,
    redact_proxy,
)
from .errors import (
    ERR_INVALID_ARGUMENT,
    EXIT_CANCELLED,
    EXIT_FATAL,
    EXIT_INVALID,
    EXIT_OK,
    EXIT_PARTIAL,
    CancelledError,
    ConfigError,
    ExporterError,
    InvalidInputError,
    SourceUnavailableError,
)
from .events import EventEmitter
from .i18n import SUPPORTED_LOCALES, t
from .pipeline import (
    batch_export,
    export_share,
    result_for_cli,
    resume_export,
    scan_share,
    scan_to_json,
)
from .selection import SelectionSpec, ViewSpec
from .verification import verify_archive


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> None:  # type: ignore[override]
        raise ConfigError(ERR_INVALID_ARGUMENT, message)


def _add_network_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--proxy", default=None, help="SOCKS5 proxy only: socks5://IP:PORT, socks5h://IP:PORT or IP:PORT (default: direct). HTTP/HTTPS proxies are planned for later.")
    p.add_argument("--timeout", type=float, default=30.0, help="Per-request read timeout in seconds (default: 30)")
    p.add_argument("--connect-timeout", type=float, default=15.0, help="Connect timeout in seconds (default: 15)")
    p.add_argument("--retries", type=int, default=3, help="Max retries for transient errors (default: 3)")
    p.add_argument("--request-delay", type=float, default=0.0, help="Minimum delay between provider API requests in seconds (default: 0)")
    p.add_argument("--no-browser-fallback", action="store_true", help="Disable optional Playwright browser fallback acquisition")
    p.add_argument("--browser-fallback-only", action="store_true", help="Diagnostic: skip structured API and HTML state and acquire via the isolated browser fallback (requires Playwright)")


def _add_selection_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--include-type", action="append", default=[], help="Include only these asset types/categories (comma-separated, repeatable). Example: image,video or uploaded,generated")
    p.add_argument("--exclude-type", action="append", default=[], help="Exclude these asset types/categories (comma-separated, repeatable)")
    p.add_argument("--include-id", action="append", default=[], help="Include only these asset ids/source ids/names (comma-separated, repeatable)")
    p.add_argument("--exclude-id", action="append", default=[], help="Exclude these asset ids/source ids/names (comma-separated, repeatable)")
    p.add_argument("--include-node", "--include-message", "--include-branch", dest="include_nodes", action="append", default=[], help="Render-only: include the root-to-node path(s) for these node id(s) (comma-separated, repeatable). Raw/normalized JSON, manifest and files stay complete.")
    p.add_argument("--exclude-node", "--exclude-message", "--exclude-branch", dest="exclude_nodes", action="append", default=[], help="Render-only: exclude these node id(s) and their descendants from views (comma-separated, repeatable). Raw/normalized JSON, manifest and files stay complete.")


def _add_extract_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--extract-contents", action="store_true", help="Optional derived extraction (safe ZIP/7z/RAR inspection, PDF/DOCX/text) under extracted/; originals untouched")
    p.add_argument("--ocr", action="store_true", help="With extraction: OCR verified image assets using local Tesseract (implies --extract-contents). No external OCR service.")
    p.add_argument("--transcribe-media", action="store_true", help="With extraction: transcribe verified audio/video using local cached faster-whisper model (implies --extract-contents). No cloud service.")
    p.add_argument("--whisper-model", default="small", help="Local faster-whisper model name/path for --transcribe-media (default: small; must be cached locally)")


def _add_common_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--locale", choices=list(SUPPORTED_LOCALES), default="en", help="CLI message language (en or fa; default: en)")
    p.add_argument("--json", action="store_true", help="Write machine-readable JSON to stdout; logs/progress go to stderr")
    p.add_argument("--log-level", default="INFO", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="Log level (default: INFO)")
    p.add_argument("--max-extract-bytes", type=int, default=200 * 1024 * 1024, help=argparse.SUPPRESS)
    p.add_argument("--max-extract-files", type=int, default=5000, help=argparse.SUPPRESS)


def _collect_selection(args: argparse.Namespace) -> SelectionSpec:
    def gather(vals: list[str]) -> tuple[str, ...]:
        out: list[str] = []
        for v in vals or []:
            for x in str(v).split(","):
                x = x.strip()
                if x and x not in out:
                    out.append(x)
        return tuple(out)
    return SelectionSpec(
        include_types=gather(getattr(args, "include_type", [])),
        exclude_types=gather(getattr(args, "exclude_type", [])),
        include_ids=gather(getattr(args, "include_id", [])),
        exclude_ids=gather(getattr(args, "exclude_id", [])),
    )


def _collect_view_spec(args: argparse.Namespace) -> ViewSpec:
    def gather(vals: list[str]) -> tuple[str, ...]:
        out: list[str] = []
        for v in vals or []:
            for x in str(v).split(","):
                x = x.strip()
                if x and x not in out:
                    out.append(x)
        return tuple(out)
    return ViewSpec(
        include_nodes=gather(getattr(args, "include_nodes", [])),
        exclude_nodes=gather(getattr(args, "exclude_nodes", [])),
    )


def _config_from_args(args: argparse.Namespace, *, for_export: bool = False) -> ExportConfig:
    formats = parse_formats(args.formats) if getattr(args, "formats", None) else DEFAULT_FORMATS
    if not for_export and getattr(args, "formats", None) is None:
        formats = DEFAULT_FORMATS
    kwargs: dict[str, Any] = {
        "output_root": Path(getattr(args, "output", "./exports") or "./exports"),
        "archive_name": getattr(args, "name", None),
        "formats": formats,
        "proxy": getattr(args, "proxy", None),
        "timeout": getattr(args, "timeout", 30.0),
        "connect_timeout": getattr(args, "connect_timeout", 15.0),
        "concurrency": getattr(args, "concurrency", 4),
        "retries": getattr(args, "retries", 3),
        "request_delay": getattr(args, "request_delay", 0.0),
        "locale": getattr(args, "locale", "en"),
        "json_output": bool(getattr(args, "json", False)),
        "non_interactive": not bool(getattr(args, "interactive", False)),
        "log_level": getattr(args, "log_level", "INFO"),
        "extract_contents": bool(getattr(args, "extract_contents", False) or getattr(args, "ocr", False) or getattr(args, "transcribe_media", False)),
        "ocr_enabled": bool(getattr(args, "ocr", False)),
        "transcribe_media": bool(getattr(args, "transcribe_media", False)),
        "whisper_model": getattr(args, "whisper_model", None) or "small",
        "strict_verify": bool(getattr(args, "strict_verify", True)),
        "retry_failed_on_resume": bool(getattr(args, "retry_failed", False)),
        "browser_fallback": not bool(getattr(args, "no_browser_fallback", False)),
        "force_browser_fallback": bool(getattr(args, "browser_fallback_only", False)),
        "pdf_engine": getattr(args, "pdf_engine", None),
        "max_extract_bytes": getattr(args, "max_extract_bytes", 200 * 1024 * 1024),
        "max_extract_files": getattr(args, "max_extract_files", 5000),
    }
    return ExportConfig(**kwargs).validated()


def build_parser() -> argparse.ArgumentParser:
    p = _Parser(
        prog="gpt-full-exporter",
        description="GPT-Full-Exporter: local-first archival exporter for public ChatGPT Share conversations.",
        epilog=(
            "Examples:\n"
            "  gpt-full-exporter scan https://chatgpt.com/share/<id> --json\n"
            "  gpt-full-exporter export https://chatgpt.com/share/<id> --output ./exports\n"
            "  gpt-full-exporter export https://chatgpt.com/share/<id> --name my-archive --formats json,md,html,txt,zip,pdf\n"
            "  gpt-full-exporter export https://chatgpt.com/share/<id> --include-type image,video --exclude-id asset-0003\n"
            "  gpt-full-exporter batch --input ./authorized-share-links.txt --output ./exports\n"
            "  gpt-full-exporter resume ./exports/<archive>/.state/state.json\n"
            "  gpt-full-exporter verify ./exports/<archive>\n"
            "  gpt-full-exporter verify ./exports/<archive>.zip\n\n"
            "Exit codes: 0 complete within discovered scope; 2 partial/unavailable/coverage limitation; "
            "1 fatal error; 3 invalid arguments/input; 130 cancelled by user (state preserved).\n"
            "Only public Share links you are authorized to archive are accepted. No telemetry, no cloud uploads."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--version", action="version", version=f"gpt-full-exporter {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    # scan
    sp = sub.add_parser("scan", help="Inspect a public Share and print the discovered inventory (no asset bodies downloaded)")
    sp.add_argument("share_url")
    sp.add_argument("--save", default=None, help="Also save the scan JSON to this path")
    _add_network_options(sp)
    _add_common_options(sp)

    # export
    ep = sub.add_parser("export", help="Scan, download, verify and package one or more Share links")
    ep.add_argument("share_urls", nargs="+", metavar="share_url")
    ep.add_argument("--output", "-o", default="./exports", help="Output root directory (default: ./exports)")
    ep.add_argument("--name", default=None, help="Archive name (default: sanitized conversation title or share id)")
    ep.add_argument("--formats", default=",".join(DEFAULT_FORMATS), help="Comma-separated formats: " + ",".join(SUPPORTED_FORMATS) + " (default: " + ",".join(DEFAULT_FORMATS) + ")")
    ep.add_argument("--interactive", "-i", action="store_true", help="Prompt for asset selection, formats and archive name (requires a TTY)")
    _add_extract_options(ep)
    ep.add_argument("--pdf-engine", default=None, help="Optional Playwright browser channel for PDF rendering (msedge/chrome/chromium)")
    ep.add_argument("--strict-verify", action=argparse.BooleanOptionalAction, default=True, help="Strict verification (default: on)")
    ep.add_argument("--retry-failed", action="store_true", help="When resuming, also retry retryable unavailable items")
    ep.add_argument("--concurrency", type=int, default=4, help="Parallel asset downloads (1-16, default: 4)")
    _add_selection_options(ep)
    _add_network_options(ep)
    _add_common_options(ep)

    # batch
    bp = sub.add_parser("batch", help="Export each valid unique Share URL from a UTF-8 list file independently")
    bp.add_argument("--input", "-i", required=True, help="Text file with one Share URL per line (blank lines and # comments ignored)")
    bp.add_argument("--output", "-o", default="./exports", help="Output root directory (default: ./exports)")
    bp.add_argument("--formats", default=",".join(DEFAULT_FORMATS), help="Comma-separated formats (default: " + ",".join(DEFAULT_FORMATS) + ")")
    _add_extract_options(bp)
    bp.add_argument("--pdf-engine", default=None, help="Optional PDF browser channel")
    bp.add_argument("--strict-verify", action=argparse.BooleanOptionalAction, default=True, help="Strict verification (default: on)")
    bp.add_argument("--retry-failed", action="store_true", help="Reserved for parity; not used by batch")
    bp.add_argument("--concurrency", type=int, default=4, help="Parallel asset downloads per item (1-16, default: 4)")
    _add_selection_options(bp)
    _add_network_options(bp)
    _add_common_options(bp)

    # resume
    rp = sub.add_parser("resume", help="Resume an interrupted or partial export from its state.json / export directory")
    rp.add_argument("state", help="Path to .state/state.json or the export directory")
    rp.add_argument("--retry-failed", action="store_true", help="Also retry retryable unavailable items")
    rp.add_argument("--concurrency", type=int, default=None, help="Override download concurrency (1-16)")
    rp.add_argument("--timeout", type=float, default=None, help="Override per-request timeout seconds")
    rp.add_argument("--strict-verify", action=argparse.BooleanOptionalAction, default=None, help="Override strict verification")
    rp.add_argument("--proxy", default=None, help="SOCKS5 proxy only: socks5://IP:PORT, socks5h://IP:PORT or IP:PORT (state never stores proxy credentials)")
    _add_common_options(rp)

    # verify
    vp = sub.add_parser("verify", help="Independently verify an export folder or ZIP (checksums, manifest, local links, HTML safety, ZIP)")
    vp.add_argument("target")
    vp.add_argument("--strict", action="store_true", help="Strict verification mode")
    vp.add_argument("--locale", choices=list(SUPPORTED_LOCALES), default="en")
    vp.add_argument("--json", action="store_true", help="Write verification JSON to stdout")

    # gui
    gp = sub.add_parser("gui", help="Launch the Phase 2 desktop GUI (Tkinter; thin layer over Core API)")
    gp.add_argument("--output", "-o", default="exports", help="Initial output folder (default: ./exports)")
    gp.add_argument("--locale", choices=list(SUPPORTED_LOCALES), default="en", help="GUI language (en or fa)")
    gp.add_argument("links", nargs="*", metavar="share_url", help="Optional initial Share URL(s) to prefill")

    return p


def _setup_logging(level: str) -> None:
    root = logging.getLogger("gpt_full_exporter")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    if not root.handlers:
        h = logging.StreamHandler(sys.stderr)
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%H:%M:%S"))
        root.addHandler(h)
        root.propagate = False


def _print_event(event: dict[str, Any], locale: str, json_mode: bool) -> None:
    typ = event.get("type")
    p = event.get("payload") or {}
    if typ == "asset_verified":
        print(t("export.asset_verified", locale, asset_id=p.get("assetId"), name=p.get("name") or "", bytes=p.get("bytes")), file=sys.stderr)
    elif typ == "asset_unavailable":
        print(t("export.asset_unavailable", locale, asset_id=p.get("assetId"), name=p.get("name") or "", reason=p.get("reasonCode")), file=sys.stderr)
    elif typ == "asset_failed":
        print(t("export.asset_failed", locale, asset_id=p.get("assetId"), name=p.get("name") or "", reason=p.get("reasonCode")), file=sys.stderr)
    elif typ == "asset_excluded":
        print(t("export.asset_excluded", locale, asset_id=p.get("assetId"), name=p.get("name") or "", reason=p.get("reason") or "excluded"), file=sys.stderr)
    elif typ == "warning":
        print(f"warning: {p.get('code')}: {p.get('message')}", file=sys.stderr)


def _emit_json(obj: Any) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")
    sys.stdout.flush()


def _human_scan(res: dict[str, Any], locale: str) -> None:
    src = res.get("source", {})
    c = res.get("conversationCounts", {})
    print(f"Source: {src.get('shareUrl')} — {src.get('title')}")
    print(f"Acquisition: {res.get('acquisition', {}).get('method')} — raw {res.get('acquisition', {}).get('rawBytes')} bytes sha256 {res.get('acquisition', {}).get('rawSha256')}")
    print(f"Nodes: {c.get('totalNodes')} total / {c.get('currentPathNodes')} on current path / {c.get('branchCount')} branch(es)")
    d = res.get("discovery", {})
    print(f"Assets: {d.get('assets')} (uploaded/generated files: {d.get('fileAssets')}, web media: {d.get('webMediaAssets')}, inline: {d.get('inlineAssets')}, reference_only: {d.get('referenceOnlyAssets')})")
    print("Inventory:")
    for a in res.get("assets", []):
        print(f"  {a.get('assetId')} | {a.get('category'):9s} | {a.get('kind'):8s} | {a.get('status'):14s} | {a.get('variantRole') or '':13s} | {a.get('originalName') or ''}")
    if res.get("warnings"):
        print(f"Warnings: {len(res.get('warnings') or [])}")


def _human_export(res: dict[str, Any], locale: str) -> None:
    status = res.get("status")
    print(t("export.completed", locale, status=t(f"export.status.{status}", locale), archive=res.get("exportDir")))
    counts = res.get("counts") or {}
    print(t("export.summary", locale, verified=counts.get("assetsVerified", 0), selected=counts.get("assetsSelected", 0), unavailable=counts.get("assetsUnavailable", 0), failed=counts.get("assetsFailed", 0), excluded=counts.get("assetsExcludedByUser", 0)))
    if res.get("resultReasons"):
        print("Reasons: " + ", ".join(res.get("resultReasons") or []))
    if res.get("zipPath"):
        z = res.get("zip") or {}
        print(t("export.zip_created", locale, path=res.get("zipPath"), bytes=z.get("bytes")))
    ver = res.get("verification") or {}
    print(t("verify.ok" if ver.get("ok") else "verify.failed", locale, target=res.get("exportDir"), errors=len(ver.get("errors") or [])))
    print(f"Manifest: {res.get('manifestPath')}")
    print(f"Report: {res.get('reportPath')}")
    if res.get("statePath"):
        print(f"State: {res.get('statePath')} (resume with: gpt-full-exporter resume \"{res.get('statePath')}\")")


def _human_verify(result: dict[str, Any], locale: str) -> None:
    target = result.get("target")
    if result.get("ok"):
        print(t("verify.ok", locale, target=target))
    else:
        print(t("verify.failed", locale, target=target, errors=len(result.get("errors") or [])))
    for e in (result.get("errors") or [])[:30]:
        print(f"  - {e.get('code')}: {e.get('message')}" + (f" [{e.get('path')}]" if e.get("path") else ""))
    if len(result.get("errors") or []) > 30:
        print(f"  ... {len(result.get('errors') or []) - 30} more error(s); use --json for the full list")
    st = result.get("stats") or {}
    print(f"Checked: files={st.get('filesChecked')}, assets={st.get('assetsChecked')} (verified={st.get('assetsVerified')}), checksums={st.get('checksumsChecked')}, localLinks={st.get('localLinksChecked')}")


def main(argv: Optional[list[str]] = None) -> int:
    # Windows redirected pipes/consoles may default to a legacy code page that cannot encode Persian text.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except Exception:
            pass
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except ConfigError as exc:
        print(f"error[{exc.code}]: {exc.message}", file=sys.stderr)
        return EXIT_INVALID
    except SystemExit as exc:  # --help/--version
        return int(exc.code) if isinstance(exc.code, int) else 0
    locale = getattr(args, "locale", "en") or "en"
    json_mode = bool(getattr(args, "json", False))
    try:
        _setup_logging(getattr(args, "log_level", "INFO"))
        if args.command == "gui":
            from .gui import main as gui_main
            return int(gui_main(list(getattr(args, "links", []) or []), initial_output=getattr(args, "output", "exports"), locale=getattr(args, "locale", "en")))
        if args.command == "scan":
            cfg = _config_from_args(args, for_export=False)
            outcome = scan_share(args.share_url, cfg)
            try:
                res = scan_to_json(outcome, locale=locale)
            finally:
                outcome.http.close()
            if args.save:
                Path(args.save).parent.mkdir(parents=True, exist_ok=True)
                Path(args.save).write_text(json.dumps(res, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            if json_mode:
                _emit_json(res)
            else:
                _human_scan(res, locale)
            return EXIT_OK
        if args.command == "export":
            if args.interactive and not sys.stdin.isatty():
                raise ConfigError(ERR_INVALID_ARGUMENT, "--interactive requires a TTY; use flags in non-interactive environments")
            cfg = _config_from_args(args, for_export=True)
            selection = _collect_selection(args)
            view_spec = _collect_view_spec(args)
            if len(args.share_urls) == 1:
                run_id = __import__("uuid").uuid4().hex[:16]
                if json_mode:
                    emitter = EventEmitter(run_id)
                else:
                    emitter = EventEmitter(run_id, callback=lambda ev: _print_event(ev, locale, json_mode))
                res = export_share(args.share_urls[0], cfg, selection=selection, interactive=bool(args.interactive), emitter=emitter, view=view_spec)
                if json_mode:
                    _emit_json(result_for_cli(res))
                else:
                    _human_export(res, locale)
                return int(res.get("exitCode", EXIT_PARTIAL))
            # Multiple URLs: process independently like a batch (auto archive names).
            from dataclasses import replace
            per_cfg = replace(cfg, archive_name=None)
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as tf:
                tf.write("\n".join(args.share_urls) + "\n")
                tmp_name = tf.name
            try:
                batch_res = batch_export(tmp_name, per_cfg, selection=selection, view=view_spec)
            finally:
                try:
                    os.unlink(tmp_name)
                except Exception:
                    pass
            if json_mode:
                _emit_json(batch_res)
            else:
                print(f"Batch: {batch_res.get('summary')}")
                for it in batch_res.get("items") or []:
                    print(f"  line {it.get('line')}: {it.get('status')} -> {it.get('exportDir') or it.get('error') or ''}")
            return int(batch_res.get("exitCode", EXIT_PARTIAL))
        if args.command == "batch":
            cfg = _config_from_args(args, for_export=True)
            selection = _collect_selection(args)
            view_spec = _collect_view_spec(args)
            res = batch_export(args.input, cfg, selection=selection, view=view_spec)
            if json_mode:
                _emit_json(res)
            else:
                s = res.get("summary") or {}
                print(t("batch.done", locale, complete=s.get("complete", 0), partial=s.get("partialOrUnavailable", 0), failed=s.get("failed", 0), invalid=s.get("invalid", 0)))
                for it in res.get("items") or []:
                    print(f"  line {it.get('line')}: {it.get('status')} -> {it.get('exportDir') or it.get('error') or it.get('input')}")
            return int(res.get("exitCode", EXIT_PARTIAL))
        if args.command == "resume":
            overrides = ExportConfig(
                proxy=args.proxy,
                locale=args.locale,
                json_output=json_mode,
                strict_verify=True if args.strict_verify is None else bool(args.strict_verify),
                retry_failed_on_resume=bool(args.retry_failed),
                concurrency=args.concurrency if args.concurrency is not None else 4,
                timeout=args.timeout if args.timeout is not None else 30.0,
                log_level=args.log_level,
            ).validated()
            run_id = __import__("uuid").uuid4().hex[:16]
            emitter = EventEmitter(run_id, callback=None if json_mode else (lambda ev: _print_event(ev, locale, json_mode)))
            res = resume_export(args.state, config_overrides=overrides, emitter=emitter)
            if json_mode:
                _emit_json(result_for_cli(res))
            else:
                _human_export(res, locale)
            return int(res.get("exitCode", EXIT_PARTIAL))
        if args.command == "verify":
            res = verify_archive(args.target, strict=bool(args.strict))
            if json_mode:
                _emit_json(res)
            else:
                _human_verify(res, locale)
            return 0 if res.get("ok") else EXIT_PARTIAL
        raise ConfigError(ERR_INVALID_ARGUMENT, f"Unknown command: {args.command}")
    except CancelledError as exc:
        print(t("cancelled", locale), file=sys.stderr)
        if json_mode:
            _emit_json({"ok": False, "status": "cancelled", "exitCode": EXIT_CANCELLED, "error": {"code": "cancelled", "message": exc.message}})
        return EXIT_CANCELLED
    except KeyboardInterrupt:
        print(t("cancelled", locale), file=sys.stderr)
        if json_mode:
            _emit_json({"ok": False, "status": "cancelled", "exitCode": EXIT_CANCELLED, "error": {"code": "cancelled", "message": "KeyboardInterrupt"}})
        return EXIT_CANCELLED
    except (ConfigError, InvalidInputError) as exc:
        print(f"error[{exc.code}]: {exc.message}", file=sys.stderr)
        if json_mode:
            _emit_json({"ok": False, "exitCode": EXIT_INVALID, "error": exc.to_dict()})
        return EXIT_INVALID
    except ExporterError as exc:
        print(f"error[{exc.code}]: {exc.message}", file=sys.stderr)
        if json_mode:
            _emit_json({"ok": False, "exitCode": exc.exit_code, "error": exc.to_dict()})
        return int(exc.exit_code)
    except Exception as exc:  # pragma: no cover - defensive top-level
        print(f"fatal[{type(exc).__name__}]: {exc}", file=sys.stderr)
        if getattr(args, "log_level", "") == "DEBUG":
            import traceback
            traceback.print_exc()
        if json_mode:
            _emit_json({"ok": False, "exitCode": EXIT_FATAL, "error": {"code": "internal_error", "message": f"{type(exc).__name__}: {exc}"}})
        return EXIT_FATAL


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
