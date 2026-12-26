"""Market data tests. No network: bars are fixtures and _fetch is replaced."""

import asyncio
import json
import math
import time
from dataclasses import replace

import pytest

from app import main
from app.cache import SnapshotCache, prewarm_cache
from app.config import load_settings
from app.grok import GrokClient, grok_client
from app.market_data import (
    MarketDataService,
    atr_wilder,
    berlin_label,
    build_summary,
    daily_summary,
    intraday_summary,
    names_match,
    parse_chart,
    realized_vol_pct,
    sma,
    vwap,
)
from app.prewarm import PrewarmService
from app.prompts import NO_KLINE_NOTE, SYSTEM_PROMPT, SYSTEM_PROMPT_NO_KLINE, build_analyze_user_prompt
from app.sse import parse_sse_events
from app.tier0 import build_tier0
from app.verifier import check_citations, check_level_sides, compute_plan, verify_plans
from app.watchlist import WatchlistStore

DAY = 86400


def bar(o, h, l, c, v=100, t=0, date="2026-12-24"):
    return {"t": t, "date": date, "o": o, "h": h, "l": l, "c": c, "v": v}


def chart(price=100.0, name="NVIDIA Corporation", count=60, **meta):
    """Bars with close = price, high = price + 1 and low = price - 1, so ATR is exactly 2."""
    now = time.time()
    bars = [
        bar(price, price + 1, price - 1, price, 1000, now - (count - i) * DAY, f"2026-10-{i:02d}")
        for i in range(count)
    ]
    return {
        "meta": {
            "longName": name, "instrumentType": "EQUITY", "currency": "USD",
            "regularMarketPrice": price, "regularMarketTime": now - 3 * 3600, **meta,
        },
        "bars": bars,
    }


def summary(data, symbol="NVDA", **kwargs):
    return build_summary(symbol, data, None, fetched_at=time.time() - 5, **kwargs)


# --- indicators, checked by hand ---


def test_atr_wilder():
    flat = [bar(10, 11, 9, 10) for _ in range(15)]
    assert atr_wilder(flat) == 2
    assert atr_wilder(flat[:14]) is None
    # One more session gaps up: TR = max(20-18, 20-10, 18-10) = 10, ATR = (2*13 + 10) / 14
    assert atr_wilder(flat + [bar(19, 20, 18, 19)]) == pytest.approx(36 / 14)


def test_realized_volatility():
    assert realized_vol_pct([100.0] * 21) == 0
    assert realized_vol_pct([100.0] * 20) is None
    # Returns alternate +-ln(1.1): mean 0, sample variance = 20 * ln(1.1)^2 / 19
    closes = [100.0 if i % 2 == 0 else 110.0 for i in range(21)]
    expected = math.log(1.1) * math.sqrt(20 / 19) * math.sqrt(252) * 100
    assert realized_vol_pct(closes) == pytest.approx(expected)


def test_sma_and_vwap():
    closes = [float(i) for i in range(1, 51)]
    assert sma(closes, 20) == 40.5
    assert sma(closes, 50) == 25.5
    assert sma(closes[:49], 50) is None
    # Typical prices 10 and 20 weighted 1:3
    assert vwap([bar(10, 11, 9, 10, 100), bar(20, 21, 19, 20, 300)]) == 17.5
    assert vwap([bar(10, 11, 9, 10, 0)]) is None


def test_daily_summary_swings_volume_and_unfinished_session():
    bars = [bar(i, i + 1, i - 1, i, 100) for i in range(10, 40)]
    bars[-1]["v"] = 250
    done = daily_summary(bars, last_complete=True)
    assert (done["swing_high_5d"], done["swing_low_5d"]) == (40, 34)
    assert (done["swing_high_20d"], done["swing_low_20d"]) == (40, 19)
    assert done["vol_ratio_20d"] == 2.5
    assert done["sma20"] == 29.5 and done["sma50"] is None
    assert done["prev_close"] == 38 and len(done["last_5_bars"]) == 5

    running = daily_summary(bars, last_complete=False)
    assert running["vol_ratio_20d"] is None
    assert running["sma20"] == 28.5
    assert running["swing_high_5d"] == 40


