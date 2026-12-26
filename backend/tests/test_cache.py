import time

from app.cache import SnapshotCache


def test_snapshot_cache_roundtrip_and_age():
    cache = SnapshotCache()
    cache.set("iren", {"raw_text": "demo", "source": "mock"})
    item = cache.get("IREN")
    assert item is not None
    assert item["symbol"] == "IREN"
    age = cache.age_sec("IREN")
    assert age is not None and age >= 0
    time.sleep(0.05)
    assert cache.age_sec("IREN") >= age
    assert "IREN" in cache.ages()


def test_missing_snapshot_returns_none():
    cache = SnapshotCache()
    assert cache.get("NVDA") is None
    assert cache.age_sec("NVDA") is None
