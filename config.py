"""
Configuration for the Bollinger Upper-Band Alert Bot (Coinglass-proxy).

All secrets and the proxy base URL come from environment variables. All
runtime tunables live here so the rest of the codebase stays clean.
"""

from __future__ import annotations

import os

from dotenv import load_dotenv

load_dotenv()

# ---------------------------------------------------------------------------
# Secrets / connection (loaded from env)
# ---------------------------------------------------------------------------
# Base URL of the Coinglass-compatible proxy provider. NOT the official
# Coinglass domain — the proxy expects /v3/ or /v4/ version prefix in paths
# and a different auth header (X-Api-Key) than official (CG-API-KEY).
COINGLASS_BASE_URL: str | None = os.getenv("COINGLASS_BASE_URL")
COINGLASS_API_KEY: str | None = os.getenv("COINGLASS_API_KEY")
TELEGRAM_BOT_TOKEN: str | None = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID: str | None = os.getenv("TELEGRAM_CHAT_ID")

# ---------------------------------------------------------------------------
# Coinglass API
# ---------------------------------------------------------------------------
# Path version segment. "v4" (kebab-case paths) is recommended; "v3" is only
# needed for endpoints that don't exist in v4.
COINGLASS_API_VERSION: str = os.getenv("COINGLASS_API_VERSION", "v4")

# Price OHLC needs a pair on a specific exchange. All requests still go
# through the proxy → Coinglass. Exchange names below are *Coinglass query
# parameters*, NOT direct exchange API calls.
PRICE_EXCHANGES: list[str] = [
    e.strip() for e in os.getenv("PRICE_EXCHANGES", "Binance").split(",") if e.strip()
]
PRICE_QUOTE: str = os.getenv("PRICE_QUOTE", "USDT")

# ---------------------------------------------------------------------------
# Universe / signal
# ---------------------------------------------------------------------------
TOP_N: int = int(os.getenv("TOP_N", "100"))

KLINE_INTERVAL: str = "1h"
KLINE_LIMIT: int = 100
BB_LENGTH: int = 20
BB_STD: float = 2.0

# ---------------------------------------------------------------------------
# Runtime / rate limit
# ---------------------------------------------------------------------------
SCAN_INTERVAL_SECONDS: int = 120         # 2 minutes
COOLDOWN_SECONDS: int = 3600             # 1 hour per symbol after alert

# Proxy plan limit: 10 requests/minute. A 7s throttle yields ~8.5 req/min,
# safely under the ceiling in any 60-second sliding window.
REQUEST_THROTTLE_SECONDS: float = float(os.getenv("REQUEST_THROTTLE_SECONDS", "7.0"))

# How many BB refreshes per cycle, on top of the 1 universe call.
# With throttle=7s and cycle=120s, max requests per cycle ≈ 17. Default 13
# yields 14 calls/cycle (≈ 98s) and a full 100-coin BB refresh pass every
# ~7.7 cycles (≈ 15 minutes). All 100 coins are *evaluated* every cycle
# regardless — only their BB is staggered.
PRICE_HISTORY_BATCH_SIZE: int = int(os.getenv("PRICE_HISTORY_BATCH_SIZE", "13"))

HTTP_TIMEOUT_SECONDS: int = 15


def validate() -> None:
    """Fail fast at startup if required env vars are missing."""
    missing = [
        name for name, val in {
            "COINGLASS_BASE_URL": COINGLASS_BASE_URL,
            "COINGLASS_API_KEY": COINGLASS_API_KEY,
            "TELEGRAM_BOT_TOKEN": TELEGRAM_BOT_TOKEN,
            "TELEGRAM_CHAT_ID": TELEGRAM_CHAT_ID,
        }.items() if not val
    ]
    if missing:
        raise EnvironmentError(
            f"Missing required environment variables: {', '.join(missing)}. "
            "Set them in Railway service variables (or in a local .env)."
        )
