#!/usr/bin/env python3
"""Build the private machine-readable + Markdown comparison report.

Inputs are outputs of the real exporter and the independent audit tool:
  --links        private file with one public Share URL per line
  --export-root  directory containing final export folders
  --audit        output directory of tools/live_audit.py (per-share <sid>.json)
  --out          directory to write comparison.json / comparison.md

Keep private outputs outside Git (for example under .private/).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlsplit

SENSITIVE_KEYS = {"sig", "signature", "token", "key", "se", "sp", "sv", "sr", "skoid", "sktid", "skt", "ske", "sks", "skv", "scid", "st", "spr", "sv", "expires", "expire", "auth", "authorization", "session", "s"}


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def iso_mtime(p: Path) -> Optional[str]:
    if not p.exists():
        return None
    return datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redact_url(u: str) -> str:
    try:
        p = urlsplit(u)
    except Exception:
        return "<invalid>"
    host = p.hostname or ""
    netloc = host + ((":" + str(p.port)) if p.port else "")
    keys = {k.lower() for k, _ in (x.split("=", 1) for x in p.query.split("&") if x)} if p.query else set()
    q = p.query
    if p.username or p.password:
        netloc = "***@" + netloc
    if keys & SENSITIVE_KEYS or "oaiusercontent.com" in host:
        q = "REDACTED" if q else ""
    return f"{p.scheme}://{netloc}{p.path}" + (("?" + q) if q else "")


def find_export(export_root: Path, share_id: str) -> Optional[Path]:
    found: list[tuple[float, Path]] = []
    if not export_root.exists():
        return None
    for d in export_root.iterdir():
        mf = d / "manifest.json"
        if not d.is_dir() or not mf.exists():
            continue
        try:
            m = json.loads(mf.read_text(encoding="utf-8"))
            if (m.get("source") or {}).get("shareId") == share_id:
                found.append((mf.stat().st_mtime, d))
        except Exception:
            continue
    return sorted(found, key=lambda x: x[0])[-1][1] if found else None


def extract_pdf_info(p: Path) -> dict[str, Any]:
    info: dict[str, Any] = {"exists": p.exists(), "bytes": p.stat().st_size if p.exists() else None, "pages": None, "textCharsFirstPages": None, "readable": None, "error": None}
    if not p.exists():
        return info
    try:
        from pypdf import PdfReader
        rd = PdfReader(str(p))
        info["pages"] = len(rd.pages)
        txt = "".join((pg.extract_text() or "") for pg in rd.pages[:3])
        info["textCharsFirstPages"] = len(txt)
        info["readable"] = len(rd.pages) > 0 and len(txt.strip()) > 0
    except Exception as exc:
        info["readable"] = False
        info["error"] = f"{type(exc).__name__}: {exc}"
    return info


def build_link(url: str, export_root: Path, audit_root: Path, label: str) -> dict[str, Any]:
    sid = url.rstrip("/").split("/")[-1]
    exp_dir = find_export(export_root, sid)
    audit_path = audit_root / f"{sid}.json"
    audit = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else None
    result: dict[str, Any] = {
        "label": label,
        "shareId": sid,
        "shareUrl": f"https://chatgpt.com/share/{sid}",
        "exportDir": str(exp_dir) if exp_dir else None,
        "auditPath": str(audit_path) if audit_path.exists() else None,
        "sourceReferenceTimestamp": iso_mtime(audit_root / sid / "reference-share.json") if (audit_root / sid / "reference-share.json").exists() else (audit or {}).get("checkedAt"),
    }
    if exp_dir is None or audit is None:
        result["error"] = "export or audit missing"
        return result
    manifest = json.loads((exp_dir / "manifest.json").read_text(encoding="utf-8"))
    report = json.loads((exp_dir / "report.json").read_text(encoding="utf-8"))
    conv = report.get("conversation") or {}
    counts = report.get("counts") or {}
    a_summary = audit.get("summary") or {}
    a_messages = a_summary.get("messages") or {}
    a_nodes = a_summary.get("nodes") or {}
    a_files = a_summary.get("fileAssets") or {}
    a_web = a_summary.get("webMedia") or {}
    a_verified = a_summary.get("verifiedAssets") or {}
    a_checks = audit.get("checks") or {}
    item_by_file_id = {it.get("id"): it for it in (audit.get("itemDiffs") or []) if it.get("kind") == "file"}
    item_by_web_path = {it.get("path"): it for it in (audit.get("itemDiffs") or []) if it.get("kind") == "web_media" and it.get("path")}

    raw_file = exp_dir / "raw" / "share-response.json"
    raw_info = manifest.get("raw") or {}
    raw_actual = {
        "bytes": raw_file.stat().st_size if raw_file.exists() else None,
        "sha256": sha256_file(raw_file) if raw_file.exists() else None,
    }
    raw_consistent = bool(raw_file.exists() and raw_actual["bytes"] == raw_info.get("bytes") and raw_actual["sha256"] == raw_info.get("sha256"))
    ref_raw = audit_root / sid / "reference-share.json"

    zip_path = exp_dir.parent / (exp_dir.name + ".zip")
    pdf_path = exp_dir / "conversation.pdf"
    zip_audit = a_checks.get("zip") or {}

    asset_rows: list[dict[str, Any]] = []
    for a in manifest.get("assets") or []:
        audit_item = item_by_file_id.get(a.get("sourceId")) if a.get("category") != "web_media" and a.get("sourceId") else None
        if a.get("category") == "web_media":
            audit_item = item_by_web_path.get(a.get("storagePath"))
        audit_result = audit_item.get("result") if audit_item else ("reference_only" if a.get("status") == "reference_only" else None)
        asset_rows.append({
            "assetId": a.get("assetId"),
            "category": a.get("category"),
            "kind": a.get("kind"),
            "variantRole": a.get("variantRole"),
            "originalName": a.get("originalName"),
            "sourceId": a.get("sourceId"),
            "status": a.get("status"),
            "reasonCode": a.get("reasonCode"),
            "sizeDeclared": a.get("sizeDeclared"),
            "sizeActual": a.get("sizeActual"),
            "sha256": a.get("sha256"),
            "storagePath": a.get("storagePath"),
            "sourceUrl": redact_url(a.get("sourceUrl")) if a.get("sourceUrl") else None,
            "auditResult": audit_result,
            "auditReferenceBytes": audit_item.get("bytes") if audit_item else None,
            "auditReferenceSha256": audit_item.get("sha256") if audit_item else None,
            "auditReasonCode": audit_item.get("reasonCode") if audit_item else None,
        })

    verified_file_rows = [r for r in asset_rows if r["category"] != "web_media" and r["category"] != "inline" and r["status"] == "verified"]
    verified_web_rows = [r for r in asset_rows if r["category"] == "web_media" and r["status"] == "verified"]
    result_status = audit.get("status")
    result.update({
        "exportedAt": manifest.get("generatedAt"),
        "reportGeneratedAt": report.get("generatedAt"),
        "runId": manifest.get("runId"),
        "archiveName": (manifest.get("archive") or {}).get("name"),
        "resultStatus": report.get("resultStatus"),
        "resultReasons": report.get("resultReasons"),
        "auditStatus": result_status,
        "auditMismatches": audit.get("mismatches") or [],
        "messages": {
            "visibleExpected": a_messages.get("visibleExpected"),
            "visibleActual": (a_messages.get("visibleExpected") - a_messages.get("visibleMissing", 0)) if a_messages.get("visibleExpected") is not None else None,
            "visibleMissing": a_messages.get("visibleMissing"),
            "allTextNodesExpected": a_messages.get("allTextNodes"),
            "fullMissing": a_messages.get("fullMissing"),
            "reportMessageCounts": conv.get("messageCounts"),
            "reportMessageCountsAllNodes": conv.get("messageCountsAllNodes"),
        },
        "nodes": {
            "expected": a_nodes.get("expected"),
            "actualNormalized": a_nodes.get("normalized"),
            "currentPathExpected": a_nodes.get("currentPath"),
            "offPathExpected": a_nodes.get("offPath"),
            "branches": conv.get("branches"),
        },
        "assets": {
            "expectedTotal": (a_checks.get("asset_totals") or {}).get("expectedTotal"),
            "manifestTotal": (a_checks.get("asset_totals") or {}).get("manifestTotal"),
            "fileIdentitiesExpected": a_files.get("expectedIdentities"),
            "filesDownloadedExpected": a_files.get("downloadedExpected"),
            "filesDownloadedMatched": a_files.get("downloadedMatched"),
            "filesUnavailableAtSourceExpected": a_files.get("unavailableAtSourceExpected"),
            "webMediaExpectedUrls": a_web.get("expectedUrls"),
            "webMediaDownloadedExpected": a_web.get("downloadedExpected"),
            "webMediaDownloadedMatched": a_web.get("downloadedMatched"),
            "webMediaUnavailableAtSourceExpected": a_web.get("unavailableAtSourceExpected"),
            "referenceOnlySandboxExpected": a_summary.get("referenceOnlySandboxExpected"),
            "verifiedOriginalsManifest": len(verified_file_rows),
            "verifiedOriginalsBytes": sum(int(r["sizeActual"] or 0) for r in verified_file_rows),
            "verifiedWebMediaManifest": len(verified_web_rows),
            "verifiedWebMediaBytes": sum(int(r["sizeActual"] or 0) for r in verified_web_rows),
            "reportDownloadedBytes": counts.get("downloadedBytes"),
            "auditVerified": a_verified,
            "unavailableMatched": a_summary.get("unavailableMatched"),
        },
        "bytesAndHashes": {
            "raw": {"manifestBytes": raw_info.get("bytes"), "manifestSha256": raw_info.get("sha256"), "exactServerBytes": raw_info.get("exactServerBytes"), "actualBytes": raw_actual["bytes"], "actualSha256": raw_actual["sha256"], "consistent": raw_consistent, "referenceBytes": ref_raw.stat().st_size if ref_raw.exists() else None, "referenceSha256": sha256_file(ref_raw) if ref_raw.exists() else None, "note": "Server responses are non-deterministic across requests; raw consistency is manifest-vs-file, content equality is semantic via audit."},
            "zip": {"path": str(zip_path) if zip_path.exists() else None, "bytes": zip_path.stat().st_size if zip_path.exists() else None, "sha256": sha256_file(zip_path) if zip_path.exists() else None, "auditOk": zip_audit.get("ok"), "auditEntries": zip_audit.get("entries")},
            "pdf": {"path": str(pdf_path) if pdf_path.exists() else None, **extract_pdf_info(pdf_path)},
            "formats": report.get("formats"),
        },
        "coverage": report.get("coverage"),
        "limitations": report.get("limitations"),
        "assetsRows": asset_rows,
    })
    return result


def fmt_int(n: Any) -> str:
    return "unknown" if n is None else str(n)


def markdown_report(data: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# Private comparison report — live public Shares")
    lines.append("")
    lines.append(f"- Generated: `{data['generatedAt']}`")
    lines.append(f"- Tool version: `{data['toolVersion']}`; code snapshot aggregate SHA-256: `{data['codeAggregateSha256']}`")
    lines.append(f"- Overall audit pass: **{data['overall']['allPassed']}** ({data['overall']['passed']}/{data['overall']['total']} links)")
    lines.append("- Scope: public Share snapshot only; does not claim private/deleted/redacted content.")
    lines.append("- Private artifact: keep outside Git; raw IDs, file names and hashes belong to the owner's authorized samples.")
    lines.append("")
    lines.append("## Overall comparison table")
    lines.append("")
    lines.append("| Sample | Source ref timestamp | Messages exp/actual (missing) | Nodes exp/actual; branches | Actual assets exp/manifest | Verified originals exp/matched | Missing/incomplete at source | Web media exp/verified | ZIP/HTML verification | Final status | Evidence |")
    lines.append("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in data["results"]:
        if r.get("error"):
            lines.append(f"| {r['label']} `{r['shareId']}` | {r.get('sourceReferenceTimestamp')} | — | — | — | — | — | — | — | ERROR: {r['error']} | — |")
            continue
        m, n, a, b = r["messages"], r["nodes"], r["assets"], r["bytesAndHashes"]
        mis = a["filesUnavailableAtSourceExpected"] + (a.get("webMediaUnavailableAtSourceExpected") or 0) + (a.get("referenceOnlySandboxExpected") or 0)
        final_status = f"audit={r['auditStatus']}; exporter={r['resultStatus']}"
        evidence = f"audit `{Path(r['auditPath']).name}`; export `{Path(r['exportDir']).name}`; raw bytes={b['raw']['actualBytes']} sha256=`{b['raw']['actualSha256']}`; zip={b['zip']['bytes']}B sha256=`{b['zip']['sha256']}`"
        lines.append(
            f"| {r['label']} `{r['shareId']}` | {r['sourceReferenceTimestamp']} | {m['visibleExpected']}/{m['visibleActual']} ({m['visibleMissing']}) | {n['expected']}/{n['actualNormalized']}; {n['branches']} | {a['expectedTotal']}/{a['manifestTotal']} | {a['filesDownloadedExpected']}/{a['filesDownloadedMatched']} | {mis} (files U={a['filesUnavailableAtSourceExpected']}, ref-only={a['referenceOnlySandboxExpected']}) | {a['webMediaDownloadedExpected']}/{a['webMediaDownloadedMatched']} | ZIP={b['zip']['auditOk']}; HTML-link/safety={r.get('auditStatus')=='pass'} | {final_status} | {evidence} |"
        )
    lines.append("")
    for r in data["results"]:
        if r.get("error"):
            continue
        m, n, a, b = r["messages"], r["nodes"], r["assets"], r["bytesAndHashes"]
        lines.append(f"## {r['label']} — `{r['shareId']}`")
        lines.append("")
        lines.append(f"- Source reference timestamp: `{r['sourceReferenceTimestamp']}`; exported: `{r['exportedAt']}`; run: `{r['runId']}`")
        lines.append(f"- Independent audit: **{r['auditStatus']}**; mismatches: {len(r.get('auditMismatches') or [])}")
        lines.append(f"- Exporter result: `{r['resultStatus']}`; reasons: `{r['resultReasons']}`")
        lines.append(f"- Messages: visible expected/actual/missing = {m['visibleExpected']}/{m['visibleActual']}/{m['visibleMissing']}; all text nodes = {m['allTextNodesExpected']}, full Markdown missing = {m['fullMissing']}")
        lines.append(f"- Report message counts (current path): {json.dumps(m['reportMessageCounts'], ensure_ascii=False)}")
        lines.append(f"- Report message counts (all nodes): {json.dumps(m['reportMessageCountsAllNodes'], ensure_ascii=False)}")
        lines.append(f"- Nodes: expected {n['expected']}, normalized {n['actualNormalized']}, current path {n['currentPathExpected']}, off-path {n['offPathExpected']}, branches {n['branches']}")
        lines.append(f"- Assets: expected {a['expectedTotal']}, manifest {a['manifestTotal']}; file identities expected {a['fileIdentitiesExpected']} (downloadable {a['filesDownloadedExpected']}, matched {a['filesDownloadedMatched']}); unavailable at source {a['filesUnavailableAtSourceExpected']}; web media expected {a['webMediaExpectedUrls']} (matched {a['webMediaDownloadedMatched']}); reference-only sandbox {a['referenceOnlySandboxExpected']}")
        lines.append(f"- Bytes: verified originals {a['verifiedOriginalsManifest']} files / {a['verifiedOriginalsBytes']} bytes; verified web media {a['verifiedWebMediaManifest']} variants / {a['verifiedWebMediaBytes']} bytes; report downloaded total {a['reportDownloadedBytes']} bytes")
        lines.append(f"- Raw snapshot: {b['raw']['actualBytes']} bytes, SHA-256 `{b['raw']['actualSha256']}`; manifest-consistent={b['raw']['consistent']}; exactServerBytes={b['raw']['exactServerBytes']}; fresh reference response {b['raw']['referenceBytes']} bytes / `{b['raw']['referenceSha256']}` (bytes differ across requests by volatile fields; semantic match is checked by audit)")
        lines.append(f"- ZIP: {b['zip']['bytes']} bytes, SHA-256 `{b['zip']['sha256']}`, entries={b['zip']['auditEntries']}, auditOk={b['zip']['auditOk']}")
        lines.append(f"- PDF: {b['pdf']}")
        lines.append(f"- Coverage report: {json.dumps(r['coverage'], ensure_ascii=False)}")
        lines.append(f"- Limitation codes: {json.dumps([(x.get('code'), x.get('count')) for x in (r.get('limitations') or [])], ensure_ascii=False)}")
        lines.append("")
        lines.append("### File identities (row-by-row)")
        lines.append("")
        lines.append("| assetId | Category | Kind | Name | Source id | Status | Reason | Declared bytes | Actual bytes | Audit ref bytes | SHA-256 (actual) | Audit result | Storage path |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for row in r["assetsRows"]:
            if row["category"] == "web_media":
                continue
            name = (row["originalName"] or "").replace("|", "\\|")
            lines.append(f"| {row['assetId']} | {row['category']} | {row['kind']} | {name} | `{row['sourceId']}` | {row['status']} | {row['reasonCode']} | {fmt_int(row['sizeDeclared'])} | {fmt_int(row['sizeActual'])} | {fmt_int(row['auditReferenceBytes'])} | `{row['sha256']}` | {row['auditResult']} | `{row['storagePath']}` |")
        lines.append("")
        web_rows = [row for row in r["assetsRows"] if row["category"] == "web_media"]
        if web_rows:
            lines.append("### Web media variants (row-by-row)")
            lines.append("")
            lines.append("| assetId | Role | Status | Actual bytes | Audit ref bytes | SHA-256 (actual) | Audit result | Storage path | Redacted source URL |")
            lines.append("|---|---|---|---|---|---|---|---|---|")
            for row in web_rows:
                lines.append(f"| {row['assetId']} | {row['variantRole']} | {row['status']} | {fmt_int(row['sizeActual'])} | {fmt_int(row['auditReferenceBytes'])} | `{row['sha256']}` | {row['auditResult']} | `{row['storagePath']}` | {row['sourceUrl']} |")
            lines.append("")
        if r.get("auditMismatches"):
            lines.append("### Mismatches")
            lines.append("")
            lines.append("```json")
            lines.append(json.dumps(r["auditMismatches"], ensure_ascii=False, indent=2))
            lines.append("```")
            lines.append("")
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--links", required=True)
    ap.add_argument("--export-root", required=True)
    ap.add_argument("--audit", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--labels", default="", help="Optional comma-separated labels matching links order (default link1..N)")
    ap.add_argument("--tool-version", default="0.1.0")
    ap.add_argument("--code-sha256", default="")
    args = ap.parse_args()
    links = [l.strip() for l in Path(args.links).read_text(encoding="utf-8-sig").splitlines() if l.strip() and not l.strip().startswith("#")]
    labels = [x.strip() for x in args.labels.split(",") if x.strip()] if args.labels else []
    out_dir = Path(args.out); out_dir.mkdir(parents=True, exist_ok=True)
    results = []
    for i, url in enumerate(links, 1):
        label = labels[i - 1] if i - 1 < len(labels) else f"link{i}"
        results.append(build_link(url, Path(args.export_root), Path(args.audit), label))
    passed = sum(1 for r in results if r.get("auditStatus") == "pass")
    data = {
        "schemaVersion": "gpt-full-exporter.live-comparison.v1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "toolVersion": args.tool_version,
        "codeAggregateSha256": args.code_sha256 or None,
        "overall": {
            "allPassed": passed == len(results) and len(results) > 0,
            "passed": passed,
            "total": len(results),
            "scopeNote": "Reference is the independently fetched public Share snapshot and independently downloaded bytes. No claim about private/deleted/redacted content.",
        },
        "results": results,
    }
    (out_dir / "comparison.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "comparison.md").write_text(markdown_report(data), encoding="utf-8")
    print(f"wrote {out_dir / 'comparison.json'} and comparison.md; allPassed={data['overall']['allPassed']} ({passed}/{len(results)})")
    return 0 if data["overall"]["allPassed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
