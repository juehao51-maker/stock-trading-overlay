import asyncio
import json
import time
from dataclasses import replace

import pytest

from app import main
from app.cache import SnapshotCache, live_quotes, prewarm_cache, stream_cache
from app.config import load_settings
from app.grok import GrokClient, grok_client
from app.prewarm import PrewarmService
from app.prompts import PREWARM_PROMPT, SYSTEM_PROMPT, build_analyze_user_prompt, build_prewarm_user_prompt
from app.sse import parse_sse_events
from app.tier0 import build_tier0
from app.verifier import check_prewarm_context, compute_plan, verify_plans
from app.watchlist import WatchlistStore, describe_asset

T34U_TEXT = """1. 偏向
   - 震荡 65%，偏空 25%，偏多 10%
2. 关键位
   - 支撑：156.40、155.90、155.30
3. 多方参考方案
   - 入场：156.60附近
   - 止损：155.20
   - 目标：158.20
   - 盈亏比：1:2.1
   - 保本胜率：52%
4. 空方参考方案
   - 入场：157.70附近
   - 止损：158.50
   - 目标：155.80
   - 盈亏比：1:2.3
   - 保本胜率：48%
5. 证伪条件
   - 放量收盘上破158.90
6. 风险提示
   - 当前点差5.72 bps
"""


def _stream(client, **body):
    with client.stream("POST", "/api/analyze/stream", json=body) as response:
        assert response.status_code == 200
        raw = "".join(response.iter_text())
    return [(name, json.loads(data)) for name, data in parse_sse_events(raw)]


def _event(events, name):
    return next((data for event, data in events if event == name), None)


@pytest.fixture()
def quiet_client(client, monkeypatch):
    """API client whose on-demand refresh is recorded instead of run."""
    asked = []
    monkeypatch.setattr(main.prewarm_service, "request_refresh", asked.append)
    client.refresh_requests = asked
    return client


@pytest.fixture()
def fake_model(monkeypatch):
    seen = {}

    async def stream_analysis(**kwargs):
        seen.update(kwargs)
        for line in T34U_TEXT.splitlines(keepends=True):
            yield line

    monkeypatch.setattr(grok_client, "stream_analysis", stream_analysis)
    return seen


def test_t34u_long_and_short_math():
    result = verify_plans(T34U_TEXT, 157.09)
    assert (result["long"]["rr"], result["long"]["breakeven_win_pct"]) == (1.14, 46.7)
    assert (result["short"]["rr"], result["short"]["breakeven_win_pct"]) == (2.38, 29.6)
    assert result["long"]["warnings"] == result["short"]["warnings"] == []


def test_entry_far_from_live_price_warns():
    result = verify_plans(T34U_TEXT, 87.445)
    assert "入场价偏离现价 >15%" in result["long"]["warnings"]
    assert result["long"]["entry_deviation_pct"] == 79.1


def test_plan_parsing_formats():
    text = """**3. 多方参考方案**
- **入场**：回踩 $156.40-156.80 附近
- **止损**: $155.20
- 目标1：1,158.20，目标2：1,160
### 4. 空方参考方案
入场 157.70 / 止损 158.50 / 目标 155.80 / 盈亏比 9
**5. 证伪条件**
入场 1 / 止损 2 / 目标 3"""
    result = verify_plans(text)
    assert (result["long"]["entry"], result["long"]["stop"], result["long"]["target"]) == (156.6, 155.2, 1158.2)
    assert result["short"]["rr"] == 2.38


def test_stop_inside_the_spread_warns():
    assert "止损距离不足 3 倍点差" in compute_plan("long", 157.12, 157.03, 157.28, 157.09, 0.1)["warnings"]
    assert compute_plan("long", 157.10, 156.80, 157.70, 157.09, 157.14 - 157.04)["warnings"] == []


def test_inverted_and_missing_plans():
    inverted = compute_plan("long", 100, 101, 105)
    assert inverted["rr"] is None and "止损方向错误" in inverted["warnings"]
    missing = verify_plans("3. 多方参考方案\n不适用\n4. 空方参考方案\n入场：10")
    assert missing["long"]["status"] == missing["short"]["status"] == "missing"