def test_intraday_summary_uses_the_latest_session_only():
    bars = [bar(50, 99, 1, 50, 9, 0, "2026-12-23"), bar(10, 11, 9, 10, 100), bar(20, 21, 19, 20, 300)]
    result = intraday_summary(bars, "2026-12-24")
    assert (result["session_high"], result["session_low"], result["session_vwap"]) == (21, 9, 17.5)
    assert intraday_summary(bars, "2026-12-22") is None


def test_parse_chart_drops_incomplete_rows():
    payload = {"chart": {"result": [{
        "meta": {"gmtoffset": -18000},
        "timestamp": [1798122600, 1798122900],
        "indicators": {"quote": [{"open": [1, None], "high": [2, 2], "low": [1, 1], "close": [2, 2], "volume": [None, 5]}]},
    }]}}
    parsed = parse_chart(payload)
    assert len(parsed["bars"]) == 1
    assert (parsed["bars"][0]["date"], parsed["bars"][0]["v"]) == ("2026-12-24", 0)
    assert parse_chart({"chart": {"result": None}}) is None


def test_berlin_label_winter_and_summer():
    assert berlin_label(1798135200) == "12-24 19:00 CET"
    assert berlin_label(1782151200) == "06-22 20:00 CEST"


# --- validation ---


def test_name_matching():
    assert names_match("ANT", "Anthropic, PBC", "Anthropic")
    assert not names_match("ANT", "Aragon USD", "Anthropic")
    assert names_match("SPCX", "Space Exploration Technologies Corp.", "SpaceX")
    assert not names_match("SPCX", "The SPAC and New Issue ETF", "SpaceX")
    assert names_match("MSTR", "Strategy Inc", None)
    assert not names_match("MU", "Marvell Technology, Inc.", None)
    assert names_match("RKLB", "Rocket Lab Corporation", "Rocket Lab")
    assert not names_match("RKLB", "Other Lithium Inc", "Rocket Lab")


def test_valid_summary():
    result = summary(chart(), live_mid=100.5, live_spread=0.1)
    assert result["status"] == "ok"
    assert result["daily"]["atr14"] == 2 and result["daily"]["atr14_pct"] == 2
    assert result["atr_spread_ratio"] == 20
    assert result["source"] == "Yahoo Finance" and result["as_of_cet"].endswith(("CET", "CEST"))


@pytest.mark.parametrize(
    ("data", "kwargs", "status", "reason"),
    [
        (chart(price=100), {"live_mid": 157.0}, "mismatch", "偏差超过 20%"),
        (chart(name="Aragon USD", instrumentType="CRYPTOCURRENCY"), {"symbol": "ANT"}, "mismatch", "其他标的"),
        (chart(currency="EUR"), {}, "mismatch", "不是美元"),
        (chart(regularMarketTime=time.time() - 30 * DAY), {}, "unavailable", "停止更新"),
        (chart(count=1), {}, "unavailable", "数量不足"),
    ],
)
def test_rejected_data_carries_no_numbers(data, kwargs, status, reason):
    result = summary(data, **kwargs)
    assert result["status"] == status and reason in result["reason"]
    assert result["daily"] is None and result["intraday"] is None


# --- service ---


def live_service(monkeypatch, fetch):
    service = MarketDataService(replace(load_settings(), xai_api_key="test", mock_mode_flag=False))
    monkeypatch.setattr(service, "_fetch", fetch)
    return service


def test_concurrent_requests_share_one_download_and_are_cached(monkeypatch):
    calls = []

    async def fetch(symbol, interval):
        calls.append(interval)
        await asyncio.sleep(0.01)
        return chart()

    service = live_service(monkeypatch, fetch)

    async def run():
        results = await asyncio.gather(*(service.get("nvda") for _ in range(5)))
        results.append(await service.get("NVDA"))
        return results

    assert {r["status"] for r in asyncio.run(run())} == {"ok"}
    assert sorted(calls) == ["1d", "5m"]
    assert "NVDA" in service.ages()


