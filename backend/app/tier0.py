"""Tier 0 instant local calculations: spread, risk budget, FX."""

from __future__ import annotations

import re
from typing import Any

PRICE_RE = re.compile(
    r"[-+]?(?:[$€£¥]\s*)?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?(?:[$€£¥]\s*)?\d+(?:\.\d+)?"
)


def parse_price(text: str | float | int | None) -> float | None:
    """Parse a quote string that may include $, €, commas, or spaces."""
    if text is None:
        return None
    if isinstance(text, (int, float)):
        value = float(text)
        return value if value == value else None  # NaN guard
    raw = str(text).strip()
    if not raw:
        return None
    match = PRICE_RE.search(raw.replace("\u00a0", " "))
    if not match:
        return None
    token = match.group(0)
    token = token.replace("$", "").replace("€", "").replace("£", "").replace("¥", "")
    token = token.replace(",", "").replace(" ", "")
    try:
        return float(token)
    except ValueError:
        return None


def compute_spread(
    sell: float | None,
    buy: float | None,
    warn_bps: float = 10.0,
) -> dict[str, Any]:
    """SELL is bid, BUY is ask. Spread = ask - bid."""
    if sell is None or buy is None:
        return {
            "sell": sell,
            "buy": buy,
            "mid": None,
            "spread": None,
            "spread_bps": None,
            "high_spread": False,
            "warn_bps": warn_bps,
        }
    bid = float(sell)
    ask = float(buy)
    spread = ask - bid
    mid = (ask + bid) / 2.0 if (ask + bid) else None
    spread_bps = (spread / mid) * 10000.0 if mid else None
    high = bool(spread_bps is not None and spread_bps > warn_bps)
    return {
        "sell": bid,
        "buy": ask,
        "mid": mid,
        "spread": spread,
        "spread_bps": spread_bps,
        "high_spread": high,
        "warn_bps": warn_bps,
    }


def compute_risk_budget(
    equity_eur: float = 1000.0,
    risk_pct: float = 1.0,
    fx_usd_to_eur: float = 0.935,
    price: float | None = None,
) -> dict[str, Any]:
    """1% stop-loss budget versus user equity, with USD conversion."""
    equity = float(equity_eur)
    pct = float(risk_pct)
    fx = float(fx_usd_to_eur) if fx_usd_to_eur else 0.935
    budget_eur = equity * (pct / 100.0)
    budget_usd = budget_eur / fx if fx else None
    stop_distance = (price * (pct / 100.0)) if price else None
    shares = (budget_usd / stop_distance) if (budget_usd and stop_distance) else None
    budget_ratio = None
    if budget_eur and equity:
        budget_ratio = budget_eur / equity
    return {
        "equity_eur": equity,
        "risk_pct": pct,
        "fx_usd_to_eur": fx,
        "budget_eur": budget_eur,
        "budget_usd": budget_usd,
        "budget_ratio": budget_ratio,
        "one_pct_stop_distance": stop_distance,
        "shares_at_one_pct_stop": shares,
    }


def build_tier0(
    sell: float | None,
    buy: float | None,
    *,
    equity_eur: float = 1000.0,
    risk_pct: float = 1.0,
    fx_usd_to_eur: float = 0.935,
    spread_warn_bps: float = 10.0,
) -> dict[str, Any]:
    spread = compute_spread(sell, buy, warn_bps=spread_warn_bps)
    risk = compute_risk_budget(
        equity_eur=equity_eur,
        risk_pct=risk_pct,
        fx_usd_to_eur=fx_usd_to_eur,
        price=spread.get("mid"),
    )
    return {
        **spread,
        **risk,
        "rules": ["每日最多 2 笔", "下单必带止损"],
    }
