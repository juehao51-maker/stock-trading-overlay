"""Real daily and 5-minute candles from Yahoo Finance's public chart API, plus indicators.

Every number returned here comes from downloaded bars. When the instrument, currency or price does not
match what Trading 212 shows, the bars are rejected and no indicator is returned.
"""

from __future__ import annotations

import asyncio
import logging
import math
import re
import statistics
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from .config import Settings, settings
from .watchlist import TICKER_META

logger = logging.getLogger("t212.market")

SOURCE = "Yahoo Finance"
DELAY_NOTE = "公开行情，可能延迟"
HOSTS = ("https://query1.finance.yahoo.com", "https://query2.finance.yahoo.com")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "application/json",
}
RANGES = {"1d": "3mo", "5m": "5d"}
PRICE_MISMATCH_PCT = 20.0
NEGATIVE_TTL_SEC = 300.0
CLOSED_MARKET_TTL_SEC = 600.0
# On the click path, bars up to this old are served at once while a refresh runs in the background.
SERVE_STALE_SEC = 900.0
MAX_QUOTE_AGE_SEC = 7 * 86400
CLICK_WAIT_SEC = 2.5

# Listed names that share no word with the name Trading 212 shows.
NAME_ALIASES = {"SPCX": "Space Exploration Technologies"}
_GENERIC_NAME_WORDS = {
    "the", "inc", "corp", "corporation", "company", "limited", "ltd", "plc", "pbc", "group", "holdings",
    "holding", "class", "technology", "technologies", "research", "energy", "metals", "common", "stock",
}


def berlin_label(epoch: float, fmt: str = "%m-%d %H:%M") -> str:
    """Format in Berlin time. Windows has no tz database, so apply the EU summer-time rule directly."""
    moment = datetime.fromtimestamp(epoch, timezone.utc)

    def last_sunday(month: int) -> datetime:
        day = datetime(moment.year, month, 31, 1, tzinfo=timezone.utc)
        return day - timedelta(days=(day.weekday() + 1) % 7)

    summer = last_sunday(3) <= moment < last_sunday(10)
    local = moment + timedelta(hours=2 if summer else 1)
    return f"{local.strftime(fmt)} {'CEST' if summer else 'CET'}"