def test_missing_ticker_is_negative_cached(monkeypatch):
    calls = []

    async def fetch(symbol, interval):
        calls.append(interval)
        raise LookupError("无公开K线")

    service = live_service(monkeypatch, fetch)

    async def run():
        return [await service.get("PRIVATE"), await service.get("PRIVATE")]

    assert [r["reason"] for r in asyncio.run(run())] == ["无公开K线"] * 2
    assert len(calls) == 2


def test_slow_download_does_not_block_the_click_path(monkeypatch):
    async def fetch(symbol, interval):
        await asyncio.sleep(0.2)
        return chart()

    service = live_service(monkeypatch, fetch)

    async def run():
        first = await service.get("NVDA", max_wait=0.02)
        await asyncio.sleep(0.3)
        return first, await service.get("NVDA", max_wait=0.02)

    first, second = asyncio.run(run())
    assert first["reason"] == "公开行情获取超时" and second["status"] == "ok"


def test_mock_mode_never_downloads(monkeypatch):
    service = MarketDataService(load_settings())

    async def fetch(symbol, interval):
        raise AssertionError("network used in mock mode")

    monkeypatch.setattr(service, "_fetch", fetch)
    assert asyncio.run(service.get("NVDA"))["status"] == "unavailable"


# --- verifier ---


def test_stop_distance_against_atr():
    narrow, wide = "止损偏窄（<0.4×ATR），易被日内噪音扫出", "止损偏宽（>3×ATR）"
    assert narrow in compute_plan("long", 100, 99.3, 102, atr14=2)["warnings"]
    assert compute_plan("long", 100, 99.2, 102, atr14=2)["warnings"] == []
    assert compute_plan("short", 100, 106, 90, atr14=2)["warnings"] == []
    assert wide in compute_plan("short", 100, 106.1, 90, atr14=2)["warnings"]


def test_mislabelled_atr_multiple_is_flagged():
    text = "3. 多方参考方案\n入场：158.78（VWAP）\n止损：152.64（入场-{}×ATR）\n目标：169.38（现价+1×ATR）"
    wrong = verify_plans(text.format("1"), atr14=12.2872)["long"]
    assert wrong["stop_atr"] == 0.5
    assert wrong["warnings"] == ["止损文字标注 1×ATR，按价格实际为 0.50×ATR"]
    assert verify_plans(text.format("0.5"), atr14=12.2872)["long"]["warnings"] == []


def test_indicator_names_are_not_read_as_prices():
    text = """3. 多方参考方案
- 入场：回踩 SMA20 209.30（20日均线）
- 止损：205.10（入场下方 0.5×ATR）
- 目标：20日高点 220.74
4. 空方参考方案
- 入场：217.51（5日高点）
- 止损：1.5倍ATR 处 224.00
- 目标：ATR(14) 下方 204.00"""
    result = verify_plans(text)
    assert [result["long"][k] for k in ("entry", "stop", "target")] == [209.3, 205.1, 220.74]
    assert [result["short"][k] for k in ("entry", "stop", "target")] == [217.51, 224.0, 204.0]


# --- prompt, prewarm and stream ---


def prompt_for(kline):
    return build_analyze_user_prompt(
        symbol="NVDA", sell=99.95, buy=100.05, timeframe=None, change_pct=None,
        tier0=build_tier0(99.95, 100.05), cached=None, kline=kline,
    )


def test_prompt_uses_only_validated_bars():
    good = prompt_for(summary(chart(), live_mid=100))
    for part in ("20日高低点: 101.00 / 99.00", "ATR(14): 2.00（2.00%）", "SMA20: 100.00", "101.00（20日高点）", "102.00（现价+1×ATR）", "候选价位，现价下方", "0.5×ATR=1.00"):
        assert part in good
    bad = prompt_for(summary(chart(price=300), live_mid=100))
    assert "不可用（K线现价与 Trading 212 报价偏差超过 20%）" in bad
    assert "300" not in bad and "ATR(14)" not in bad and "候选价位" not in bad
    assert NO_KLINE_NOTE in SYSTEM_PROMPT_NO_KLINE and NO_KLINE_NOTE not in SYSTEM_PROMPT


