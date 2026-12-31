# Export Report — Synthetic Share test

- **Result status:** `partial`
- **Reasons:** `selected_assets_unavailable_at_source`, `selected_assets_reference_only`, `reason:sandbox_path_without_file_id`, `reason:source_safety_check_failed`, `reason:file_not_found`
- **Source:** https://chatgpt.com/share/11111111-2222-3333-4444-555555555555
- **Share ID:** `11111111-2222-3333-4444-555555555555`
- **Acquisition method:** `structured_public_api`
- **Raw snapshot:** 6927 bytes, sha256 `4cc8e184478f0bedc3d55574f246f01def299c5ca89be83bb45e1e6826094068`, exact server bytes: True
- **Run:** `1e0bb46e3d274f02` — started 2026-12-31T21:06:07.403Z — completed 2026-12-31T21:06:07.591Z
- **Archive:** `synthetic-export` — `examples/synthetic-export`

## What the status means
- **`complete_within_discovered_scope`**: Every selected asset in the discovered public-share scope is verified. This does not claim completeness of private, deleted, redacted or otherwise unavailable content.
- **`partial`**: At least one selected asset is unavailable, failed, partial or reference_only, or the export was cancelled, or all assets were excluded by selection. Excluded assets are outside the selected scope and are reported as a limitation.
- **`unavailable`**: The share itself or required data is not accessible.
- **`failed`**: A fatal operational error prevented an archive from being built.

## Scope and counts
- Selected scope: **18** asset(s); excluded by user: **0**; total discovered: **18**
- Verified: **14**; unavailable: **2**; failed: **0**; partial: **0**; reference_only: **2**
- Coverage (selected scope): asset coverage **0.777778**, downloadable coverage **0.875**, known-byte coverage **0.999902**
- Downloadable bytes verified: **1000908**; declared known bytes in selected scope: **1000743**; selected assets with unknown declared size: **5**
- Distinct content hashes: **12**; logical media groups: **2**; links occurrences: **6** (6 unique URLs)

### Asset categories / kinds / statuses
- **Categories:** generated=4, inline=1, uploaded=8, web_media=5
- **Kinds:** archive=1, document=4, image=9, text=3, unknown=1
- **Selected statuses:** reference_only=2, unavailable=2, verified=14
- **All statuses:** reference_only=2, unavailable=2, verified=14

## Conversation counts
- Nodes: **13** total / **12** on current path / **1** off-path / **1** branch(es)
- Current-path message counts: nodes=12, nodesWithMessage=11, userMessages=2, visibleUserMessages=2, assistantFinal=2, assistantInterim=2, thoughts=1, reasoningRecaps=1, toolMessages=1, hidden=2, metadataContextNodes=1, codeNodes=0, executionOutputNodes=0, unknownContentTypeNodes=1, emptyTextNodes=2
- Unknown content types: mystery_card=2

## Formats
- `md`: **ok**
- `txt`: **ok**
- `html`: **ok**
- `json`: **ok**
- ZIP detail: {'requested': True, 'targetName': 'synthetic-export.zip', 'note': 'ZIP created after report/checksums; verify separately.'}

## Coverage formulas
- **formulaAssetCoverage:** verified_selected_assets / selected_assets
- **formulaDownloadableCoverage:** verified_selected_downloadable_assets / selected_downloadable_assets (reference_only excluded from denominator)
- **formulaKnownByteCoverage:** sum(actual_bytes_of_verified_selected_with_known_declared_size) / sum(declared_bytes_of_selected_with_known_size); null when no selected asset has a declared size. Assets whose declared size is unknown at discovery (for example web media) are excluded from both numerator and denominator.
- **denominatorScope:** assets discovered in the public share snapshot only; not private/deleted/redacted content

## Limitations and failures (not counted as success)
- **sandbox_path_without_file_id** × 2 — assets: asset-0017, asset-0018
- **file_not_found** × 1 — assets: asset-0006
- **source_safety_check_failed** × 1 — assets: asset-0005
- **reference_only** × 2 — assets: asset-0017, asset-0018 — Reference preserved; no downloadable identity exposed by the share snapshot.

### Failing / unavailable selected assets
| Asset | Name | Category | Kind | Status | Reason | Retryable |
|---|---|---|---|---|---|---|
| asset-0005 | blocked.txt | uploaded | text | unavailable | source_safety_check_failed: Source refused to provide a download URL (safety_check_failed) | False |
| asset-0006 | missing.png | uploaded | image | unavailable | file_not_found: File resource not found in this share (HTTP 404) | False |
| asset-0017 | missing.zip | generated | archive | reference_only | sandbox_path_without_file_id: Sandbox link found but no unique file identity is exposed in the share snapshot | False |
| asset-0018 | other.bin | generated | unknown | reference_only | sandbox_path_without_file_id: Sandbox link found but no unique file identity is exposed in the share snapshot | False |

## Acquisition methods
- `structured_public_api` → **success** (http 200, 6927 bytes, 5 ms)
- `html_page_snapshot` → **success** (http 200, 47 bytes, 24 ms)

## Next steps
- Review the limitations table; for retryable failures run `gpt-full-exporter resume <export-dir>/.state/state.json --retry-failed` (or re-export).
- Source-blocked items (for example `source_safety_check_failed`) cannot be fetched by any client; they are documented rather than silently dropped.
- Run `gpt-full-exporter verify <archive-folder-or-zip>` to re-check checksums, manifest, local links and ZIP integrity.
