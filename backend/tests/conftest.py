"""Test env must be set before importing the FastAPI app."""

from __future__ import annotations

import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ["MOCK_MODE"] = "true"
os.environ["MOCK_STREAM_DELAY_MS"] = "0"
os.environ["PREWARM_INTERVAL_SEC"] = "0.35"
os.environ["ENABLE_BACKGROUND_WEB_SEARCH"] = "false"
os.environ["XAI_API_KEY"] = ""
os.environ["PREWARM_CACHE_PATH"] = "off"  # tests never read or write the real prewarm_cache.json
os.environ["XAI_MODEL"] = "grok-4.20-0309-non-reasoning"

import pytest
from fastapi.testclient import TestClient

from app.cache import live_quotes, prewarm_cache, stream_cache
from app.main import app
from app.watchlist import watchlist_store
from app.config import DEFAULT_WATCHLIST


@pytest.fixture()
def client():
    for cache in (prewarm_cache, stream_cache, live_quotes):
        cache.clear()
    watchlist_store.replace(list(DEFAULT_WATCHLIST))
    with TestClient(app) as test_client:
        yield test_client
