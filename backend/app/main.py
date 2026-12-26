"""Local FastAPI server for the Trading 212 read-only Grok overlay."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import signal
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .cache import live_quotes, prewarm_cache, stream_cache
from .config import EXTENSION_DIR, settings
from .cors import origin_allowed
from .cors import ExtensionCORSMiddleware
from .grok import grok_client
from .market_data import CLICK_WAIT_SEC, market_data, named_levels
from .models import AnalyzeRequest, SnapshotResponse, WatchlistUpdate
from .prewarm import prewarm_service
from .sse import format_sse
from .tier0 import build_tier0
from .verifier import (
    check_citations,
    check_consistency,
    check_level_sides,
    check_prewarm_context,
    verify_plans,
)
from .watchlist import clean_company_name, watchlist_store

MAX_DOM_DIAG_BYTES = 200_000
SHUTDOWN_HEADER = "x-t212-overlay-action"
SHUTDOWN_HEADER_VALUE = "shutdown"
LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}
SHUTDOWN_DELAY_SEC = 0.15


def _configure_logging() -> None:
    """Make t212.* INFO lines (e.g. xAI usage) visible once, without duplicating uvicorn output."""
    logger = logging.getLogger("t212")
    if logger.handlers:
        return
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s:     %(name)s %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _configure_logging()
    prewarm_service.start()
    try:
        yield
    finally:
        await prewarm_service.stop()


app = FastAPI(
    title="T212 Grok Overlay Backend",
    version="0.3.0",
    lifespan=lifespan,
)
app.add_middleware(ExtensionCORSMiddleware)

if EXTENSION_DIR.exists():
    app.mount("/ext", StaticFiles(directory=str(EXTENSION_DIR), html=True), name="extension")


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "mode": settings.mode_label,
        "model": settings.xai_model,
        "watchlist": watchlist_store.get(),
        "cache_ages": prewarm_cache.ages(),
        "stream_cache_ages": stream_cache.ages(),
        "prewarm": prewarm_service.status(),
        "background_web_search": bool(
            (not settings.mock_mode) and settings.enable_background_web_search
        ),
        "click_path_web_search": False,
        "shutdown_supported": True,
        "market_data_enabled": market_data.enabled,
        "kline_cache_ages": market_data.ages(),
    }


def request_server_exit() -> None:
    """Ask uvicorn to shut down gracefully (runs lifespan cleanup, exit code 0)."""
    signal.raise_signal(signal.SIGINT)


async def _shutdown_soon() -> None:
    await asyncio.sleep(SHUTDOWN_DELAY_SEC)
    try:
        await prewarm_service.stop()  # also saves the prewarm cache to disk
    finally:
        logger = logging.getLogger("t212.main")
        logger.info("shutdown requested from the overlay; stopping backend")
        request_server_exit()


@app.post("/api/shutdown")
async def shutdown(request: Request) -> JSONResponse:
    """Stop the local backend. Only loopback clients sending the overlay header may do this."""
    host = request.client.host if request.client else ""
    if host not in LOOPBACK_HOSTS:
        return JSONResponse({"ok": False, "detail": "loopback only"}, status_code=403)
    if request.headers.get(SHUTDOWN_HEADER, "").strip().lower() != SHUTDOWN_HEADER_VALUE:
        return JSONResponse({"ok": False, "detail": "missing overlay action header"}, status_code=403)
    origin = request.headers.get("origin")
    if origin and not origin_allowed(origin):
        return JSONResponse({"ok": False, "detail": "origin not allowed"}, status_code=403)
    asyncio.get_running_loop().create_task(_shutdown_soon())
    return JSONResponse({"ok": True, "status": "shutting_down"})


@app.get("/api/snapshot/{symbol}", response_model=SnapshotResponse)
async def get_snapshot(symbol: str) -> SnapshotResponse:
    key = symbol.strip().upper()
    if not key:
        raise HTTPException(status_code=400, detail="symbol required")
    item = prewarm_cache.get(key)
    age = prewarm_cache.age_sec(key)
    return SnapshotResponse(
        symbol=key,
        snapshot=item,
        age_sec=age,
        stale=bool(age is not None and age > settings.stale_after_sec),
        cached=item is not None,
        stream_snapshot=stream_cache.get(key),
    )


@app.get("/api/kline/{symbol}")
async def get_kline(
    symbol: str,
    live_mid: float | None = Query(default=None, gt=0),
    company_name: str | None = None,
) -> dict:
    return await market_data.get(
        symbol, company_name=clean_company_name(company_name), live_mid=live_mid, max_wait=8.0
    )


@app.get("/api/watchlist")
async def get_watchlist() -> dict:
    return {"symbols": watchlist_store.get()}


@app.post("/api/watchlist")
async def update_watchlist(body: WatchlistUpdate) -> dict:
    if body.symbols is not None:
        symbols = watchlist_store.replace(body.symbols)
    else:
        symbols = watchlist_store.get()
        if body.add:
            symbols = watchlist_store.add(body.add)
        if body.remove:
            symbols = watchlist_store.remove(body.remove)
    return {"symbols": symbols}


@app.post("/api/analyze/stream")
async def analyze_stream(body: AnalyzeRequest) -> StreamingResponse:
    """SSE: meta -> tier0 -> kline -> cached_snapshot? -> (notice | delta* -> plan_check) -> done.

    First byte is never blocked on web search. Search stays in the background prewarm loop.
    """

    async def event_gen() -> AsyncIterator[str]:
        t0 = time.perf_counter()
        yield format_sse(
            "meta",
            {
                "symbol": body.symbol,
                "mode": settings.mode_label,
                "model": settings.xai_model,
                "web_search": False,
                "ts": time.time(),
            },
        )

        equity = body.equity_eur if body.equity_eur is not None else settings.default_equity_eur
        risk_pct = body.risk_pct if body.risk_pct is not None else settings.default_risk_pct
        fx = body.fx_usd_to_eur if body.fx_usd_to_eur is not None else settings.default_fx_usd_to_eur
        warn_bps = (
            body.spread_warn_bps if body.spread_warn_bps is not None else settings.spread_warn_bps
        )
        tier0 = build_tier0(
            body.sell,
            body.buy,
            equity_eur=equity,
            risk_pct=risk_pct,
            fx_usd_to_eur=fx,
            spread_warn_bps=warn_bps,
        )
        tier0["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 3)
        yield format_sse("tier0", tier0)

        mid = tier0.get("mid")
        has_quote = bool(body.sell and body.buy and 0 < body.sell <= body.buy)
        if has_quote:
            live_quotes.set(
                body.symbol,
                {
                    "sell": body.sell,
                    "buy": body.buy,
                    "mid": mid,
                    "spread_bps": tier0.get("spread_bps"),
                    "timeframe": body.timeframe,
                    "change_pct": body.change_pct,
                    "company_name": body.company_name,
                    "updated_at": time.time(),
                },
            )

        kline = await market_data.get(
            body.symbol,
            company_name=body.company_name,
            live_mid=mid if has_quote else None,
            live_spread=tier0.get("spread") if has_quote else None,
            max_wait=CLICK_WAIT_SEC,
        )
        yield format_sse("kline", kline)

        cached = prewarm_cache.get(body.symbol)
        age = prewarm_cache.age_sec(body.symbol)
        reason = check_prewarm_context(
            cached, mid if has_quote else None, age, max_age_sec=settings.context_max_age_sec
        )
        if cached:
            yield format_sse(
                "cached_snapshot",
                {
                    "symbol": body.symbol,
                    "age_sec": age,
                    "stale": bool(age is not None and age > settings.stale_after_sec),
                    "snapshot": cached,
                    "ignored_mismatch": reason is not None,
                    "reason": reason,
                },
            )
        needs_anchor = bool(cached) and not cached.get("anchor_mid")
        if (
            needs_anchor
            and prewarm_service.paid_search
            and cached.get("web_search")
            and reason is None
        ):
            # Startup web-search prewarm runs without a live quote, so anchor_mid is None by design;
            # a valid searched snapshot must not trigger another paid search on click.
            needs_anchor = False
        if has_quote and (cached is None or reason or needs_anchor):
            prewarm_service.request_refresh(body.symbol)

        # Offline prewarm text is derived from the same quote. Feeding it back only makes the model
        # repeat it (bid/ask copied as support/resistance), so the prompt gets web-sourced context only.
        context = cached if cached and not reason and cached.get("web_search") else None

        full_text = ""
        failed = False
        ttft_ms: float | None = None
        if not has_quote:
            yield format_sse(
                "notice", {"code": "no_live_quote", "message": "未读到有效买卖价，暂不生成价位。"}
            )
        else:
            try:
                async for delta in grok_client.stream_analysis(
                    symbol=body.symbol,
                    company_name=body.company_name,
                    sell=body.sell,
                    buy=body.buy,
                    timeframe=body.timeframe,
                    change_pct=body.change_pct,
                    tier0=tier0,
                    cached=context,
                    kline=kline,
                ):
                    event = {"text": delta}
                    if ttft_ms is None:
                        ttft_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                        event["ttft_ms"] = ttft_ms
                    full_text += delta
                    yield format_sse("delta", event)
            except Exception as exc:  # noqa: BLE001
                failed = True
                yield format_sse("error", {"message": str(exc)})

        if full_text and not failed:
            has_kline = kline["status"] == "ok"
            atr14 = kline["daily"]["atr14"] if has_kline else None
            levels = named_levels(kline) if has_kline else None
            plans = verify_plans(full_text, mid, tier0.get("spread"), atr14)
            plan_check = {
                "symbol": body.symbol,
                "atr14": atr14,
                "citation_warnings": [
                    *check_citations(full_text, levels),
                    *check_level_sides(full_text, mid),
                    *check_consistency(
                        full_text,
                        plans,
                        mid,
                        kline["daily"] if has_kline else None,
                        levels,
                        bool(has_kline and kline["short_session"]),
                    ),
                ],
                **plans,
            }
            stream_cache.set(
                body.symbol,
                {
                    "raw_text": full_text,
                    "summary": full_text[:240],
                    "source": "mock-stream" if settings.mock_mode else "live-stream",
                    "tier0": tier0,
                    "plan_check": plan_check,
                },
            )
            yield format_sse("plan_check", plan_check)

        yield format_sse(
            "done",
            {
                "symbol": body.symbol,
                "chars": len(full_text),
                "ttft_ms": ttft_ms,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                "mode": settings.mode_label,
            },
        )

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/demo")
async def demo_page() -> FileResponse:
    path = Path(EXTENSION_DIR) / "demo_fixture.html"
    if not path.exists():
        raise HTTPException(status_code=404, detail="demo fixture missing")
    return FileResponse(path)


@app.get("/")
async def root() -> dict:
    return {
        "service": "t212-grok-overlay",
        "health": "/health",
        "demo": "/demo",
        "docs": "/docs",
    }


@app.post("/api/debug/dom")
async def save_dom_diag(request: Request) -> dict:
    """Save read-only DOM structure metadata (no cookies/auth/balances) for selector tuning."""
    raw = bytearray()
    async for chunk in request.stream():
        raw.extend(chunk)
        if len(raw) > MAX_DOM_DIAG_BYTES:
            raise HTTPException(status_code=413, detail="payload too large")
    try:
        payload = json.loads(bytes(raw))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="invalid json") from exc
    diag_path = EXTENSION_DIR.parent / "dom_diag.json"
    diag_path.write_text(json.dumps({"ts": time.time(), "data": payload}, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "path": str(diag_path)}
