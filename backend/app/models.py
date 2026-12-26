"""Pydantic request/response models."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field, field_validator

from .watchlist import clean_company_name


class AnalyzeRequest(BaseModel):
    symbol: str = Field(..., min_length=1, max_length=16)
    company_name: str | None = None
    sell: float | None = None
    buy: float | None = None
    timeframe: str | None = None
    change_pct: float | None = None
    equity_eur: float | None = None
    risk_pct: float | None = None
    fx_usd_to_eur: float | None = None
    spread_warn_bps: float | None = None

    @field_validator("symbol")
    @classmethod
    def normalize_symbol(cls, value: str) -> str:
        cleaned = value.strip().upper()
        if not cleaned:
            raise ValueError("symbol is required")
        return cleaned

    @field_validator("company_name")
    @classmethod
    def normalize_company_name(cls, value: str | None) -> str | None:
        return clean_company_name(value)


class WatchlistUpdate(BaseModel):
    symbols: list[str] | None = None
    add: str | None = None
    remove: str | None = None

    @field_validator("symbols")
    @classmethod
    def normalize_symbols(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        out: list[str] = []
        seen: set[str] = set()
        for item in value:
            symbol = item.strip().upper()
            if symbol and symbol not in seen:
                seen.add(symbol)
                out.append(symbol)
        return out

    @field_validator("add", "remove")
    @classmethod
    def normalize_one(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip().upper()
        return cleaned or None


class SnapshotResponse(BaseModel):
    symbol: str
    snapshot: dict[str, Any] | None
    age_sec: float | None
    stale: bool
    cached: bool
    stream_snapshot: dict[str, Any] | None = None
