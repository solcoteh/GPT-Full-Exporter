# Data formats, schemas and status model

Machine-readable JSON Schemas (draft 2020-12) are in [`schemas/`](../../schemas/):

- `manifest.schema.json` — `gpt-full-exporter.manifest.v1`
- `conversation.schema.json` — `gpt-full-exporter.conversation.v1`
- `links.schema.json` — `gpt-full-exporter.links.v1`
- `report.schema.json` — `gpt-full-exporter.report.v1`
- `verification.schema.json` — `gpt-full-exporter.verification.v1`

Schemas use `additionalProperties: true` so that additive fields in later 0.1.x releases remain readable. Breaking changes bump the schema identifier and require a migration note. `raw/share-response.json` is the provider's own document and is intentionally not re-schema'd. A synthetic complete archive is in [`examples/synthetic-export/`](../../examples/synthetic-export/).

## 1. `raw/`

| File | Meaning |
|---|---|
| `raw/share-response.json` | Bytes exactly as received from the structured public API (`exactServerBytes=true`), or a documented re-serialization from HTML embedded state / browser state (`exactServerBytes=false`). Its size and SHA-256 are in `manifest.raw`. |
| `raw/page.html` | Public page snapshot. Kept when small/meaningful or when it was the acquisition source. Omitted when >1 MB app shell with no embedded state (`page_snapshot_omitted`). |
| `raw/sources-index.json` | `schemaVersion: gpt-full-exporter.sources.v1`, exportVersion, source, acquisitionVersion, parserVersion, chosen method, every acquisition attempt (method, attemptedAt, durationMs, status, httpStatus, errorCode, error [redacted], bytes, sha256, parserVersion, acquisitionVersion), artifacts, warnings, safety notes. |

Acquisition methods: `structured_public_api`, `html_embedded_state`, `browser_state`, `dom_fallback`. The DOM fallback sets `raw._gfe_dom_fallback=true` and produces a minimal mapping; it is clearly limited and not equivalent to structured data.

## 2. `conversation.json` (normalized, lossless-oriented)

Top-level fields:

- `schemaVersion` (`gpt-full-exporter.conversation.v1`), `exportVersion`, `generatedAt`, `documentType: normalized_conversation`.
- `source`: provider, canonical shareId/shareUrl/originalInputUrl, title, model, createTime/updateTime (raw epoch seconds from source), conversationId, isPublic, isTemporaryChat, languageHint.
- `rawSnapshot`: path, bytes, sha256, exactServerBytes, acquisitionMethod, parserVersion.
- `conversation`: id, title, currentNode, currentPath (ordered root→current), currentPathLength, totalNodes, offPathNodes, branchCount, branches (rootNodeId, nodeIds, size, parentOnPath, createTime), counts.
- `nodes`: object keyed by source node id. Every node has `nodeId`, `parent`, `children`, `messageId`, `orderIndex`, `onCurrentPath`, `pathIndex`, `role`, `authorName`, `recipient`, `channel`, `contentType`, `category`, `hidden`, `isPreamble`, `status`, `createTime`, `updateTime`, `text`, `parts`, `content` (full raw content object, or `null` for placeholder nodes), `metadataSummary`, `assetIds`, `unknownContentType`.
- `messages`: flattened list of message records in deterministic traversal order (current path first, then off-path sorted by create time/node id).
- `assets`: all discovered asset records (same identities as manifest).
- `logicalMediaGroups`, `assetStats`, `acquisition`, `linksDocument`, `inventoryDocument`, `coverageDocument`, `notes`.

Counts are computed for the current path and for all nodes separately:
`nodes`, `nodesWithMessage`, `userMessages`, `visibleUserMessages`, `assistantFinal`, `assistantInterim`, `thoughts`, `reasoningRecaps`, `toolMessages`, `hidden`, `metadataContextNodes`, `codeNodes`, `executionOutputNodes`, `unknownContentTypeNodes`, `emptyTextNodes`, `contentTypes`, `categories`. A total node count is never reported as the number of visible messages.

