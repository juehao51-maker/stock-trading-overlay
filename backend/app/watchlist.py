"""Watchlist state for background prewarm, plus ticker identity metadata."""

from __future__ import annotations

import re
import threading

from .config import DEFAULT_WATCHLIST

DEFAULT_ASSET_LABEL = "美股/CFD"

# ticker -> (company_name, asset_label)
TICKER_META: dict[str, tuple[str, str]] = {
    "ANT": ("Anthropic", "美股/CFD，非 Aragon 加密货币"),
    "NVDA": ("NVIDIA", DEFAULT_ASSET_LABEL),
    "BE": ("Bloom Energy", DEFAULT_ASSET_LABEL),
    "IREN": ("IREN Limited", DEFAULT_ASSET_LABEL),
    "SNDK": ("SanDisk", DEFAULT_ASSET_LABEL),
    "MU": ("Micron Technology", DEFAULT_ASSET_LABEL),
    "SPCX": ("SpaceX", DEFAULT_ASSET_LABEL),
    "CRWV": ("CoreWeave", DEFAULT_ASSET_LABEL),
    "MRVL": ("Marvell Technology", DEFAULT_ASSET_LABEL),
    "CRML": ("Critical Metals", DEFAULT_ASSET_LABEL),
    "RBLX": ("Roblox", DEFAULT_ASSET_LABEL),
    "INTC": ("Intel", DEFAULT_ASSET_LABEL),
    "LITE": ("Lumentum", DEFAULT_ASSET_LABEL),
    "COHR": ("Coherent", DEFAULT_ASSET_LABEL),
    "NBIS": ("Nebius", DEFAULT_ASSET_LABEL),
    "MSTR": ("Strategy (MicroStrategy)", DEFAULT_ASSET_LABEL),
    "LRCX": ("Lam Research", DEFAULT_ASSET_LABEL),
}


def clean_company_name(value: str | None) -> str | None:
    """Page text goes into the prompt, so keep it to one short, plain line."""
    if not value:
        return None
    text = re.sub(r"[^\w .,&'()\-]+", " ", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:60] or None


def describe_asset(symbol: str, company_name: str | None = None) -> tuple[str, str]:
    """Return (company_name, asset_label), preferring the name read from the page."""
    key = symbol.strip().upper()
    known_name, label = TICKER_META.get(key, (key, DEFAULT_ASSET_LABEL))
    return clean_company_name(company_name) or known_name, label


class WatchlistStore:
    def __init__(self, initial: list[str] | None = None) -> None:
        self._lock = threading.Lock()
        self._symbols = list(initial or DEFAULT_WATCHLIST)

    def get(self) -> list[str]:
        with self._lock:
            return list(self._symbols)

    def replace(self, symbols: list[str]) -> list[str]:
        cleaned: list[str] = []
        seen: set[str] = set()
        for item in symbols:
            symbol = item.strip().upper()
            if symbol and symbol not in seen:
                seen.add(symbol)
                cleaned.append(symbol)
        with self._lock:
            self._symbols = cleaned
            return list(self._symbols)

    def add(self, symbol: str) -> list[str]:
        key = symbol.strip().upper()
        with self._lock:
            if key and key not in self._symbols:
                self._symbols.append(key)
            return list(self._symbols)

    def remove(self, symbol: str) -> list[str]:
        key = symbol.strip().upper()
        with self._lock:
            self._symbols = [item for item in self._symbols if item != key]
            return list(self._symbols)


watchlist_store = WatchlistStore()
