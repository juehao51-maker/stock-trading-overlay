"""xAI Responses API streaming client with a labeled mock fallback."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from .config import Settings, settings
from .market_data import local_prewarm_text
from .mock_data import MOCK_BANNER, build_mock_snapshot, iter_mock_tokens, render_mock_analysis
from .prompts import (
    NO_KLINE_NOTE,
    NO_NEWS_NOTE,
    PREWARM_PROMPT,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_NO_KLINE,
    build_analyze_user_prompt,
    build_prewarm_user_prompt,
)
from .verifier import check_prewarm_context

logger = logging.getLogger("t212.grok")


class GrokClient:
    def __init__(self, cfg: Settings | None = None) -> None:
        self.cfg = cfg or settings
        self.last_usage: dict[str, Any] = {}

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.cfg.xai_api_key}",
            "Content-Type": "application/json",
        }

    async def stream_analysis(
        self,
        *,
        symbol: str,
        sell: float | None,
        buy: float | None,
        timeframe: str | None,
        change_pct: float | None,
        tier0: dict[str, Any],
        cached: dict[str, Any] | None,
        company_name: str | None = None,
        kline: dict[str, Any] | None = None,
    ) -> AsyncIterator[str]:
        if self.cfg.mock_mode:
            text = render_mock_analysis(
                symbol,
                sell=sell,
                buy=buy,
                spread_bps=tier0.get("spread_bps"),
            )
            delay = max(0, self.cfg.mock_stream_delay_ms) / 1000.0
            for token in iter_mock_tokens(text):
                if delay:
                    await asyncio.sleep(delay)
                yield token
            return

        payload = {
            "model": self.cfg.xai_model,
            "stream": True,
            "input": [
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT
                    if kline and kline["status"] == "ok"
                    else SYSTEM_PROMPT_NO_KLINE,
                },
                {
                    "role": "user",
                    "content": build_analyze_user_prompt(
                        symbol=symbol,
                        sell=sell,
                        buy=buy,
                        timeframe=timeframe,
                        change_pct=change_pct,
                        tier0=tier0,
                        cached=cached,
                        company_name=company_name,
                        kline=kline,
                    ),
                },
            ],
        }
        async for delta in self._stream_responses(payload):
            yield delta

    async def refresh_snapshot(
        self,
        symbol: str,
        cached: dict[str, Any] | None = None,
        live: dict[str, Any] | None = None,
        kline: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Build prewarm context, anchored to the latest on-screen quote when there is one."""
        mid = live.get("mid") if live else None
        if self.cfg.mock_mode:
            snap = build_mock_snapshot(
                symbol,
                sell=live.get("sell") if live else None,
                buy=live.get("buy") if live else None,
            )
            snap["source"] = "mock-prewarm"
            snap["web_search"] = False
            snap["anchor_mid"] = mid
            return snap

        if not self.cfg.enable_background_web_search:
            return self._local_snapshot(symbol, live, kline)

        payload: dict[str, Any] = {
            "model": self.cfg.xai_model,
            "stream": False,
            "tools": [{"type": "web_search"}],
            "input": [
                {"role": "system", "content": PREWARM_PROMPT},
                {
                    "role": "user",
                    "content": build_prewarm_user_prompt(
                        symbol, cached, live=live, web_search=True, kline=kline
                    ),
                },
            ],
        }
        text = (await self._complete(payload, log_label=symbol.upper())).strip()
        usage = dict(self.last_usage)
        snap = self._snapshot(
            symbol, text, "live-prewarm-search", web_search=True, anchor_mid=mid, kline=kline
        )
        problem = check_prewarm_context(snap, mid)
        if problem:
            snap = self._snapshot(symbol, f"本次预热已丢弃：{problem}。", "discarded")
        if usage:
            snap["usage"] = usage
        return snap

    def _local_snapshot(
        self, symbol: str, live: dict[str, Any] | None, kline: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Without web search a model knows nothing beyond the bars and the quote, so none is called."""
        mid = live.get("mid") if live else None
        if kline and kline["status"] == "ok":
            price = mid or kline["last_price"]
            return self._snapshot(
                symbol, local_prewarm_text(kline, price), "local-kline", anchor_mid=price, kline=kline
            )
        text = f"{NO_NEWS_NOTE}。\n{(kline or {}).get('reason') or '无公开K线'}。"
        if not mid:
            return self._snapshot(symbol, f"{text}\n暂无实时报价。", "local-placeholder")
        spread_bps = live.get("spread_bps")
        spread = f"，点差 {spread_bps:.2f} bps" if spread_bps is not None else ""
        return self._snapshot(
            symbol, f"{text}\n{NO_KLINE_NOTE}：中间价 {mid:.2f}{spread}。", "local-quote", anchor_mid=mid
        )

    @staticmethod
    def _snapshot(
        symbol: str,
        text: str,
        source: str,
        *,
        web_search: bool = False,
        anchor_mid: float | None = None,
        kline: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return {
            "symbol": symbol.upper(),
            "summary": text[:240],
            "raw_text": text,
            "source": source,
            "web_search": web_search,
            "anchor_mid": anchor_mid,
            "kline": kline if kline and kline["status"] == "ok" else None,
            "updated_at": time.time(),
        }

    async def _complete(self, payload: dict[str, Any], *, log_label: str = "") -> str:
        url = f"{self.cfg.xai_base_url}/responses"
        timeout = httpx.Timeout(60.0, connect=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, headers=self._headers(), json=payload)
            response.raise_for_status()
            data = response.json()
        self.last_usage = extract_usage(data)
        if log_label:
            logger.info(
                "xai usage %s: %s", log_label, json.dumps(self.last_usage, ensure_ascii=False, sort_keys=True)
            )
        return extract_output_text(data)

    async def _stream_responses(self, payload: dict[str, Any]) -> AsyncIterator[str]:
        url = f"{self.cfg.xai_base_url}/responses"
        timeout = httpx.Timeout(90.0, connect=10.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", url, headers=self._headers(), json=payload) as response:
                response.raise_for_status()
                event_name = None
                data_lines: list[str] = []
                async for line in response.aiter_lines():
                    if line.startswith("event:"):
                        event_name = line[6:].strip()
                        continue
                    if line.startswith("data:"):
                        data_lines.append(line[5:].lstrip())
                        continue
                    if line == "":
                        if data_lines:
                            raw = "\n".join(data_lines)
                            delta = extract_stream_delta(raw, event_name)
                            if delta:
                                yield delta
                        event_name = None
                        data_lines = []
                if data_lines:
                    raw = "\n".join(data_lines)
                    delta = extract_stream_delta(raw, event_name)
                    if delta:
                        yield delta


def extract_output_text(data: dict[str, Any]) -> str:
    if isinstance(data.get("output_text"), str) and data["output_text"].strip():
        return data["output_text"]
    chunks: list[str] = []
    for item in data.get("output") or []:
        if not isinstance(item, dict):
            continue
        for part in item.get("content") or []:
            if isinstance(part, dict) and part.get("type") in {"output_text", "text"}:
                text = part.get("text")
                if text:
                    chunks.append(text)
        if item.get("type") == "message" and isinstance(item.get("content"), str):
            chunks.append(item["content"])
    if chunks:
        return "".join(chunks)
    # Chat Completions fallback
    try:
        return data["choices"][0]["message"]["content"]
    except Exception:
        return json.dumps(data, ensure_ascii=False)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _numeric_fields(value: Any) -> dict[str, Any]:
    """Keep only numeric leaves (one nesting level of dicts), so no text or secrets can pass through."""
    out: dict[str, Any] = {}
    if not isinstance(value, dict):
        return out
    for key, item in value.items():
        if _is_number(item):
            out[str(key)] = item
        elif isinstance(item, dict):
            nested = {str(k): v for k, v in item.items() if _is_number(v)}
            if nested:
                out[str(key)] = nested
    return out


def extract_usage(data: Any) -> dict[str, Any]:
    """Non-secret numeric usage stats from an xAI Responses reply (whatever keys it returns)."""
    if not isinstance(data, dict):
        return {}
    usage = data.get("usage")
    out = _numeric_fields(usage)
    if isinstance(usage, dict):
        in_details = usage.get("input_tokens_details")
        if isinstance(in_details, dict) and _is_number(in_details.get("cached_tokens")):
            out.setdefault("cached_tokens", in_details["cached_tokens"])
        out_details = usage.get("output_tokens_details")
        if isinstance(out_details, dict) and _is_number(out_details.get("reasoning_tokens")):
            out.setdefault("reasoning_tokens", out_details["reasoning_tokens"])
    # Tool/source counters may sit at the top level or inside usage; keep them top level either way.
    for key in ("num_sources_used", "num_server_side_tools_used", "server_side_tool_usage"):
        for holder in (data, usage if isinstance(usage, dict) else {}):
            value = holder.get(key)
            if _is_number(value):
                out[key] = value
                break
            if isinstance(value, dict):
                nested = _numeric_fields(value)
                if nested:
                    out[key] = nested
                    break
    return out


def extract_stream_delta(raw: str, event_name: str | None = None) -> str | None:
    if not raw or raw.strip() == "[DONE]":
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError:
        return None
    event_type = payload.get("type") or event_name
    if event_type in {"response.output_text.delta", "response.text.delta"}:
        delta = payload.get("delta")
        if isinstance(delta, str):
            return delta
        if isinstance(delta, dict):
            return delta.get("text") or delta.get("content")
    if isinstance(payload.get("delta"), str) and event_type and "delta" in str(event_type):
        return payload["delta"]
    try:
        content = payload["choices"][0]["delta"].get("content")
        if content:
            return content
    except Exception:
        return None
    return None


grok_client = GrokClient()


def mock_banner() -> str:
    return MOCK_BANNER
