"""Core domain models shared by parser, inventory, downloader and reporting."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Optional

from .version import EXPORT_VERSION, SCHEMA_VERSION


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


# Asset lifecycle statuses (documented in docs/formats/schemas.md).
STATUS_DISCOVERED = "discovered"
STATUS_REFERENCE_ONLY = "reference_only"
STATUS_SELECTED = "selected"
STATUS_EXCLUDED = "excluded_by_user"
STATUS_RESOLVING = "resolving"
STATUS_UNAVAILABLE = "unavailable"
STATUS_REDACTED = "redacted"
STATUS_DOWNLOADING = "downloading"
STATUS_PARTIAL = "partial"
STATUS_DOWNLOADED = "downloaded"
STATUS_VERIFIED = "verified"
STATUS_FAILED = "failed"
STATUS_DUPLICATE_CONTENT = "duplicate_content"

ACTIVE_ATTEMPT_STATUSES = {STATUS_SELECTED, STATUS_RESOLVING, STATUS_DOWNLOADING, STATUS_PARTIAL, STATUS_FAILED}
TERMINAL_OK_STATUSES = {STATUS_VERIFIED, STATUS_DOWNLOADED}


@dataclass
class Asset:
    asset_id: str
    identity: str
    source_id: Optional[str] = None
    category: str = "other"          # uploaded | generated | web_media | inline | other
    kind: str = "unknown"            # image | video | audio | document | archive | code | text | unknown
    variant_role: Optional[str] = None
    parent_media_id: Optional[str] = None
    original_name: Optional[str] = None
    names: list[str] = field(default_factory=list)
    mime_declared: Optional[str] = None
    mime_detected: Optional[str] = None
    size_declared: Optional[int] = None
    size_actual: Optional[int] = None
    status: str = STATUS_DISCOVERED
    reason_code: Optional[str] = None
    reason: Optional[str] = None
    retryable: Optional[bool] = None
    storage_path: Optional[str] = None
    expected_sha256: Optional[str] = None
    sha256: Optional[str] = None
    size_verified: Optional[bool] = None
    hash_verified: Optional[bool] = None
    references: list[dict[str, Any]] = field(default_factory=list)
    variants: list[dict[str, Any]] = field(default_factory=list)
    source_url: Optional[str] = None       # safe/public display URL (sensitive URLs redacted)
    download: dict[str, Any] = field(default_factory=dict)
    discovery: dict[str, Any] = field(default_factory=dict)
    extra: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    # Not persisted to manifest/state (runtime-only helpers):
    runtime: dict[str, Any] = field(default_factory=dict, repr=False)

    _CAMEL_TO_SNAKE = {
        "assetId": "asset_id", "sourceId": "source_id", "parentMediaId": "parent_media_id",
        "variantRole": "variant_role", "originalName": "original_name", "mimeDeclared": "mime_declared",
        "mimeDetected": "mime_detected", "sizeDeclared": "size_declared", "sizeActual": "size_actual",
        "reasonCode": "reason_code", "storagePath": "storage_path", "expectedSha256": "expected_sha256",
        "sizeVerified": "size_verified", "hashVerified": "hash_verified", "sourceUrl": "source_url",
    }
    _SNAKE_TO_CAMEL = {v: k for k, v in _CAMEL_TO_SNAKE.items()}

    def to_dict(self, include_runtime: bool = False) -> dict[str, Any]:
        data = asdict(self)
        if not include_runtime:
            data.pop("runtime", None)
        return {self._SNAKE_TO_CAMEL.get(k, k): v for k, v in data.items()}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Asset":
        mapped = {cls._CAMEL_TO_SNAKE.get(k, k): v for k, v in data.items()}
        known = {f.name for f in cls.__dataclass_fields__.values()}
        payload = {k: v for k, v in mapped.items() if k in known}
        return cls(**payload)

    def add_name(self, name: Optional[str]) -> None:
        if name and isinstance(name, str):
            name = name.strip()
            if name and name not in self.names:
                self.names.append(name)
                if not self.original_name:
                    self.original_name = name

    def add_reference(self, ref: dict[str, Any]) -> None:
        # Dedupe exact same (nodeId, source, pointer/sandboxPath/url) occurrences
        key_fields = ("nodeId", "source", "pointer", "sandboxPath", "url", "role")
        new_key = tuple(ref.get(k) for k in key_fields)
        for existing in self.references:
            if tuple(existing.get(k) for k in key_fields) == new_key:
                return
        self.references.append({k: v for k, v in ref.items() if v is not None})

    def set_status(self, status: str, *, reason_code: Optional[str] = None, reason: Optional[str] = None, retryable: Optional[bool] = None) -> None:
        self.status = status
        if reason_code is not None:
            self.reason_code = reason_code
        if reason is not None:
            self.reason = reason
        if retryable is not None:
            self.retryable = retryable

    def node_ids(self) -> list[str]:
        out: list[str] = []
        for ref in self.references:
            nid = ref.get("nodeId")
            if nid and nid not in out:
                out.append(nid)
        return out


@dataclass
class GraphInfo:
    """Lightweight view over a raw share conversation graph."""
    raw: dict[str, Any]
    mapping: dict[str, Any]
    current_node: Optional[str]
    path: list[str]
    order: list[str]                 # path first, then remaining nodes deterministically
    off_path: list[str]
    branch_roots: list[str]
    branches: list[dict[str, Any]]
    counts: dict[str, Any]
    warnings: list[dict[str, Any]]
    leaf_nodes: list[str]

    def message(self, node_id: str) -> dict[str, Any]:
        node = self.mapping.get(node_id) or {}
        msg = node.get("message")
        return msg if isinstance(msg, dict) else {}

    def node(self, node_id: str) -> dict[str, Any]:
        n = self.mapping.get(node_id)
        return n if isinstance(n, dict) else {}


def base_document_header() -> dict[str, Any]:
    return {
        "schemaVersion": SCHEMA_VERSION,
        "exportVersion": EXPORT_VERSION,
        "generatedAt": utc_now_iso(),
    }
