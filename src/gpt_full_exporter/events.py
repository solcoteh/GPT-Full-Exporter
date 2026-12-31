"""Versioned progress/event stream independent from the console."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from .version import EVENT_SCHEMA

EVENT_TYPES = {
    "scan_started",
    "source_acquired",
    "asset_discovered",
    "asset_resolved",
    "download_started",
    "download_progress",
    "asset_verified",
    "asset_unavailable",
    "asset_failed",
    "asset_excluded",
    "warning",
    "error",
    "render_completed",
    "archive_created",
    "verification_completed",
    "batch_item_started",
    "batch_item_completed",
    "completed",
    "cancelled",
}


@dataclass
class Event:
    type: str
    run_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    sequence: int = 0
    timestamp: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schemaVersion": EVENT_SCHEMA,
            "sequence": self.sequence,
            "type": self.type,
            "runId": self.run_id,
            "timestamp": self.timestamp,
            "payload": self.payload,
        }


class EventEmitter:
    """Thread-safe event bus. Consumers never need to touch stdout directly."""

    def __init__(
        self,
        run_id: str,
        callback: Optional[Callable[[dict[str, Any]], None]] = None,
        keep_limit: int = 5000,
    ) -> None:
        self.run_id = run_id
        self.callback = callback
        self.keep_limit = keep_limit
        self._events: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._seq = 0

    def emit(self, type: str, **payload: Any) -> dict[str, Any]:
        if type not in EVENT_TYPES:
            # Unknown event types are programmer errors; keep the contract strict.
            raise ValueError(f"Unknown event type: {type}")
        with self._lock:
            self._seq += 1
            event = Event(type=type, run_id=self.run_id, payload=payload, sequence=self._seq).to_dict()
            if len(self._events) < self.keep_limit:
                self._events.append(event)
        if self.callback is not None:
            try:
                self.callback(event)
            except Exception:
                # A broken UI callback must never break an export.
                pass
        return event

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)
