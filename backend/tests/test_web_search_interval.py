import asyncio
import json
import time
from dataclasses import replace

import httpx
import pytest

from app import main
from app.cache import SnapshotCache, live_quotes, prewarm_cache
from app.config import load_settings
from app.grok import GrokClient, extract_usage
from app.prewarm import PrewarmService
from app.sse import parse_sse_events
from app.verifier import check_prewarm_context
from app.watchlist import WatchlistStore


def _cfg(**kw):
    base = replace(load_settings(), xai_api_key="test", mock_mode_flag=False)
    return replace(base, **kw)


def test_ttl_scaling_follows_prewarm_interval():
    default = replace(load_settings(), prewarm_interval_sec=45.0)
    assert (default.stale_after_sec, default.context_max_age_sec) == (90.0, 600.0)
    three_hours = replace(load_settings(), prewarm_interval_sec=10800.0)
    assert (three_hours.stale_after_sec, three_hours.context_max_age_sec) == (11880.0, 12960.0)


def test_check_prewarm_context_max_age_parameter():
    snap = {"raw_text": "支撑 141.20，阻力 143.50", "anchor_mid": 141.83}
    assert check_prewarm_context(snap, 141.83, age_sec=9000, max_age_sec=12960.0) is None
    assert check_prewarm_context(snap, 141.83, age_sec=9000, max_age_sec=600.0) == "预热内容已过期"
    assert check_prewarm_context(snap, 141.83, age_sec=9000) == "预热内容已过期"  # default unchanged
    assert check_prewarm_context(snap, 141.83, 9000) == "预热内容已过期"  # positional still works


class _FakeClient:
    def __init__(self, cfg, usage=None):
        self.cfg = cfg
        self.calls = []
        self.usage = usage

    async def refresh_snapshot(self, symbol, cached=None, live=None, kline=None):
        self.calls.append((symbol, live))
        snap = {
            "symbol": symbol,
            "summary": "近24小时新闻摘要",
            "raw_text": "近24小时新闻摘要",
            "source": "live-prewarm-search" if self.cfg.enable_background_web_search else "local-kline",
            "web_search": bool(self.cfg.enable_background_web_search),
            "anchor_mid": live.get("mid") if live else None,
            "updated_at": time.time(),
        }
        if self.usage:
            snap["usage"] = dict(self.usage)
        return snap


def _service(cfg, usage=None):
    client = _FakeClient(cfg, usage)
    service = PrewarmService(
        cache=SnapshotCache(), quotes=SnapshotCache(), watchlist=WatchlistStore(["NVDA"]), client=client, cfg=cfg
    )
    return service, client


def test_request_refresh_cooldown_after_live_none_startup_run():
    cfg = _cfg(enable_background_web_search=True, prewarm_interval_sec=10800.0)
    service, client = _service(cfg, usage={"input_tokens": 100})

    async def scenario():
        await service.run_once()  # startup: no live quote yet
        assert service.cache.get("NVDA")["anchor_mid"] is None
        service.request_refresh("NVDA")
        await asyncio.sleep(0.05)
        assert len(client.calls) == 1
        # After the interval has passed, an on-demand refresh is allowed again.
        service._last_attempt_at["NVDA"] = time.time() - 10801
        service.request_refresh("nvda")
        await asyncio.sleep(0.05)
        assert len(client.calls) == 2

    asyncio.run(scenario())
    assert service.last_usage["NVDA"] == {"input_tokens": 100}


def test_request_refresh_immediate_when_search_disabled_or_mock():
    for cfg in (
        _cfg(enable_background_web_search=False, prewarm_interval_sec=10800.0),
        replace(_cfg(enable_background_web_search=True, prewarm_interval_sec=10800.0), mock_mode_flag=True),
    ):
        service, client = _service(cfg)

        async def scenario():
            await service.run_once()
            service.request_refresh("NVDA")
            await asyncio.sleep(0.05)

        asyncio.run(scenario())
        assert len(client.calls) == 2


def _stream(client, **body):
    with client.stream("POST", "/api/analyze/stream", json=body) as response:
        assert response.status_code == 200
        raw = "".join(response.iter_text())
    return [(name, json.loads(data)) for name, data in parse_sse_events(raw)]


@pytest.fixture()
def paid_web_search(monkeypatch):
    cfg = _cfg(enable_background_web_search=True, prewarm_interval_sec=10800.0)
    service, fake = _service(cfg)
    monkeypatch.setattr(main, "settings", cfg)
    monkeypatch.setattr(main, "prewarm_service", service)
    asked = []
    original = service.request_refresh

    def spy(symbol):
        before = len(service._pending)
        original(symbol)
        asked.append((symbol, len(service._pending) > before))
        return None

    monkeypatch.setattr(service, "request_refresh", spy)

    async def stream_analysis(**_kwargs):
        yield "1. 偏向\n"

    monkeypatch.setattr(main.grok_client, "stream_analysis", stream_analysis)
    return service, fake, asked


