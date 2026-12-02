"""Append-only local event log (JSON Lines), best effort.

Only a fixed set of fields is written: no secrets, paths or free text.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

LOG_NAME = "events.jsonl"
MAX_BYTES = 5 * 1024 * 1024

_CODE = re.compile(r"[^a-z0-9_.-]+")


def _code(value: object, limit: int = 40) -> str:
    return _CODE.sub("-", str(value).lower()).strip("-")[:limit]


def _trim(path: Path, max_bytes: int) -> None:
    if path.stat().st_size <= max_bytes:
        return
    lines = path.read_bytes().splitlines(keepends=True)
    kept: list[bytes] = []
    size = 0
    for line in reversed(lines):
        if size + len(line) > max_bytes:
            break
        kept.append(line)
        size += len(line)
    path.write_bytes(b"".join(reversed(kept)))


@dataclass(frozen=True)
class Event:
    """One log entry; empty optional fields are left out of the line."""

    event: str
    outcome: str
    reason: Optional[str] = None
    duration: Optional[float] = None
    revision: Optional[str] = None
    context: Optional[str] = None
    device: Optional[str] = None

    def entry(self) -> dict[str, object]:
        entry: dict[str, object] = {
            "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "event": _code(self.event),
            "outcome": _code(self.outcome),
        }
        if self.reason:
            entry["reason"] = _code(self.reason)
        if self.duration is not None:
            entry["duration_s"] = round(float(self.duration), 1)
        if self.revision:
            entry["rev"] = _code(self.revision, 12)
        if self.context:
            entry["context"] = _code(self.context)
        if self.device:
            entry["device"] = _code(self.device)
        return entry


def record(state_dir: Path, event: Event, max_bytes: int = MAX_BYTES) -> None:
    """Append one event; never raises."""
    try:
        entry = event.entry()
        state_dir.mkdir(parents=True, exist_ok=True)
        path = state_dir / LOG_NAME
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, separators=(",", ":")) + "\n")
        _trim(path, max_bytes)
    except Exception:
        return


class Timer:
    def __init__(self) -> None:
        self._start = time.monotonic()

    def seconds(self) -> float:
        return time.monotonic() - self._start
