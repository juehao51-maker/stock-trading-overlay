import asyncio
import json
import time
from dataclasses import replace

from fastapi.testclient import TestClient

from app import main
from app.cache import SnapshotCache
from app.config import ROOT_DIR, load_settings
from app.prewarm import PrewarmService
from app.watchlist import WatchlistStore

EXT_ORIGIN = "chrome-extension://abcdefghijklmnopabcdefghijklmnop"


def test_shutdown_requires_overlay_header(client, monkeypatch):
    calls = []
    monkeypatch.setattr(main, "request_server_exit", lambda: calls.append(1))
    monkeypatch.setattr(main, "SHUTDOWN_DELAY_SEC", 0.01)
    assert client.post("/api/shutdown").status_code == 403
    assert client.post("/api/shutdown", headers={"X-T212-Overlay-Action": "nope"}).status_code == 403
    time.sleep(0.05)
    assert calls == []


def test_shutdown_rejects_non_loopback_client(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "request_server_exit", lambda: calls.append(1))
    remote = TestClient(main.app, client=("192.168.1.20", 50000))
    res = remote.post("/api/shutdown", headers={"X-T212-Overlay-Action": "shutdown"})
    assert res.status_code == 403
    assert calls == []


def test_shutdown_rejects_foreign_origin(client, monkeypatch):
    monkeypatch.setattr(main, "request_server_exit", lambda: None)
    res = client.post(
        "/api/shutdown",
        headers={"X-T212-Overlay-Action": "shutdown", "Origin": "https://evil.example"},
    )
    assert res.status_code == 403


def test_shutdown_accepts_loopback_with_header(client, monkeypatch):
    calls = []
    monkeypatch.setattr(main, "request_server_exit", lambda: calls.append(1))
    monkeypatch.setattr(main, "SHUTDOWN_DELAY_SEC", 0.01)
    res = client.post(
        "/api/shutdown",
        headers={"X-T212-Overlay-Action": "shutdown", "Origin": EXT_ORIGIN},
    )
    assert res.status_code == 200
    assert res.json() == {"ok": True, "status": "shutting_down"}
    deadline = time.time() + 2
    while not calls and time.time() < deadline:
        time.sleep(0.01)
    assert calls == [1]
    assert client.get("/health").json()["shutdown_supported"] is True


def test_shutdown_preflight_allows_header_only_for_allowed_origins(client):
    ok = client.options(
        "/api/shutdown",
        headers={
            "Origin": EXT_ORIGIN,
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-t212-overlay-action",
        },
    )
    assert ok.status_code == 204
    assert ok.headers["access-control-allow-origin"] == EXT_ORIGIN
    assert "x-t212-overlay-action" in ok.headers["access-control-allow-headers"]
    assert "POST" in ok.headers["access-control-allow-methods"]
    bad = client.options(
        "/api/shutdown",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-t212-overlay-action",
        },
    )
    assert "access-control-allow-origin" not in bad.headers


class _FakeClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.calls = []

    async def refresh_snapshot(self, symbol, cached=None, live=None, kline=None):
        self.calls.append(symbol)
        return {
            "symbol": symbol,
            "summary": "fresh",
            "raw_text": "fresh",
            "source": "live-prewarm-search",
            "web_search": True,
            "anchor_mid": None,
            "updated_at": time.time(),
        }


def _paid_cfg():
    return replace(
        load_settings(),
        xai_api_key="test",
        mock_mode_flag=False,
        enable_background_web_search=True,
        prewarm_interval_sec=10800.0,
    )


def _service(cfg, path, symbols):
    fake = _FakeClient(cfg)
    svc = PrewarmService(
        cache=SnapshotCache(),
        quotes=SnapshotCache(),
        watchlist=WatchlistStore(symbols),
        client=fake,
        cfg=cfg,
        cache_path=path,
    )
    return svc, fake


def test_persistence_round_trip_skips_fresh_paid_symbols(tmp_path):
    cfg = _paid_cfg()
    path = tmp_path / "cache.json"
    now = time.time()
    first, fake1 = _service(cfg, path, ["NVDA", "ANT"])
    first.cache.set("NVDA", {"raw_text": "nvda news", "web_search": True, "updated_at": now - 600,
                             "usage": {"input_tokens": 10}})
    first.cache.set("ANT", {"raw_text": "ant news", "web_search": True, "updated_at": now - 20000})
    first._last_attempt_at.update({"NVDA": now - 600, "ANT": now - 20000})
    first.save_to_disk()
    assert path.exists() and not path.with_name("cache.json.tmp").exists()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert set(saved["snapshots"]) == {"NVDA", "ANT"} and saved["last_attempt_at"]["NVDA"] == now - 600

    second, fake2 = _service(cfg, path, ["NVDA", "ANT", "MU"])
    assert second.load_from_disk() == ["NVDA"]  # ANT is older than context_max_age_sec
    assert second.cache.get("NVDA")["raw_text"] == "nvda news"
    assert second.last_usage["NVDA"] == {"input_tokens": 10}
    result = asyncio.run(second.run_once())
    assert result["skipped"] == ["NVDA"]
    assert sorted(fake2.calls) == ["ANT", "MU"]
    # Soonest due among refreshed symbols is ~3h away, so the loop does not spin.
    assert second.next_sleep_sec() > 10000
    assert fake1.calls == []


def test_all_fresh_after_restart_makes_zero_calls_and_sleeps_until_due(tmp_path):
    cfg = _paid_cfg()
    path = tmp_path / "cache.json"
    now = time.time()
    path.write_text(
        json.dumps({
            "version": 1,
            "snapshots": {"NVDA": {"raw_text": "x", "web_search": True, "updated_at": now - 7200}},
            "last_attempt_at": {"NVDA": now - 7200},
        }),
        encoding="utf-8",
    )
    svc, fake = _service(cfg, path, ["NVDA"])
    svc.load_from_disk()
    asyncio.run(svc.run_once())
    assert fake.calls == []
    sleep = svc.next_sleep_sec()
    assert 3500 < sleep <= 3600 + 1


def test_free_local_mode_refreshes_immediately_even_if_persisted(tmp_path):
    cfg = replace(_paid_cfg(), enable_background_web_search=False, prewarm_interval_sec=45.0)
    path = tmp_path / "cache.json"
    svc, fake = _service(cfg, path, ["NVDA"])
    svc.cache.set("NVDA", {"raw_text": "x", "updated_at": time.time()})
    svc._last_attempt_at["NVDA"] = time.time()
    asyncio.run(svc.run_once())
    assert fake.calls == ["NVDA"]
    assert svc.next_sleep_sec() == 45.0


def test_tests_never_touch_real_cache_file():
    assert main.prewarm_service.cache_path is None
    assert not (ROOT_DIR / "prewarm_cache.json").exists()