def test_mismatch_guard_rules():
    anchored = {"raw_text": "支撑 156.40，阻力 158.20", "anchor_mid": 157.09}
    assert check_prewarm_context(anchored, 157.5) is None
    assert "偏离超过 20%" in check_prewarm_context(anchored, 87.445)
    assert "偏离超过 20%" in check_prewarm_context({"raw_text": "支撑 156.40、155.90，点差7.8 bps"}, 87.445)
    assert "其他资产" in check_prewarm_context({"raw_text": "Aragon治理提案进入投票"}, None)
    assert check_prewarm_context({"raw_text": "标的为 Anthropic，非 Aragon 加密货币"}, 157) is None
    assert check_prewarm_context(anchored, 157, age_sec=3600) == "预热内容已过期"
    assert check_prewarm_context(None, 157) is None


def test_stream_never_overwrites_prewarm(quiet_client, fake_model):
    prewarm_cache.set("ANT", {"raw_text": "预热：支撑 156.40，阻力 158.20", "anchor_mid": 157.09, "web_search": True})
    events = _stream(quiet_client, symbol="ANT", company_name="Anthropic", sell=157.04, buy=157.14)
    names = [name for name, _ in events]
    assert names.index("delta") < names.index("plan_check") < names.index("done")
    assert _event(events, "cached_snapshot")["ignored_mismatch"] is False
    assert fake_model["cached"]["raw_text"].startswith("预热")
    assert fake_model["company_name"] == "Anthropic"

    snap = quiet_client.get("/api/snapshot/ANT").json()
    assert snap["snapshot"]["raw_text"].startswith("预热")
    assert snap["stream_snapshot"]["raw_text"] == T34U_TEXT
    assert snap["stream_snapshot"]["plan_check"]["long"]["rr"] == 1.14
    assert live_quotes.get("ANT")["mid"] == pytest.approx(157.09)


def test_mismatched_prewarm_is_not_fed_to_the_model(quiet_client, fake_model):
    prewarm_cache.set("ANT", {"raw_text": "支撑 156.40，阻力 158.20", "anchor_mid": 157.09, "web_search": True})
    events = _stream(quiet_client, symbol="ANT", sell=87.42, buy=87.47)
    cached = _event(events, "cached_snapshot")
    assert cached["ignored_mismatch"] is True and "20%" in cached["reason"]
    assert fake_model["cached"] is None
    assert quiet_client.refresh_requests == ["ANT"]
    assert "入场价偏离现价 >15%" in _event(events, "plan_check")["long"]["warnings"]


def test_offline_prewarm_is_shown_but_not_fed_to_the_model(quiet_client, fake_model):
    prewarm_cache.set("ANT", {"raw_text": "支撑 157.04", "anchor_mid": 157.09, "web_search": False})
    events = _stream(quiet_client, symbol="ANT", sell=157.04, buy=157.14)
    assert _event(events, "cached_snapshot")["ignored_mismatch"] is False
    assert fake_model["cached"] is None


def test_no_live_quote_means_no_levels(quiet_client, fake_model):
    events = _stream(quiet_client, symbol="ANT", sell=None, buy=None)
    assert _event(events, "notice")["code"] == "no_live_quote"
    assert _event(events, "delta") is None and fake_model == {}
    assert stream_cache.get("ANT") is None


def test_failed_stream_is_not_cached(quiet_client, monkeypatch):
    async def broken(**_kwargs):
        yield "1. 偏向"
        raise RuntimeError("boom")

    monkeypatch.setattr(grok_client, "stream_analysis", broken)
    events = _stream(quiet_client, symbol="ANT", sell=157.04, buy=157.14)
    assert _event(events, "error")["message"] == "boom"
    assert _event(events, "plan_check") is None and stream_cache.get("ANT") is None