def test_citations_are_checked_against_real_levels():
    levels = {"5日高点": 145.93, "20日低点": 118.25, "SMA20": 137.58}
    text = "阻力：145.93（5日高点）\n失效位：137.6（SMA20）\n目标：130.71（20日低点附近）\n入场：140.1（SMA20上方）"
    assert check_citations(text, levels) == ["20日低点标为 130.71，实际 118.25"]
    assert check_citations("支撑：87.19（现价-5倍点差）", None) == []
    assert check_citations("支撑：87.19（中间价-1×ATR）", None) == ["没有K线却引用了技术指标"]


def test_support_above_the_price_is_flagged():
    text = "2. 关键位\n- 支撑：142.38（VWAP），140.81（前收）\n- 阻力：145.93（5日高点）\n3. 多方参考方案\n入场：1"
    assert check_level_sides(text, 141.86) == ["支撑 142.38 高于现价"]
    assert check_level_sides(text, 150) == ["阻力 145.93 低于现价"]


def test_prewarm_from_bars_needs_no_model(monkeypatch):
    async def fetch(symbol, interval):
        return chart()

    service = live_service(monkeypatch, fetch)
    grok = GrokClient(service.cfg)

    async def complete(_payload):
        raise AssertionError("model called")

    monkeypatch.setattr(grok, "_complete", complete)
    cache = SnapshotCache()
    prewarm = PrewarmService(
        cache=cache, quotes=SnapshotCache(), market=service, client=grok,
        cfg=service.cfg, watchlist=WatchlistStore(["NVDA"]),
    )
    asyncio.run(prewarm.run_once())
    snap = cache.get("NVDA")
    assert snap["source"] == "local-kline" and snap["anchor_mid"] == 100
    assert "20日区间 99.00–101.00" in snap["raw_text"] and "未联网，不含近24小时新闻" in snap["raw_text"]


def stream_events(client, **body):
    with client.stream("POST", "/api/analyze/stream", json=body) as response:
        raw = "".join(response.iter_text())
    return [(name, json.loads(data)) for name, data in parse_sse_events(raw)]


def test_stream_event_order_and_atr_check(client, monkeypatch):
    seen = {}

    async def get(symbol, **kwargs):
        return build_summary("NVDA", chart(), None, fetched_at=time.time(),
                             live_mid=kwargs.get("live_mid"), live_spread=kwargs.get("live_spread"))

    async def stream_analysis(**kwargs):
        seen.update(kwargs)
        yield "3. 多方参考方案\n入场：100.00\n止损：99.50\n目标：102.00\n"
        yield "4. 空方参考方案\n入场：101.00\n止损：102.00\n目标：99.00\n"

    monkeypatch.setattr(main.market_data, "get", get)
    monkeypatch.setattr(grok_client, "stream_analysis", stream_analysis)
    prewarm_cache.set("NVDA", {"raw_text": "预热", "anchor_mid": 100})
    events = stream_events(client, symbol="NVDA", sell=99.95, buy=100.05)
    names = [name for name, _ in events]
    assert names == ["meta", "tier0", "kline", "cached_snapshot", "delta", "delta", "plan_check", "done"]
    data = dict(events)
    assert data["kline"]["atr_spread_ratio"] == 20
    assert seen["kline"]["status"] == "ok"
    assert any("0.4×ATR" in w for w in data["plan_check"]["long"]["warnings"])
    assert data["plan_check"]["short"]["warnings"] == []


def test_kline_endpoint_and_health_in_mock_mode(client):
    assert client.get("/api/kline/nvda").json()["status"] == "unavailable"
    assert client.get("/api/kline/NVDA?live_mid=-1").status_code == 422
    health = client.get("/health").json()
    assert health["market_data_enabled"] is False and health["kline_cache_ages"] == {}
