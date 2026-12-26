"""In-memory caches.

prewarm_cache: background prewarm context only (served by /api/snapshot and shown as 预热上下文).
stream_cache:  last completed live analysis plus its verified plan math.
live_quotes:   latest on-screen quote per symbol, used to anchor the next prewarm.
"""

from __future__ import annotations

import threading
import time
from typing import Any


class SnapshotCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._store: dict[str, dict[str, Any]] = {}

    def set(self, symbol: str, snapshot: dict[str, Any]) -> dict[str, Any]:
        key = symbol.strip().upper()
        payload = dict(snapshot)
        payload["symbol"] = key
        payload["updated_at"] = payload.get("updated_at") or time.time()
        with self._lock:
            self._store[key] = payload
        return payload

    def get(self, symbol: str) -> dict[str, Any] | None:
        key = symbol.strip().upper()
        with self._lock:
            item = self._store.get(key)
            return dict(item) if item else None

    def age_sec(self, symbol: str, now: float | None = None) -> float | None:
        item = self.get(symbol)
        if not item:
            return None
        ts = float(item.get("updated_at") or 0)
        return max(0.0, (now or time.time()) - ts)

    def ages(self, now: float | None = None) -> dict[str, float]:
        current = now or time.time()
        with self._lock:
            return {
                symbol: max(0.0, current - float(item.get("updated_at") or 0))
                for symbol, item in self._store.items()
            }

    def symbols(self) -> list[str]:
        with self._lock:
            return sorted(self._store.keys())

    def clear(self) -> None:
        with self._lock:
            self._store.clear()


prewarm_cache = SnapshotCache()
stream_cache = SnapshotCache()
live_quotes = SnapshotCache()
