"""Environment-backed runtime configuration. Secrets are never hardcoded."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT_DIR = Path(__file__).resolve().parents[2]
BACKEND_DIR = Path(__file__).resolve().parents[1]
EXTENSION_DIR = ROOT_DIR / "extension"

load_dotenv(ROOT_DIR / ".env")
load_dotenv(BACKEND_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


DEFAULT_WATCHLIST = ["NVDA", "ANT", "IREN", "SNDK", "MU", "SPCX", "CRWV", "MRVL"]


@dataclass(frozen=True)
class Settings:
    xai_api_key: str
    xai_model: str
    xai_base_url: str
    mock_mode_flag: bool
    prewarm_interval_sec: float
    enable_background_web_search: bool
    mock_stream_delay_ms: int
    default_equity_eur: float
    default_risk_pct: float
    default_fx_usd_to_eur: float
    spread_warn_bps: float
    host: str
    port: int
    enable_market_data: bool = True
    market_data_daily_ttl_sec: float = 600.0
    market_data_intraday_ttl_sec: float = 60.0
    market_data_timeout_sec: float = 3.0

    @property
    def stale_after_sec(self) -> float:
        """Age after which /api/snapshot marks a prewarm stale; follows the prewarm interval."""
        return round(max(90.0, self.prewarm_interval_sec * 1.1), 3)

    @property
    def context_max_age_sec(self) -> float:
        """Age after which prewarm context is ignored as expired; follows the prewarm interval."""
        return round(max(600.0, self.prewarm_interval_sec * 1.2), 3)

    @property
    def mock_mode(self) -> bool:
        return self.mock_mode_flag or not self.xai_api_key.strip()

    @property
    def mode_label(self) -> str:
        return "mock" if self.mock_mode else "live"


def load_settings() -> Settings:
    return Settings(
        xai_api_key=os.getenv("XAI_API_KEY", "").strip(),
        xai_model=os.getenv("XAI_MODEL", "grok-4.20-0309-non-reasoning").strip() or "grok-4.20-0309-non-reasoning",
        xai_base_url=os.getenv("XAI_BASE_URL", "https://api.x.ai/v1").rstrip("/"),
        mock_mode_flag=_env_bool("MOCK_MODE", False),
        prewarm_interval_sec=_env_float("PREWARM_INTERVAL_SEC", 45.0),
        enable_background_web_search=_env_bool("ENABLE_BACKGROUND_WEB_SEARCH", False),
        mock_stream_delay_ms=_env_int("MOCK_STREAM_DELAY_MS", 12),
        default_equity_eur=_env_float("DEFAULT_EQUITY_EUR", 1000.0),
        default_risk_pct=_env_float("DEFAULT_RISK_PCT", 1.0),
        default_fx_usd_to_eur=_env_float("DEFAULT_FX_USD_TO_EUR", 0.935),
        spread_warn_bps=_env_float("SPREAD_WARN_BPS", 10.0),
        host=os.getenv("HOST", "127.0.0.1"),
        port=_env_int("PORT", 8765),
        enable_market_data=_env_bool("ENABLE_MARKET_DATA", True),
        market_data_daily_ttl_sec=_env_float("MARKET_DATA_DAILY_TTL_SEC", 600.0),
        market_data_intraday_ttl_sec=_env_float("MARKET_DATA_INTRADAY_TTL_SEC", 60.0),
        market_data_timeout_sec=_env_float("MARKET_DATA_TIMEOUT_SEC", 3.0),
    )


settings = load_settings()