def _r(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


# --- indicators -----------------------------------------------------------------------------------


def atr_wilder(bars: list[dict[str, Any]], period: int = 14) -> float | None:
    if len(bars) < period + 1:
        return None
    ranges = [
        max(b["h"] - b["l"], abs(b["h"] - a["c"]), abs(b["l"] - a["c"]))
        for a, b in zip(bars, bars[1:])
    ]
    atr = sum(ranges[:period]) / period
    for value in ranges[period:]:
        atr = (atr * (period - 1) + value) / period
    return atr


def realized_vol_pct(closes: list[float], period: int = 20) -> float | None:
    """Annualised standard deviation of the last `period` daily log returns, in percent."""
    if len(closes) < period + 1:
        return None
    window = closes[-(period + 1) :]
    returns = [math.log(b / a) for a, b in zip(window, window[1:])]
    return statistics.stdev(returns) * math.sqrt(252) * 100


def sma(closes: list[float], period: int) -> float | None:
    return sum(closes[-period:]) / period if len(closes) >= period else None


def vwap(bars: list[dict[str, Any]]) -> float | None:
    volume = sum(b["v"] for b in bars)
    if volume <= 0:
        return None
    return sum((b["h"] + b["l"] + b["c"]) / 3 * b["v"] for b in bars) / volume


def _pct_change(closes: list[float], days: int) -> float | None:
    return (closes[-1] / closes[-1 - days] - 1) * 100 if len(closes) > days else None


def daily_summary(bars: list[dict[str, Any]], last_complete: bool) -> dict[str, Any] | None:
    """Volatility, averages and volume use finished sessions only; highs and lows include today."""
    done = bars if last_complete else bars[:-1]
    if len(done) < 2:
        return None
    last = bars[-1]
    closes = [b["c"] for b in done]
    atr = atr_wilder(done)
    prior_volumes = [b["v"] for b in done[-21:-1]]
    avg_volume = sum(prior_volumes) / 20 if len(prior_volumes) == 20 else None

    def extreme(days: int, key: str) -> float | None:
        if len(bars) < days:
            return None
        values = [b[key] for b in bars[-days:]]
        return _r(max(values) if key == "h" else min(values))

    return {
        "bar_count": len(bars),
        "last_bar_date": last["date"],
        "last_bar_complete": last_complete,
        "prev_close": _r(bars[-2]["c"]),
        "last_open": _r(last["o"]),
        "last_high": _r(last["h"]),
        "last_low": _r(last["l"]),
        "last_close": _r(last["c"]),
        "last_volume": last["v"],
        "avg_vol_20d": round(avg_volume) if avg_volume else None,
        "vol_ratio_20d": _r(done[-1]["v"] / avg_volume, 2) if avg_volume and last_complete else None,
        "atr14": _r(atr),
        "atr14_pct": _r(atr / closes[-1] * 100, 2) if atr else None,
        "realized_vol_20d_pct": _r(realized_vol_pct(closes), 1),
        "sma20": _r(sma(closes, 20)),
        "sma50": _r(sma(closes, 50)),
        "return_5d_pct": _r(_pct_change([b["c"] for b in bars], 5), 2),
        "return_20d_pct": _r(_pct_change([b["c"] for b in bars], 20), 2),
        "swing_high_5d": extreme(5, "h"),
        "swing_low_5d": extreme(5, "l"),
        "swing_high_20d": extreme(20, "h"),
        "swing_low_20d": extreme(20, "l"),
        "last_5_bars": [
            {"date": b["date"], **{k: _r(b[k]) for k in "ohlc"}, "v": b["v"]} for b in bars[-5:]
        ],
    }


def intraday_summary(bars: list[dict[str, Any]], session_date: str) -> dict[str, Any] | None:
    session = [b for b in bars if b["date"] == session_date]
    if not session:
        return None
    last = session[-1]
    return {
        "session_date": session_date,
        "intraday_last_time": datetime.fromtimestamp(last["t"], timezone.utc).isoformat(),
        "intraday_last_cet": berlin_label(last["t"]),
        "last_price": _r(last["c"]),
        "session_high": _r(max(b["h"] for b in session)),
        "session_low": _r(min(b["l"] for b in session)),
        "session_vwap": _r(vwap(session)),
        "last_6_bars_5m": [
            {"time": berlin_label(b["t"], "%H:%M"), **{k: _r(b[k]) for k in "ohlc"}, "v": b["v"]}
            for b in session[-6:]
        ],
    }


# --- parsing and validation -----------------------------------------------------------------------


def parse_chart(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return {meta, bars}; rows with a missing price are dropped, never filled in."""
    results = (payload.get("chart") or {}).get("result") or []
    if not results:
        return None
    result = results[0]
    meta = result.get("meta") or {}
    offset = int(meta.get("gmtoffset") or 0)
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    columns = [quote.get(k) or [] for k in ("open", "high", "low", "close", "volume")]
    bars = []
    for stamp, o, h, l, c, v in zip(result.get("timestamp") or [], *columns):
        if None in (o, h, l, c) or min(o, h, l, c) <= 0:
            continue
        date = datetime.fromtimestamp(stamp + offset, timezone.utc).strftime("%Y-%m-%d")
        bars.append({"t": stamp, "date": date, "o": o, "h": h, "l": l, "c": c, "v": int(v or 0)})
    return {"meta": meta, "bars": bars}


def _name_words(name: str | None) -> set[str]:
    words = re.findall(r"[a-z0-9]+", (name or "").lower())
    return {w for w in words if len(w) >= 2 and w not in _GENERIC_NAME_WORDS}


def names_match(symbol: str, listed_name: str, company_name: str | None) -> bool:
    """True when the listed name shares a distinctive word with any name known for the ticker."""
    known = TICKER_META.get(symbol, (None, None))[0]
    expected = [_name_words(name) for name in (known, NAME_ALIASES.get(symbol)) if name]
    if not expected:
        expected = [_name_words(company_name)]
    expected = [words for words in expected if words]
    return not expected or any(words & _name_words(listed_name) for words in expected)


def _unavailable(symbol: str, reason: str, status: str = "unavailable", **extra: Any) -> dict[str, Any]:
    return {
        "status": status,
        "symbol": symbol,
        "source": SOURCE,
        "matched_name": None,
        "as_of": None,
        "as_of_cet": None,
        "age_sec": None,
        "daily": None,
        "intraday": None,
        "atr_spread_ratio": None,
        "reason": reason,
        **extra,
    }


def build_summary(
    symbol: str,
    daily: dict[str, Any],
    intraday: dict[str, Any] | None,
    *,
    fetched_at: float,
    company_name: str | None = None,
    live_mid: float | None = None,
    live_spread: float | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    now = now or time.time()
    meta, bars = daily["meta"], daily["bars"]
    name = str(meta.get("longName") or meta.get("shortName") or "").strip()
    if meta.get("instrumentType") not in ("EQUITY", "ETF") or not names_match(symbol, name, company_name):
        return _unavailable(symbol, f"公开行情中的 {symbol} 是其他标的，已跳过", "mismatch", matched_name=name)
    if meta.get("currency") != "USD":
        return _unavailable(symbol, "公开行情不是美元计价，已跳过", "mismatch", matched_name=name)

    as_of = float(meta.get("regularMarketTime") or 0)
    if not bars or now - as_of > MAX_QUOTE_AGE_SEC:
        return _unavailable(symbol, "公开行情已停止更新", matched_name=name)
    price = float(meta.get("regularMarketPrice") or bars[-1]["c"])
    if live_mid and abs(price - live_mid) / live_mid * 100 > PRICE_MISMATCH_PCT:
        return _unavailable(
            symbol, "K线现价与 Trading 212 报价偏差超过 20%", "mismatch", matched_name=name
        )

    regular = (meta.get("currentTradingPeriod") or {}).get("regular") or {}
    start, end = float(regular.get("start") or 0), float(regular.get("end") or 0)
    # Early closes keep the normal end time in some responses, so a quote that stopped long ago also counts.
    session_open = start <= now < end and now - as_of < 1800
    summary = daily_summary(bars, last_complete=not session_open)
    if not summary:
        return _unavailable(symbol, "公开日K数量不足", matched_name=name)
    atr = summary["atr14"]
    session = [b["t"] for b in intraday["bars"] if b["date"] == bars[-1]["date"]] if intraday else []
    # A regular session spans 6.5 hours; half days make the volume ratio look low.
    short_session = bool(session) and not session_open and session[-1] - session[0] < 5 * 3600
    return {
        "status": "ok",
        "symbol": symbol,
        "source": SOURCE,
        "matched_name": name,
        "as_of": as_of,
        "as_of_cet": berlin_label(as_of),
        "session_open": session_open,
        "short_session": short_session,
        "age_sec": round(max(0.0, now - fetched_at), 1),
        "last_price": _r(price),
        "daily": summary,
        "intraday": intraday_summary(intraday["bars"], bars[-1]["date"]) if intraday else None,
        "atr_spread_ratio": round(atr / live_spread, 1) if atr and live_spread and live_spread > 0 else None,
        "reason": None,
        "delay_note": DELAY_NOTE,
    }


# --- service --------------------------------------------------------------------------------------


class MarketDataService:
    def __init__(self, cfg: Settings | None = None) -> None:
        self.cfg = cfg or settings
        self._parts: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
        self._failed: dict[tuple[str, str], tuple[float, str]] = {}
        self._inflight: dict[str, asyncio.Task[None]] = {}

    @property
    def enabled(self) -> bool:
        return self.cfg.enable_market_data and not self.cfg.mock_mode

    def ages(self) -> dict[str, float]:
        now = time.time()
        return {sym: round(now - at, 1) for (sym, part), (at, _) in self._parts.items() if part == "1d"}

    def clear(self) -> None:
        self._parts.clear()
        self._failed.clear()

    def _ttl(self, interval: str, chart: dict[str, Any], now: float) -> float:
        if interval == "1d":
            return self.cfg.market_data_daily_ttl_sec
        regular = (chart["meta"].get("currentTradingPeriod") or {}).get("regular") or {}
        trading = float(regular.get("start") or 0) <= now < float(regular.get("end") or 0) + 900
        ttl = self.cfg.market_data_intraday_ttl_sec
        return ttl if trading else max(ttl, CLOSED_MARKET_TTL_SEC)

    def _due(self, symbol: str) -> list[str]:
        now = time.time()
        due = []
        for interval in RANGES:
            key = (symbol, interval)
            stored, failed = self._parts.get(key), self._failed.get(key)
            if stored and now - stored[0] < self._ttl(interval, stored[1], now):
                continue
            if failed and now - failed[0] < NEGATIVE_TTL_SEC:
                continue
            due.append(interval)
        return due

    async def _fetch(self, symbol: str, interval: str) -> dict[str, Any]:
        params = {"interval": interval, "range": RANGES[interval]}
        problem = "公开行情连接失败"
        async with httpx.AsyncClient(headers=HEADERS, timeout=self.cfg.market_data_timeout_sec) as client:
            for host in HOSTS:
                try:
                    response = await client.get(
                        f"{host}/v8/finance/chart/{symbol.replace('.', '-')}", params=params
                    )
                    if response.status_code == 404:
                        raise LookupError("无公开K线")
                    response.raise_for_status()
                    chart = parse_chart(response.json())
                    if chart is None:
                        raise LookupError("无公开K线")
                    return chart
                except httpx.HTTPStatusError as exc:
                    problem = f"公开行情返回 HTTP {exc.response.status_code}"
                except (httpx.HTTPError, ValueError):
                    pass
        raise ConnectionError(problem)

    async def _refresh(self, symbol: str, intervals: list[str]) -> None:
        async def one(interval: str) -> None:
            key = (symbol, interval)
            try:
                self._parts[key] = (time.time(), await self._fetch(symbol, interval))
                self._failed.pop(key, None)
            except Exception as exc:  # noqa: BLE001 - market data is optional
                known = isinstance(exc, (LookupError, ConnectionError))
                self._failed[key] = (time.time(), str(exc) if known else "公开行情解析失败")
                logger.warning("market data %s %s failed: %r", symbol, interval, exc)

        try:
            await asyncio.gather(*(one(interval) for interval in intervals))
        finally:
            self._inflight.pop(symbol, None)

    def _ensure(self, symbol: str) -> asyncio.Task[None] | None:
        """Start a refresh if one is due; concurrent callers share the same task."""
        task = self._inflight.get(symbol)
        if task is None and (due := self._due(symbol)):
            task = self._inflight[symbol] = asyncio.create_task(self._refresh(symbol, due))
        return task

    async def get(
        self,
        symbol: str,
        *,
        company_name: str | None = None,
        live_mid: float | None = None,
        live_spread: float | None = None,
        max_wait: float | None = None,
    ) -> dict[str, Any]:
        """Summary for one symbol. With max_wait, slow downloads finish in the background instead."""
        key = symbol.strip().upper()
        if not self.enabled:
            return _unavailable(key, "演示模式不读取公开K线" if self.cfg.mock_mode else "K线功能已关闭")
        if not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,11}", key):
            return _unavailable(key, "无公开K线")

        task = self._ensure(key)
        stored = self._parts.get((key, "1d"))
        usable_now = stored and time.time() - stored[0] < SERVE_STALE_SEC and (key, "5m") in self._parts
        if task and not (max_wait is not None and usable_now):
            await asyncio.wait({task}, timeout=max_wait)

        stored = self._parts.get((key, "1d"))
        if not stored:
            failed = self._failed.get((key, "1d"))
            return _unavailable(key, failed[1] if failed else "公开行情获取超时")
        intraday = self._parts.get((key, "5m"))
        return build_summary(
            key,
            stored[1],
            intraday[1] if intraday else None,
            fetched_at=stored[0],
            company_name=company_name,
            live_mid=live_mid,
            live_spread=live_spread,
        )

    async def prefetch(self, symbols: list[str], concurrency: int = 4) -> None:
        if not self.enabled:
            return
        gate = asyncio.Semaphore(concurrency)

        async def one(symbol: str) -> None:
            async with gate:
                await self.get(symbol)

        await asyncio.gather(*(one(symbol) for symbol in symbols))


market_data = MarketDataService()


def named_levels(kline: dict[str, Any]) -> dict[str, float]:
    """Real prices in the bars, under the names the model must quote."""
    daily, intraday = kline["daily"], kline["intraday"] or {}
    levels = {
        "5日高点": daily["swing_high_5d"],
        "5日低点": daily["swing_low_5d"],
        "20日高点": daily["swing_high_20d"],
        "20日低点": daily["swing_low_20d"],
        "SMA20": daily["sma20"],
        "SMA50": daily["sma50"],
        "前收": daily["prev_close"],
        "当日高点": intraday.get("session_high"),
        "当日低点": intraday.get("session_low"),
        "VWAP": intraday.get("session_vwap"),
    }
    return {name: price for name, price in levels.items() if price is not None}


def candidate_levels(kline: dict[str, Any], mid: float) -> list[tuple[str, float]]:
    """Named levels plus ATR steps around the live price, from high to low."""
    levels = named_levels(kline)
    atr = kline["daily"]["atr14"]
    if atr:
        for step in (0.25, 0.5, 1, 1.5, 2):
            levels[f"现价+{step:g}×ATR"] = mid + atr * step
            if mid - atr * step > 0:
                levels[f"现价-{step:g}×ATR"] = mid - atr * step
    return sorted(levels.items(), key=lambda item: -item[1])


def kline_text(kline: dict[str, Any]) -> str:
    """Compact text of a validated summary, shared by the prompt and the prewarm context."""
    daily = kline["daily"]

    def n(value: float | None, suffix: str = "") -> str:
        return "无" if value is None else f"{value:.2f}{suffix}"

    lines = [
        f"数据: {kline['matched_name']}，截至 {kline['as_of_cet']}（{'盘中' if kline['session_open'] else '已收盘'}）",
        f"5日高低点: {n(daily['swing_high_5d'])} / {n(daily['swing_low_5d'])}",
        f"20日高低点: {n(daily['swing_high_20d'])} / {n(daily['swing_low_20d'])}",
        f"SMA20: {n(daily['sma20'])}，SMA50: {n(daily['sma50'])}",
        f"ATR(14): {n(daily['atr14'])}（{n(daily['atr14_pct'], '%')}）",
        f"20日年化波动率: {n(daily['realized_vol_20d_pct'], '%')}",
        f"涨跌: 5日 {n(daily['return_5d_pct'], '%')}，20日 {n(daily['return_20d_pct'], '%')}",
        f"量比（相对20日均量）: {n(daily['vol_ratio_20d'])}{'（当日为短交易日）' if kline['short_session'] else ''}",
        "最近5根日K（开/高/低/收/量）:",
    ]
    lines += [
        f"  {b['date']} {n(b['o'])}/{n(b['h'])}/{n(b['l'])}/{n(b['c'])}/{b['v']}" for b in daily["last_5_bars"]
    ]
    intraday = kline["intraday"]
    if intraday:
        lines.append(
            f"当日5m（{intraday['session_date']}）: 高 {n(intraday['session_high'])}，"
            f"低 {n(intraday['session_low'])}，VWAP {n(intraday['session_vwap'])}"
        )
        lines.append(
            "最近6根5m收盘: "
            + "，".join(f"{b['time'].split()[0]} {n(b['c'])}" for b in intraday["last_6_bars_5m"])
        )
    return "\n".join(lines)


def local_prewarm_text(kline: dict[str, Any], price: float) -> str:
    """Prewarm context computed from the bars, with no model call."""
    daily = kline["daily"]
    lines = [
        "未联网，不含近24小时新闻。",
        "**关键价位**",
    ]
    for label, high, low in (
        ("5日区间", daily["swing_high_5d"], daily["swing_low_5d"]),
        ("20日区间", daily["swing_high_20d"], daily["swing_low_20d"]),
    ):
        if high is not None and high > low:
            position = (price - low) / (high - low) * 100
            where = "上破区间" if position > 100 else "下破区间" if position < 0 else f"现价位于 {position:.0f}% 处"
            lines.append(f"- {label} {low:.2f}–{high:.2f}，{where}")
    averages = [
        f"{'高于' if price >= daily[key] else '低于'} {label} {daily[key]:.2f}"
        for key, label in (("sma20", "SMA20"), ("sma50", "SMA50"))
        if daily[key] is not None
    ]
    if averages:
        lines.append("- 现价" + "，".join(averages))
    intraday = kline["intraday"]
    if intraday and intraday["session_vwap"] is not None:
        lines.append(f"- {intraday['session_date'][5:]} VWAP {intraday['session_vwap']:.2f}")
    lines.append("**波动与量能**")
    if daily["atr14"] is not None:
        lines.append(f"- ATR(14) {daily['atr14']:.2f}（{daily['atr14_pct']:.1f}%）")
    if daily["realized_vol_20d_pct"] is not None:
        lines.append(f"- 20日年化波动率 {daily['realized_vol_20d_pct']:.0f}%")
    if daily["vol_ratio_20d"] is not None:
        note = "（短交易日）" if kline["short_session"] else ""
        lines.append(f"- 量比 {daily['vol_ratio_20d']:.2f}{note}")
    return "\n".join(lines)