Classification categories: `user_message`, `assistant_final`, `assistant_interim`, `thoughts`, `reasoning_recap`, `tool_message`, `context_metadata`, `code`, `execution_output`, `other`, `missing_message`. `assistant_final` requires assistant role, not hidden/preamble, recipient `all`/null, content type `text`/`multimodal_text`, and non-empty text or an image asset pointer. Unknown content types remain in `content` and are counted; renderers show an explicit placeholder.

Graph anomalies (missing parent, parent/child conflict, cycle, missing current_node) are handled without hanging; warnings are recorded in `conversation.counts.warnings` and in the report. Every node remains present.

## 3. `manifest.json`

Top-level: `schemaVersion`, `exportVersion`, `generatedAt`, `runId`, `source`, `archive` (name, exportDirName, formats, outputs, createdAt, completedAt, resultStatus, resultReasons), `selection`, `counts`, `assets`, `logicalMediaGroups`, `links`, `raw`, `documents`, `notes`.

Asset fields (camelCase):

| Field | Notes |
|---|---|
| `assetId` | Stable local id `asset-NNNN`, sorted deterministically after discovery. |
| `identity` | Stable logical identity: `file:<sourceId>` or `url:<sha256(canonicalUrl)[:24]>` or inline hash identity. |
| `sourceId` | Provider file id when known (`file_...`), otherwise null (web media, inline, sandbox reference-only). |
| `category` | `uploaded`, `generated`, `web_media`, `inline`, `other`. |
| `kind` | `image`, `video`, `audio`, `document`, `archive`, `text`, `code`, `other`, `unknown`. |
| `variantRole` / `parentMediaId` | For web media: `full`, `thumbnail`, `search_thumbnail`; logical parent group. |
| `originalName` / `names` | Original filename(s) preserved; never used blindly as a path. |
| `mimeDeclared` / `mimeDetected` | Source-declared MIME and magic-byte/header-detected MIME. |
| `sizeDeclared` / `sizeActual` | Expected/source-declared bytes (null if unknown) and actual bytes on disk. |
| `status` / `reasonCode` / `reason` / `retryable` | Final state and machine/human reason. |
| `storagePath` | Archive-relative POSIX path; null when not downloaded. |
| `expectedSha256` / `sha256` | Source-provided hash when any (normally none) and locally computed SHA-256. |
| `sizeVerified` / `hashVerified` | `true`/`false` only when a source value existed; `null` means no source value to compare, not failure. |
| `references[]` | Each occurrence: nodeId, messageId, role, source (`attachment`, `part_asset_pointer`, `content_reference`, `image_widget:content_url`, `search_result_thumbnail`, sandbox mapping, etc.), variant role, label. |
| `sourceUrl` | Canonical URL for web media (signed query tokens redacted in logs/reports but URL identity uses the canonical form). |
| `download`, `discovery`, `validation`, `extra` | Attempt count, HTTP status, bytes, resume/range info, redacted resolved URL, timestamps, discovery sources, validation method, provenance/extra metadata. |

### Status model

| Status | Meaning | File expected on disk? |
|---|---|---|
| `discovered` | Found in inventory before selection/processing. | No |
| `selected` | In selected scope, not yet finished. | No |
| `excluded_by_user` | Explicitly excluded by selection; references remain in manifest. Never downloaded. | No |
| `unavailable` | Source did not expose usable bytes (e.g. `source_safety_check_failed`, `source_internal_error`, `file_not_found`, `auth_required`). Not a success. | No |
| `reference_only` | Reference preserved (e.g. `sandbox:` path without file id); no downloadable identity. | No |
| `downloading` / `resolving` | Transient in-progress states (state.json). | `.work/*.part` only |
| `partial` | Download interrupted/cancelled with resumable partial state. | `.work/*.part` |
| `downloaded` | Complete bytes received but not finalised; treated as verified when reading state. | Possibly during resume |
| `verified` | File exists under `storagePath`, size/hash match, content validation passed. | Yes |
| `failed` | Download/validation failed (e.g. `network_error`, `size_mismatch`, `content_type_mismatch`, `html_page_instead_of_file`, `hash_mismatch`, `insufficient_disk_space`). | No |
| `duplicate_content` | Reserved for optional content dedup; current releases store each logical asset separately and record `distinctContentHashes` instead. | — |
| `redacted` | Reserved for a source that explicitly marks content redacted; no silent reconstruction. | No |

