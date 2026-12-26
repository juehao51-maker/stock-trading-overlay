"""Background async prewarm loop. Never used on the click/stream path."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .cache import SnapshotCache, live_quotes, prewarm_cache
from .config import ROOT_DIR, Settings, settings
from .grok import GrokClient, grok_client
from .market_data import MarketDataService, market_data
from .watchlist import WatchlistStore, watchlist_store

logger = logging.getLogger("t212.prewarm")

# An older quote is no longer a usable price anchor.
LIVE_QUOTE_MAX_AGE_SEC = 1800.0
# Shortest sleep between loop passes when paid search is on and something is due soon.
MIN_LOOP_SLEEP_SEC = 30.0
CACHE_FILE_VERSION = 1


def default_cache_path() -> Path | None:
    """Disk file for the persisted prewarm cache. PREWARM_CACHE_PATH=off disables persistence."""
    raw = os.getenv("PREWARM_CACHE_PATH")
    if raw is None:
        return ROOT_DIR / "prewarm_cache.json"
    raw = raw.strip()
    if raw.lower() in {"", "0", "off", "none", "false"}:
        return None
    return Path(raw)


class PrewarmService:
    def __init__(
        self,
        *,
        cache: SnapshotCache | None = None,
        watchlist: WatchlistStore | None = None,
        client: GrokClient | None = None,
        cfg: Settings | None = None,
        quotes: SnapshotCache | None = None,
        market: MarketDataService | None = None,
        cache_path: Path | str | None = None,
    ) -> None:
        self.cache = cache if cache is not None else prewarm_cache
        self.watchlist = watchlist or watchlist_store
        self.client = client or grok_client
        self.cfg = cfg or settings
        self.quotes = quotes if quotes is not None else live_quotes
        self.market = market or market_data
        self._pending: dict[str, asyncio.Task[None]] = {}
        self.run_count = 0
        self.last_run_at: float | None = None
        self.last_error: str | None = None
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()
        # Last time a refresh of each symbol actually started (paid or free).
        self._last_attempt_at: dict[str, float] = {}
        # Non-secret usage stats of the latest web-search prewarm per symbol.
        self.last_usage: dict[str, dict[str, Any]] = {}
        # Injected services (tests) never touch disk unless a path is given explicitly.
        self.cache_path: Path | None = Path(cache_path) if cache_path else None
        self.restored_symbols: list[str] = []

    @property
    def paid_search(self) -> bool:
        """True when a background refresh calls xAI web_search and therefore costs money."""
        return bool(self.cfg.enable_background_web_search and not self.cfg.mock_mode)

    def refresh_on_cooldown(self, symbol: str) -> bool:
        """With paid background search, allow at most one refresh per symbol per prewarm interval."""
        if not self.paid_search:
            return False
        last = self._last_attempt_at.get(symbol)
        return last is not None and time.time() - last < self.cfg.prewarm_interval_sec

    async def refresh_symbol(self, symbol: str) -> dict[str, Any]:
        symbol = symbol.strip().upper()
        self._last_attempt_at[symbol] = time.time()
        live = self.quotes.get(symbol)
        age = self.quotes.age_sec(symbol)
        if age is not None and age > LIVE_QUOTE_MAX_AGE_SEC:
            live = None
        quote = live or {}
        kline = await self.market.get(
            symbol, company_name=quote.get("company_name"), live_mid=quote.get("mid")
        )
        try:
            snapshot = await self.client.refresh_snapshot(symbol, self.cache.get(symbol), live, kline)
        finally:
            self.save_to_disk()
        usage = snapshot.get("usage")
        if isinstance(usage, dict) and usage:
            self.last_usage[symbol] = dict(usage)
        stored = self.cache.set(symbol, snapshot)
        self.save_to_disk()
        return stored

    def _due(self, symbol: str, now: float) -> bool:
        """Paid mode: a symbol is due when it has no fresh snapshot or its last attempt is old enough."""
        last = self._last_attempt_at.get(symbol)
        item = self.cache.get(symbol)
        if item is None:
            return True
        if last is None:
            last = float(item.get("updated_at") or 0)
        return now - last >= self.cfg.prewarm_interval_sec

    def next_sleep_sec(self) -> float:
        """Loop sleep: the normal interval, or (paid mode) the time until the soonest symbol is due."""
        interval = float(self.cfg.prewarm_interval_sec)
        if not self.paid_search:
            return interval
        now = time.time()
        remaining = []
        for symbol in self.watchlist.get():
            if self.cache.get(symbol) is None:
                return min(interval, MIN_LOOP_SLEEP_SEC)
            last = self._last_attempt_at.get(symbol)
            if last is None:
                last = float((self.cache.get(symbol) or {}).get("updated_at") or 0)
            remaining.append(last + interval - now)
        if not remaining:
            return interval
        return max(MIN_LOOP_SLEEP_SEC, min(interval, min(remaining)))

    def save_to_disk(self) -> None:
        if self.cache_path is None:
            return
        try:
            payload = {
                "version": CACHE_FILE_VERSION,
                "saved_at": time.time(),
                "snapshots": {s: self.cache.get(s) for s in self.cache.symbols()},
                "last_attempt_at": dict(self._last_attempt_at),
            }
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_name(self.cache_path.name + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.cache_path)
        except Exception as exc:  # noqa: BLE001 - persistence must never break prewarm
            logger.warning("could not save prewarm cache: %s", exc)

    def load_from_disk(self) -> list[str]:
        """Restore snapshots younger than context_max_age_sec and the per-symbol attempt times."""
        self.restored_symbols = []
        if self.cache_path is None or not self.cache_path.exists():
            return []
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("could not read prewarm cache: %s", exc)
            return []
        if not isinstance(payload, dict):
            return []
        now = time.time()
        max_age = self.cfg.context_max_age_sec
        snapshots = payload.get("snapshots")
        if isinstance(snapshots, dict):
            for symbol, snap in snapshots.items():
                if not isinstance(snap, dict):
                    continue
                try:
                    age = now - float(snap.get("updated_at") or 0)
                except (TypeError, ValueError):
                    continue
                if age > max_age:
                    continue
                key = str(symbol).strip().upper()
                self.cache.set(key, snap)
                self.restored_symbols.append(key)
                usage = snap.get("usage")
                if isinstance(usage, dict) and usage:
                    self.last_usage[key] = dict(usage)
        attempts = payload.get("last_attempt_at")
        if isinstance(attempts, dict):
            for symbol, ts in attempts.items():
                try:
                    ts = float(ts)
                except (TypeError, ValueError):
                    continue
                if now - ts < max_age:
                    self._last_attempt_at[str(symbol).strip().upper()] = ts
        if self.restored_symbols:
            logger.info("restored prewarm cache for %s", ", ".join(sorted(self.restored_symbols)))
        return list(self.restored_symbols)

    def request_refresh(self, symbol: str) -> None:
        """Refresh one symbol in the background, at most one request in flight per symbol.

        Paid background search is also limited to once per prewarm interval per symbol, so clicks
        cannot trigger extra web searches between scheduled runs.
        """
        symbol = symbol.strip().upper()
        if symbol in self._pending:
            return
        if self.refresh_on_cooldown(symbol):
            logger.debug("skip on-demand prewarm for %s: within prewarm interval", symbol)
            return

        async def _run() -> None:
            try:
                await self.refresh_symbol(symbol)
            except Exception as exc:  # noqa: BLE001
                logger.warning("on-demand prewarm failed for %s: %s", symbol, exc)
            finally:
                self._pending.pop(symbol, None)

        self._pending[symbol] = asyncio.create_task(_run(), name=f"t212-prewarm-{symbol}")

    async def run_once(self) -> dict[str, Any]:
        async with self._lock:
            started = time.time()
            symbols = self.watchlist.get()
            await self.market.prefetch(symbols)
            updated: list[str] = []
            skipped: list[str] = []
            errors: dict[str, str] = {}
            for symbol in symbols:
                if self.paid_search and not self._due(symbol, time.time()):
                    skipped.append(symbol)
                    continue
                try:
                    await self.refresh_symbol(symbol)
                    updated.append(symbol)
                except Exception as exc:  # noqa: BLE001 - keep loop alive
                    errors[symbol] = str(exc)
                    logger.warning("prewarm failed for %s: %s", symbol, exc)
            self.run_count += 1
            self.last_run_at = time.time()
            self.last_error = "; ".join(f"{k}: {v}" for k, v in errors.items()) or None
            return {
                "updated": updated,
                "skipped": skipped,
                "errors": errors,
                "elapsed_sec": self.last_run_at - started,
                "run_count": self.run_count,
            }

    async def loop(self) -> None:
        self._stop.clear()
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                logger.exception("prewarm loop error")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.next_sleep_sec())
            except asyncio.TimeoutError:
                continue

    def start(self) -> None:
        if self._task and not self._task.done():
            return
        self.load_from_disk()
        self._stop = asyncio.Event()
        self._task = asyncio.create_task(self.loop(), name="t212-prewarm")

    async def stop(self) -> None:
        self._stop.set()
        self.save_to_disk()
        if self._task:
            try:
                await asyncio.wait_for(self._task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None

    def status(self) -> dict[str, Any]:
        return {
            "run_count": self.run_count,
            "last_run_at": self.last_run_at,
            "last_error": self.last_error,
            "interval_sec": self.cfg.prewarm_interval_sec,
            "running": bool(self._task and not self._task.done()),
            "stale_after_sec": self.cfg.stale_after_sec,
            "context_max_age_sec": self.cfg.context_max_age_sec,
            "last_usage": {symbol: dict(usage) for symbol, usage in self.last_usage.items()},
            "restored_symbols": sorted(self.restored_symbols),
            "persistence": self.cache_path is not None,
        }


prewarm_service = PrewarmService(cache_path=default_cache_path())
