import time

from app.sse import parse_sse_events


def _wait_for_cache(client, symbol: str, timeout: float = 2.5) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = client.get(f"/api/snapshot/{symbol}").json()
        if last.get("cached"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"cache not warmed for {symbol}: {last}")


def test_health_reports_mock_mode_and_watchlist(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["mode"] == "mock"
    assert data["model"] == "grok-4.20-0309-non-reasoning"
    assert data["watchlist"][:3] == ["NVDA", "ANT", "IREN"]
    assert data["click_path_web_search"] is False
    assert "cache_ages" in data


def test_cors_allows_trading212_and_extension_origins(client):
    for origin in (
        "https://app.trading212.com",
        "chrome-extension://abcdefghijklmnopabcdefghijklmnop",
        "http://127.0.0.1:8765",
        "http://localhost:3000",
    ):
        preflight = client.options(
            "/health",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
            },
        )
        assert preflight.status_code == 204
        assert preflight.headers.get("access-control-allow-origin") == origin

        health = client.get("/health", headers={"Origin": origin})
        assert health.status_code == 200
        assert health.headers.get("access-control-allow-origin") == origin


def test_cors_rejects_unknown_origin(client):
    response = client.get("/health", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers


def test_watchlist_get_and_update(client):
    listed = client.get("/api/watchlist").json()["symbols"]
    assert "IREN" in listed
    updated = client.post("/api/watchlist", json={"add": "TSLA"}).json()["symbols"]
    assert "TSLA" in updated
    replaced = client.post("/api/watchlist", json={"symbols": ["nvda", "ANT"]}).json()["symbols"]
    assert replaced == ["NVDA", "ANT"]
    removed = client.post("/api/watchlist", json={"remove": "ANT"}).json()["symbols"]
    assert removed == ["NVDA"]


def test_snapshot_endpoint_after_prewarm(client):
    snap = _wait_for_cache(client, "IREN")
    assert snap["cached"] is True
    assert snap["snapshot"]["symbol"] == "IREN"
    assert snap["age_sec"] is not None
    assert "演示数据" in (snap["snapshot"].get("raw_text") or snap["snapshot"].get("summary") or "")


def test_sse_stream_event_ordering_in_mock_mode(client):
    _wait_for_cache(client, "IREN")
    with client.stream(
        "POST",
        "/api/analyze/stream",
        json={"symbol": "IREN", "sell": 13.71, "buy": 13.75, "timeframe": "30m"},
    ) as response:
        assert response.status_code == 200
        raw = "".join(response.iter_text())

    events = parse_sse_events(raw)
    names = [name for name, _data in events]
    assert names[0] == "meta"
    assert names[1] == "tier0"
    assert "cached_snapshot" in names
    assert names.index("cached_snapshot") < names.index("delta")
    assert names[-1] == "done"
    assert names.count("delta") >= 3

    joined = "".join(
        __import__("json").loads(data)["text"] for name, data in events if name == "delta"
    )
    assert "[演示数据，未配置 XAI_API_KEY]" in joined
    assert "偏向" in joined
    assert "不构成投资建议" not in joined
    assert "决策自行负责" not in joined