Source resolver error mapping:

- `safety_check_failed` → `unavailable` / `source_safety_check_failed`, not retryable.
- `internal_error` → `unavailable` / `source_internal_error`, retryable (`resume --retry-failed`).
- `not_found`, `shared_conversation_inaccessible`, HTTP 404/410 → `unavailable` / `file_not_found`.
- HTTP 401/403 → `unavailable` / `auth_required`.
- HTTP 429 / 5xx → retried with backoff/`Retry-After`; exhausted attempts become `failed` / `rate_limited` or `network_error`.

### Selection and result status

`selection.spec` records include/exclude lists, mode, counts, excluded ids/reasons/warnings and the explicit note that result status applies only to the selected scope. `determine_result_status` returns `complete_within_discovered_scope` only when every selected asset is verified (or no assets were discovered), or `partial` otherwise. If all assets are excluded, the result is `partial` (`all_assets_excluded_by_user`).

### Coverage

- `assetCoverage = verified_selected / selected`
- `downloadableAssetCoverage = verified_selected_downloadable / selected_downloadable (reference_only excluded from denominator)`
- `knownByteCoverage = actual_bytes_of_verified_selected_with_known_declared_size / declared_bytes_of_selected_with_known_size` (null when no declared sizes)

The denominator is the discovered public snapshot only; private/deleted/redacted content is outside scope and not claimed.

## 4. `links.json`

Top-level `gpt-full-exporter.links.v1`: source, `links[]` occurrences (nodeId, messageId, kind, url [redacted for sensitive/signed URLs], sensitive flag, hidden flag, source), `uniqueLinks` count, `fileReferences` count, `logicalMediaGroups`, notes. Ordinary links are references only and are never crawled. Web media URLs used as display media are recorded as assets, not double-counted as ordinary links.

## 5. `report.json`

Top-level: schemaVersion/exportVersion/generatedAt, `run` (runId, toolVersion, startedAt, completedAt, cancelled, archiveName, exportDir, formatsRequested, sanitized config), `source`, `resultStatus`, `resultReasons`, `resultStatusDefinition`, `selection`, `counts`, `coverage`, `conversation` (nodes/path/branches/messageCounts/messageCountsAllNodes/unknownContentTypes), `formats`, `pdf`, `zip`, `extraction`, `acquisition`, `limitations`, `warnings`, `failingSelectedAssets`, `verification` pointer.

Counts distinguish: assets total/selected/excluded/verified/unavailable/failed/partial/referenceOnly/discoveredNotProcessed; statusCountsAll and statusCountsSelected; categoryCounts; kindCounts; distinctContentHashes; selectedKnownBytes; selectedUnknownSizeAssets; downloadedBytes; bytesByStatus; linksOccurrences/uniqueLinkUrls; logicalMediaGroups; discoveryStats; referenceCount. There is no double counting between selected and excluded: verified counts are selected assets only.

## 6. `verification.json`

