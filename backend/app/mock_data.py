"""Labeled mock snapshots and streamed demo text."""

from __future__ import annotations

import time
from typing import Any

MOCK_BANNER = "[演示数据，未配置 XAI_API_KEY]"

# Reference levels inspired by the attached Trading 212 screenshots / watchlist.
MOCK_BOOK: dict[str, dict[str, Any]] = {
    "IREN": {
        "bias": "震荡",
        "support": [13.20, 12.80, 11.50],
        "resistance": [13.90, 14.40, 15.10],
        "last": 13.73,
    },
    "ANT": {
        "bias": "偏多",
        "support": [154.20, 151.00, 148.50],
        "resistance": [158.40, 160.10, 162.00],
        "last": 157.09,
    },
    "NVDA": {
        "bias": "偏多",
        "support": [139.50, 137.20, 134.80],
        "resistance": [143.10, 145.00, 147.40],
        "last": 141.80,
    },
    "SNDK": {
        "bias": "偏多",
        "support": [85.60, 83.90, 81.40],
        "resistance": [88.20, 90.00, 92.10],
        "last": 87.42,
    },
    "MU": {
        "bias": "震荡",
        "support": [748.00, 736.50, 720.00],
        "resistance": [768.00, 779.50, 792.00],
        "last": 760.51,
    },
    "SPCX": {
        "bias": "震荡",
        "support": [152.40, 149.80, 147.20],
        "resistance": [156.10, 158.00, 160.50],
        "last": 155.05,
    },
    "CRWV": {
        "bias": "偏多",
        "support": [55.80, 54.60, 53.10],
        "resistance": [57.90, 59.20, 60.80],
        "last": 57.06,
    },
    "MRVL": {
        "bias": "偏空",
        "support": [157.40, 155.20, 152.80],
        "resistance": [162.10, 164.00, 166.50],
        "last": 160.71,
    },
}


def _book(symbol: str) -> dict[str, Any]:
    key = symbol.upper()
    if key in MOCK_BOOK:
        return MOCK_BOOK[key]
    return {
        "bias": "震荡",
        "support": [0.97, 0.94, 0.90],
        "resistance": [1.03, 1.06, 1.10],
        "last": 1.0,
        "relative": True,
    }


def _levels(book: dict[str, Any], price: float | None) -> tuple[list[float], list[float], float]:
    last = float(price or book["last"])
    if book.get("relative"):
        support = [round(last * x, 4) for x in book["support"]]
        resistance = [round(last * x, 4) for x in book["resistance"]]
        return support, resistance, last
    return list(book["support"]), list(book["resistance"]), last


def build_mock_snapshot(
    symbol: str,
    *,
    sell: float | None = None,
    buy: float | None = None,
    spread_bps: float | None = None,
) -> dict[str, Any]:
    book = _book(symbol)
    mid = None
    if sell is not None and buy is not None:
        mid = (float(sell) + float(buy)) / 2.0
    support, resistance, last = _levels(book, mid)
    raw = render_mock_analysis(
        symbol,
        sell=sell,
        buy=buy,
        spread_bps=spread_bps,
        support=support,
        resistance=resistance,
        last=last,
        bias=book["bias"],
    )
    return {
        "symbol": symbol.upper(),
        "bias": book["bias"],
        "key_levels": {"support": support, "resistance": resistance},
        "summary": f"{MOCK_BANNER} {symbol.upper()} {book['bias']}",
        "raw_text": raw,
        "source": "mock",
        "updated_at": time.time(),
        "label": MOCK_BANNER,
    }


def render_mock_analysis(
    symbol: str,
    *,
    sell: float | None = None,
    buy: float | None = None,
    spread_bps: float | None = None,
    support: list[float] | None = None,
    resistance: list[float] | None = None,
    last: float | None = None,
    bias: str | None = None,
) -> str:
    book = _book(symbol)
    support = support or list(book["support"])
    resistance = resistance or list(book["resistance"])
    last = float(last or book["last"])
    bias = bias or book["bias"]
    if sell is None:
        sell = round(last * 0.999, 4)
    if buy is None:
        buy = round(last * 1.001, 4)
    if spread_bps is None:
        mid = (sell + buy) / 2.0
        spread_bps = ((buy - sell) / mid) * 10000.0 if mid else 0.0

    long_entry = round(resistance[0], 4)
    long_stop = round(support[0], 4)
    long_target = round(resistance[1], 4)
    short_entry = round(support[0], 4)
    short_stop = round(resistance[0], 4)
    short_target = round(support[1], 4)
    long_rr = _rr(long_entry, long_stop, long_target)
    short_rr = _rr(short_entry, short_stop, short_target, side="short")

    return "\n".join(
        [
            MOCK_BANNER,
            f"标的 {symbol.upper()} 现价参考 {last:.4f}，SELL {sell} / BUY {buy}。",
            "",
            "1. 偏向",
            f"{bias}。",
            "",
            "2. 关键位",
            f"支撑 {', '.join(f'{x:.4f}' for x in support)}。",
            f"阻力 {', '.join(f'{x:.4f}' for x in resistance)}。",
            f"失效位：多头看 {support[1]:.4f}，空头看 {resistance[1]:.4f}。",
            "",
            "3. 多方参考方案",
            f"入场 {long_entry:.4f} / 止损 {long_stop:.4f} / 目标 {long_target:.4f} / "
            f"盈亏比 {long_rr:.2f} / 保本胜率 {_be_winrate(long_rr):.1f}%。",
            "",
            "4. 空方参考方案",
            f"入场 {short_entry:.4f} / 止损 {short_stop:.4f} / 目标 {short_target:.4f} / "
            f"盈亏比 {short_rr:.2f} / 保本胜率 {_be_winrate(short_rr):.1f}%。",
            "",
            "5. 证伪条件",
            f"若价格放量跌破 {support[0]:.4f}，偏多与震荡假设削弱；"
            f"若放量站上 {resistance[0]:.4f} 且回踩不破，偏空假设削弱。",
            "",
            "6. 风险提示",
            f"当前点差 {spread_bps:.2f} bps。"
            + (" 点差高于 10 bps，滑点与来回成本上升。" if spread_bps > 10 else " 点差处于可观察区间。"),
            "若临近事件窗口或解禁供给，波动可能放大，仓位按 1% 预算收缩。",
        ]
    )


def _rr(entry: float, stop: float, target: float, side: str = "long") -> float:
    if side == "long":
        risk = entry - stop
        reward = target - entry
    else:
        risk = stop - entry
        reward = entry - target
    if risk <= 0:
        return 0.0
    return max(0.0, reward / risk)


def _be_winrate(rr: float) -> float:
    if rr <= 0:
        return 100.0
    return 100.0 / (1.0 + rr)


def iter_mock_tokens(text: str) -> list[str]:
    """Split demo text into small streaming chunks."""
    tokens: list[str] = []
    buf = ""
    for ch in text:
        buf += ch
        if ch in {"\n", "。", "；", "，", " ", "%"} or len(buf) >= 8:
            tokens.append(buf)
            buf = ""
    if buf:
        tokens.append(buf)
    return tokens