def test_prompts_identify_anthropic_and_forbid_invention():
    assert describe_asset("ANT") == ("Anthropic", "美股/CFD，非 Aragon 加密货币")
    assert describe_asset("BE", "Bloom\nEnergy <b>") == ("Bloom Energy b", "美股/CFD")
    prompt = build_analyze_user_prompt(
        symbol="ANT", sell=157.04, buy=157.14, timeframe=None, change_pct=None,
        tier0=build_tier0(157.04, 157.14), cached=None,
    )
    for part in ("公司: Anthropic", "非 Aragon 加密货币", "中间价: 157.09", "最小间距: 0.5", "未开启联网搜索", "6.37 bps"):
        assert part in prompt
    for system in (SYSTEM_PROMPT, PREWARM_PROMPT):
        assert "禁止编造新闻" in system and "未联网，不含近24小时新闻" in system
    assert "已开启联网搜索" in build_prewarm_user_prompt("ANT", web_search=True)


def _live_client(monkeypatch, reply, web_search):
    cfg = replace(
        load_settings(), xai_api_key="test", mock_mode_flag=False, enable_background_web_search=web_search
    )
    grok = GrokClient(cfg)
    calls = []

    async def complete(payload, **_kwargs):
        calls.append(payload)
        return reply

    monkeypatch.setattr(grok, "_complete", complete)
    return grok, calls


def test_searched_prewarm_uses_the_latest_live_quote(monkeypatch):
    grok, calls = _live_client(monkeypatch, "支撑 156.40，阻力 158.20", web_search=True)
    quotes, cache = SnapshotCache(), SnapshotCache()
    service = PrewarmService(cache=cache, quotes=quotes, watchlist=WatchlistStore(["ANT"]), client=grok, cfg=grok.cfg)

    quotes.set("ANT", {"sell": 157.04, "buy": 157.14, "mid": 157.09, "company_name": "Anthropic"})
    asyncio.run(service.refresh_symbol("ANT"))
    assert "中间价: 157.09" in calls[0]["input"][1]["content"]
    assert calls[0]["tools"] == [{"type": "web_search"}]
    assert cache.get("ANT")["anchor_mid"] == 157.09 and cache.get("ANT")["web_search"] is True

    quotes.set("ANT", {"mid": 157.09, "updated_at": time.time() - 7200})
    asyncio.run(service.refresh_symbol("ANT"))
    assert cache.get("ANT")["anchor_mid"] is None


def test_offline_prewarm_never_calls_the_model(monkeypatch):
    grok, calls = _live_client(monkeypatch, "不应出现", web_search=False)
    empty = asyncio.run(grok.refresh_snapshot("ANT"))
    quoted = asyncio.run(grok.refresh_snapshot("ANT", None, {"mid": 157.09, "spread_bps": 6.37}))
    assert calls == []
    assert empty["source"] == "local-placeholder" and empty["anchor_mid"] is None
    assert quoted["source"] == "local-quote" and quoted["anchor_mid"] == 157.09
    assert "157.09，点差 6.37 bps" in quoted["raw_text"] and "未联网，不含近24小时新闻" in quoted["raw_text"]


def test_prewarm_discards_wrong_asset_reply(monkeypatch):
    grok, _calls = _live_client(monkeypatch, "Aragon治理提案进入最终投票", web_search=True)
    snap = asyncio.run(grok.refresh_snapshot("ANT", None, {"mid": 157.09}))
    assert snap["source"] == "discarded" and "Aragon" not in snap["raw_text"]


def test_dom_diag_size_guard(client, monkeypatch, tmp_path):
    monkeypatch.setattr(main, "EXTENSION_DIR", tmp_path / "extension")
    assert client.post("/api/debug/dom", json={"t": "x" * 1000}).status_code == 200
    saved = (tmp_path / "dom_diag.json").read_text(encoding="utf-8")
    assert client.post("/api/debug/dom", json={"t": "x" * 200_000}).status_code == 413
    assert client.post("/api/debug/dom", content=b"{bad").status_code == 400
    assert (tmp_path / "dom_diag.json").read_text(encoding="utf-8") == saved