Schema `gpt-full-exporter.verification.v1`: `ok`, `target`, `mode` (`folder`/`zip`), `checkedAt`, `errors[]` (`code`, `message`, `path`), `warnings[]`, `stats` (filesChecked, assetsChecked, assetsVerified, rawChecked, checksumsChecked, localLinksChecked, zipEntries, totalBytes, and for ZIP `zipBytes`/`zipSha256`), `zip` object. Error codes include `target_missing`, `target_unsupported`, `required_file_missing`, `json_invalid`, `checksum_malformed`, `checksum_target_missing`, `checksum_mismatch`, `checksum_missing_entry`, `manifest_schema`, `output_missing`, `raw_size_mismatch`, `raw_sha_mismatch`, `raw_sha_inconsistent`, `asset_file_missing`, `asset_size_mismatch`, `asset_sha_mismatch`, `asset_declared_size_mismatch`, `nonverified_asset_present`, `report_count_mismatch`, `report_status_invalid`, `report_schema`, `broken_local_link`, `html_script_found`, `html_embed_found`, `html_event_handler_found`, `html_javascript_uri`, `html_remote_autoload`, `zip_extract_failed`, plus ZIP structural errors.

## 7. `.state/state.json`

Schema `gpt-full-exporter.state.v1` (internal resume state, excluded from checksums/ZIP): runId, shareUrl/shareId, exportDir, archiveName, outputRoot, sanitized config (proxy credentials redacted), selection, selectedIds/excludedIds/reasons, formats, timestamps, phase (`downloading` / `completed` / `cancelled` / `failed`), status, acquisition summary, rawSha256, per-asset compact outcome, result summary. The location of the state file (`<archive>/.state/state.json`) is authoritative if an archive folder is moved.

## 8. Events and errors

Events: `gpt-full-exporter.event.v1` with `sequence`, `type`, `runId`, `timestamp`, `payload` (see architecture doc). Error codes are stable strings in `errors.py`; `ExporterError.to_dict()` returns `code`, `messageKey`, `message`, `retryable`, `details`. CLI exit codes: 0/1/2/3/130.

## 9. Versioning and migration

- `exportVersion` is `0.4.0` (0.1.0/0.2.0/0.3.0 archives remain readable; additive fields only; 0.4.0 makes no schema changes). The application is English-only; `--locale` and Persian archive READMEs were removed in 0.3.0.
- `selection` in manifest/report may include `view` (additive in 0.2.0): resolved render-only node filter with `spec` (`includeNodes`, `excludeNodes`), `filtered`, `includeNodeIds`, `excludeNodeIds`, `removedSubtreeNodeIds`, `activeNodeIds`, counts and warnings (`view_node_not_found`). Raw/normalized/inventory are unaffected.
- `extracted/extraction-index.json` (optional) lists per-asset derivative outcomes: `status` (`ok`/`skipped`/`blocked`/`failed`/`not_applicable`), `kind` (`archive`/`pdf`/`text`/`image`/`media`), `derived` files (`archive/`, `text.txt`, `ocr.txt`, `transcript.txt`, `transcript.json`), `format` (`zip`/`7z`/`rar`/`tar`/`tar.gz`/`tar.bz2`/`tar.xz`/`gz`/`bz2`/`xz`/`docx`), entries, OCR chars/language/PDF `ocrPages`/`ocrTruncated`, transcript chars/segments/language/duration/model/tool, and safe-limits echo. Nested archives are placed under `<archive-name>.extracted/` next to the inner archive; top-level `entries` lists the outer archive's entries. Reason codes include `unsupported_derivative_for_mime`, `extraction_engine_missing`, `extraction_blocked`, `ocr_engine_missing`, `ocr_failed`, `ocr_timeout`, `whisper_model_not_cached`, `transcription_failed`, `transcription_engine_missing`.
- Schema identifiers are independent per artifact and bump only on breaking changes.
- Additive fields are allowed under `additionalProperties: true`.
- Raw snapshots are never rewritten to a new schema; re-normalization from a stored raw snapshot/state is the migration path. Archive verification always checks the exact schema IDs written by this version.
- Third-party formats (JSON, Markdown, HTML, TXT, PDF, ZIP) are self-describing; ZIP excludes `.state/` and `.work/`.
