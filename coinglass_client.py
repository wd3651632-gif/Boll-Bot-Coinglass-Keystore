"""
Coinglass-compatible proxy client.

This is the *only* place in the project that talks to a market-data provider.
There are no Binance / Bybit / OKX direct calls anywhere.

Differences from a direct-Coinglass client:
  - Base URL comes from `COINGLASS_BASE_URL` (env), not hardcoded.
  - Auth header is `X-Api-Key` (proxy convention), NOT `CG-API-KEY`.
  - Every request path is prefixed with `/v4/` (or `/v3/`); the proxy uses
    that segment to route to the correct upstream Coinglass version.
  - Throttle defaults are tuned for the proxy plan's 10 req/min ceiling.

Endpoints used:
  GET /{version}/api/futures/coins-markets    (universe by USD open interest)
  GET /{version}/api/futures/price/history    (1H OHLC for Bollinger Bands)
"""

from __future__ import annotations

import logging
import time
from typing import Any

import pandas as pd
import requests

from config import (
    COINGLASS_API_KEY,
    COINGLASS_API_VERSION,
    COINGLASS_BASE_URL,
    HTTP_TIMEOUT_SECONDS,
    REQUEST_THROTTLE_SECONDS,
)

logger = logging.getLogger(__name__)


class CoinglassError(RuntimeError):
    """Raised when the proxy / Coinglass envelope reports a non-success code."""


class CoinglassClient:
    def __init__(
        self,
        api_key: str | None = COINGLASS_API_KEY,
        base_url: str | None = COINGLASS_BASE_URL,
        api_version: str = COINGLASS_API_VERSION,
        throttle: float = REQUEST_THROTTLE_SECONDS,
        timeout: int = HTTP_TIMEOUT_SECONDS,
    ) -> None:
        if not base_url:
            raise ValueError(
                "COINGLASS_BASE_URL is required (e.g. "
                "https://proxy.keystore.com.cn/api/v1/proxy/coinglass)."
            )
        if not api_key:
            raise ValueError("COINGLASS_API_KEY is required.")

        self.base_url = base_url.rstrip("/")
        self.api_version = api_version.strip().lower()
        # Stored privately. Never logged, never put in URLs/params.
        self._api_key = api_key
        self.throttle = throttle
        self.timeout = timeout

        self.session = requests.Session()
        self.session.headers.update({
            # Proxy auth header. NOT the official Coinglass "CG-API-KEY".
            "X-Api-Key": api_key,
            "Accept": "application/json",
            "User-Agent": "BollingerAlertBot/2.1 (+coinglass-proxy)",
        })

    # ------------------------------------------------------------------ #
    # Diagnostics (safe to log — no secrets)
    # ------------------------------------------------------------------ #
    @property
    def display_target(self) -> str:
        """E.g. 'https://proxy.keystore.com.cn/api/v1/proxy/coinglass [v4]'."""
        return f"{self.base_url} [{self.api_version}]"

    # ------------------------------------------------------------------ #
    # Internal
    # ------------------------------------------------------------------ #
    def _path(self, endpoint: str) -> str:
        """Prefix an upstream Coinglass endpoint with /v4/ or /v3/."""
        ep = endpoint if endpoint.startswith("/") else f"/{endpoint}"
        return f"/{self.api_version}{ep}"

    def _get(self, endpoint: str, params: dict[str, Any] | None = None) -> Any:
        """GET with throttle + 429 backoff + envelope parsing.

        `endpoint` is the upstream Coinglass path (e.g.
        "/api/futures/coins-markets"). The version prefix and base URL are
        added here. Throttle always runs (even on errors) so a burst of
        failures cannot push us over the proxy's 10 req/min ceiling.
        """
        path = self._path(endpoint)
        url = f"{self.base_url}{path}"

        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except requests.RequestException as e:
            logger.error("HTTP transport error on GET %s: %s", path, e)
            raise
        finally:
            time.sleep(self.throttle)

        if resp.status_code == 429:
            retry_after = int(resp.headers.get("Retry-After", "30"))
            logger.warning(
                "Proxy rate-limit (429) on %s. Sleeping %ss before continuing.",
                path, retry_after,
            )
            time.sleep(retry_after)

        if not resp.ok:
            # Log path + status + small body excerpt. Headers (which contain
            # the API key) are NEVER included in any log line.
            body_excerpt = resp.text[:300] if resp.text else ""
            logger.error(
                "HTTP %s from proxy on GET %s. Body: %s",
                resp.status_code, path, body_excerpt,
            )
            resp.raise_for_status()

        try:
            body = resp.json()
        except ValueError as e:
            logger.error("Non-JSON response from %s: %s", path, e)
            raise

        # Coinglass envelope: {"code":"0","msg":"success","data":[...]}
        code = str(body.get("code"))
        if code != "0":
            raise CoinglassError(
                f"{path} returned code={code} msg={body.get('msg')!r}"
            )
        return body.get("data")

    # ------------------------------------------------------------------ #
    # Public endpoints (V4 by default; V3 supported via api_version="v3")
    # ------------------------------------------------------------------ #
    def get_coins_markets(self) -> list[dict]:
        """Aggregated futures metrics per coin.

        Each row includes `symbol`, `current_price`, `open_interest_usd`,
        plus volumes, funding aggregates, etc. We consume only the first three.
        """
        return self._get("/api/futures/coins-markets") or []

    def get_price_history(
        self,
        exchange: str,
        symbol: str,
        interval: str = "1h",
        limit: int = 100,
    ) -> pd.DataFrame:
        """1H OHLC candles for a futures pair on a specific exchange.

        `symbol` must be a pair (e.g. "BTCUSDT"), not a coin ticker.
        Returns an empty DataFrame if the proxy returns no data for that pair.
        """
        data = self._get("/api/futures/price/history", {
            "exchange": exchange,
            "symbol": symbol,
            "interval": interval,
            "limit": limit,
        }) or []

        if not data:
            return pd.DataFrame()

        df = pd.DataFrame(data)
        for c in ("open", "high", "low", "close", "volume_usd"):
            if c in df.columns:
                df[c] = pd.to_numeric(df[c], errors="coerce")
        if "time" in df.columns:
            df["time"] = pd.to_numeric(df["time"], errors="coerce")
            df["open_time"] = pd.to_datetime(df["time"], unit="ms", utc=True)
            df = df.sort_values("open_time").reset_index(drop=True)
        return df
