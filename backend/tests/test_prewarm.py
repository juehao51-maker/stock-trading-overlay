import asyncio
import time

from app.cache import SnapshotCache
from app.config import load_settings
from app.grok import GrokClient
from app.prewarm import PrewarmService
from app.watchlist import WatchlistStore


def test_prewarm_run_once_fills_cache():
    cache = SnapshotCache()
    watchlist = WatchlistStore(["IREN", "NVDA"])
    service = PrewarmService(
        cache=cache,
        watchlist=watchlist,
        client=GrokClient(load_settings()),
        cfg=load_settings(),
    )

    result = asyncio.run(service.run_once())
    assert result["updated"] == ["IREN", "NVDA"]
    assert cache.get("IREN") is not None
    assert cache.get("NVDA")["source"].startswith("mock")
    assert service.run_count == 1


def test_prewarm_loop_schedules_repeated_runs():
    cache = SnapshotCache()
    watchlist = WatchlistStore(["ANT"])
    cfg = load_settings()
    service = PrewarmService(
        cache=cache,
        watchlist=watchlist,
        client=GrokClient(cfg),
        cfg=cfg,
    )

    async def _run():
        service.start()
        deadline = time.time() + 2.0
        while time.time() < deadline and service.run_count < 2:
            await asyncio.sleep(0.05)
        await service.stop()

    asyncio.run(_run())
    assert service.run_count >= 2
    assert cache.get("ANT") is not None