def test_click_does_not_research_startup_web_snapshot(client, paid_web_search):
    service, fake, asked = paid_web_search
    asyncio.run(service.run_once())
    snap = service.cache.get("NVDA")
    assert snap["web_search"] is True and snap["anchor_mid"] is None
    prewarm_cache.set("NVDA", snap)
    before = prewarm_cache.get("NVDA")["updated_at"]

    events = _stream(client, symbol="NVDA", sell=141.80, buy=141.86)
    cached_event = next(data for name, data in events if name == "cached_snapshot")
    assert cached_event["ignored_mismatch"] is False and cached_event["stale"] is False
    assert asked == []
    assert len(fake.calls) == 1
    assert prewarm_cache.get("NVDA")["updated_at"] == before


def test_click_on_mismatched_web_snapshot_respects_cooldown(client, paid_web_search):
    service, fake, asked = paid_web_search
    asyncio.run(service.run_once())
    prewarm_cache.set("NVDA", {**service.cache.get("NVDA"), "anchor_mid": 141.83})
    events = _stream(client, symbol="NVDA", sell=80.0, buy=80.1)
    assert next(data for name, data in events if name == "cached_snapshot")["ignored_mismatch"] is True
    assert asked == [("NVDA", False)]  # requested, but skipped by the per-interval cooldown
    assert len(fake.calls) == 1


def test_old_snapshot_within_three_hours_is_not_expired_or_stale(client, paid_web_search):
    service, fake, asked = paid_web_search
    prewarm_cache.set(
        "NVDA",
        {"raw_text": "新闻", "summary": "新闻", "web_search": True, "anchor_mid": 141.83,
         "updated_at": time.time() - 9000},
    )
    service._last_attempt_at["NVDA"] = time.time() - 9000
    snap = client.get("/api/snapshot/NVDA").json()
    assert snap["stale"] is False
    events = _stream(client, symbol="NVDA", sell=141.80, buy=141.86)
    cached_event = next(data for name, data in events if name == "cached_snapshot")
    assert cached_event["stale"] is False and cached_event["ignored_mismatch"] is False
    assert asked == []


def test_extract_usage_handles_missing_nested_and_tool_fields():
    assert extract_usage({}) == {}
    assert extract_usage({"usage": None}) == {}
    assert extract_usage("not a dict") == {}
    data = {
        "usage": {
            "input_tokens": 5200,
            "input_tokens_details": {"cached_tokens": 1024},
            "output_tokens": 300,
            "output_tokens_details": {"reasoning_tokens": 0},
            "total_tokens": 5500,
            "note": "text is dropped",
        },
        "num_sources_used": 4,
        "server_side_tool_usage": {"SERVER_SIDE_TOOL_WEB_SEARCH": 2, "x": "ignored"},
    }
    usage = extract_usage(data)
    assert usage["input_tokens"] == 5200 and usage["cached_tokens"] == 1024
    assert usage["output_tokens"] == 300 and usage["reasoning_tokens"] == 0
    assert usage["total_tokens"] == 5500 and usage["num_sources_used"] == 4
    assert usage["server_side_tool_usage"] == {"SERVER_SIDE_TOOL_WEB_SEARCH": 2}
    assert "note" not in usage
    inside = extract_usage({"usage": {"input_tokens": 1, "num_server_side_tools_used": 3}})
    assert inside["num_server_side_tools_used"] == 3


def test_refresh_snapshot_attaches_usage(monkeypatch, caplog):
    cfg = _cfg(enable_background_web_search=True)
    grok = GrokClient(cfg)
    reply = {
        "output_text": "NVDA 近24小时：数据中心需求稳定。支撑 140.10，阻力 143.00",
        "usage": {"input_tokens": 4000, "output_tokens": 200, "total_tokens": 4200},
        "num_server_side_tools_used": 2,
    }

    class _Resp:
        def raise_for_status(self):
            return None

        def json(self):
            return reply

    class _Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, *a, **k):
            return _Resp()

    monkeypatch.setattr(httpx, "AsyncClient", _Client)
    with caplog.at_level("INFO", logger="t212.grok"):
        snap = asyncio.run(grok.refresh_snapshot("NVDA"))
    assert snap["source"] == "live-prewarm-search"
    assert snap["usage"] == {
        "input_tokens": 4000, "output_tokens": 200, "total_tokens": 4200, "num_server_side_tools_used": 2
    }
    assert any("xai usage NVDA" in rec.getMessage() for rec in caplog.records)
    assert "test" not in " ".join(rec.getMessage() for rec in caplog.records).replace("latest", "")

    reply["output_text"] = "Aragon治理提案进入最终投票"
    discarded = asyncio.run(grok.refresh_snapshot("ANT"))
    assert discarded["source"] == "discarded" and discarded["usage"]["input_tokens"] == 4000
