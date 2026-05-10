"""
Scanner: universe selection + per-coin Bollinger refresh + breakout evaluation.

The scan is split into three phases per cycle:

  1. `select_top_oi_universe`       — 1 API call, returns top-N coins ranked
                                       by USD open interest, with current prices.
  2. `refresh_band` × batch_size    — N API calls, recomputes BB for the
                                       stalest coins (rotation).
  3. `evaluate_breakout` × all      — 0 API calls, compares each coin's fresh
                                       price against its cached upper band
                                       and emits Telegram alerts.

This split is what lets us stay under the proxy's 10-req/min ceiling while
still evaluating all 100 coins every 2 minutes.
"""

from __future__ import annotations

import logging

import pandas as pd

from alert_cache import AlertCooldown
from band_cache import BandCache
from coinglass_client import CoinglassClient
from config import (
    BB_LENGTH,
    BB_STD,
    KLINE_INTERVAL,
    KLINE_LIMIT,
    PRICE_EXCHANGES,
    PRICE_QUOTE,
    TOP_N,
)
from indicators import bollinger_bands
from telegram_client import TelegramClient

logger = logging.getLogger(__name__)


# --------------------------------------------------------------------------- #
# Phase 1: Universe
# --------------------------------------------------------------------------- #
def select_top_oi_universe(
    client: CoinglassClient,
    top_n: int = TOP_N,
) -> list[dict]:
    """Top-N coins ranked by `open_interest_usd` from coins-markets.

    Returns a list of dicts: {symbol, current_price, open_interest_usd, rank}.
    """
    rows = client.get_coins_markets()

    cleaned: list[dict] = []
    for r in rows:
        sym = r.get("symbol")
        oi = r.get("open_interest_usd")
        price = r.get("current_price")
        if not sym or oi is None or price is None:
            continue
        try:
            cleaned.append({
                "symbol": sym,
                "current_price": float(price),
                "open_interest_usd": float(oi),
            })
        except (TypeError, ValueError):
            continue

    cleaned.sort(key=lambda x: x["open_interest_usd"], reverse=True)
    top = cleaned[:top_n]
    for i, c in enumerate(top, start=1):
        c["rank"] = i
    return top


# --------------------------------------------------------------------------- #
# Phase 2: BB refresh batch
# --------------------------------------------------------------------------- #
def select_refresh_batch(
    universe: list[dict],
    band_cache: BandCache,
    batch_size: int,
) -> list[dict]:
    """Pick the `batch_size` coins with the stalest BB (oldest first).

    Coins never computed get age = +inf and bubble to the top. Among coins
    with equal age, the higher-OI rank (smaller `rank` int) is preferred so
    BTC/ETH/etc. get refreshed before long-tail names on cold start.
    """
    return sorted(
        universe,
        key=lambda c: (-band_cache.age(c["symbol"]), c["rank"]),
    )[:batch_size]


def _fetch_1h_closes(
    client: CoinglassClient,
    coin_symbol: str,
) -> pd.Series | None:
    """Try each configured exchange via the proxy until one returns data.

    PRICE_EXCHANGES values are *Coinglass query params* — no direct exchange
    APIs are touched here.
    """
    pair = f"{coin_symbol}{PRICE_QUOTE}"
    for ex in PRICE_EXCHANGES:
        try:
            df = client.get_price_history(
                exchange=ex,
                symbol=pair,
                interval=KLINE_INTERVAL,
                limit=KLINE_LIMIT,
            )
        except Exception as e:
            logger.debug("price/history failed for %s on %s: %s", pair, ex, e)
            continue
        if df.empty or "close" not in df.columns or len(df) < BB_LENGTH:
            continue
        return df["close"]
    return None


def refresh_band(
    client: CoinglassClient,
    coin: dict,
    band_cache: BandCache,
) -> bool:
    """Fetch 1H closes for `coin` and store the resulting BB upper band.

    Returns True on success, False if the coin has no 1H price data
    available on any of the configured PRICE_EXCHANGES.
    """
    closes = _fetch_1h_closes(client, coin["symbol"])
    if closes is None:
        logger.debug("No 1H data for %s; cannot refresh BB.", coin["symbol"])
        return False

    bb = bollinger_bands(closes, length=BB_LENGTH, std_mult=BB_STD)
    upper = bb["upper"].iloc[-1]
    middle = bb["middle"].iloc[-1]
    lower = bb["lower"].iloc[-1]

    if pd.isna(upper):
        logger.debug("Insufficient data to compute BB for %s.", coin["symbol"])
        return False

    band_cache.set(coin["symbol"], upper, middle, lower)
    return True


# --------------------------------------------------------------------------- #
# Phase 3: Breakout evaluation (no API calls)
# --------------------------------------------------------------------------- #
def format_alert(symbol: str, price: float, upper: float, rank: int) -> str:
    return (
        "🚨 <b>Bollinger Upper Band Breakout</b>\n"
        f"Symbol: <b>{symbol}</b>\n"
        "Timeframe: 1H\n"
        f"Current Price: {price:.6g}\n"
        f"Upper Band: {upper:.6g}\n"
        f"Open Interest Rank: #{rank}\n\n"
        "Signal: Current price is above the 1H Bollinger upper band."
    )


def evaluate_breakout(
    coin: dict,
    band_cache: BandCache,
    cooldown: AlertCooldown,
    telegram: TelegramClient,
) -> bool:
    """Compare fresh `current_price` vs cached upper band; alert if breaking out.

    Returns True if a Telegram alert was sent (and cooldown engaged), else False.
    """
    symbol = coin["symbol"]

    if cooldown.is_in_cooldown(symbol):
        return False

    band = band_cache.get(symbol)
    if band is None:
        # Not computed yet — this coin will appear early in the next refresh
        # batch (age=inf gives it priority).
        return False

    price = coin["current_price"]
    if price <= band["upper"]:
        return False

    msg = format_alert(symbol, price, band["upper"], coin["rank"])
    logger.info(
        "ALERT %s | rank=#%d price=%.6g upper=%.6g (band age %.0fs)",
        symbol, coin["rank"], price, band["upper"], band["age"],
    )

    if telegram.send_message(msg):
        cooldown.mark_alerted(symbol)
        return True

    logger.warning("Alert send failed for %s; cooldown not engaged.", symbol)
    return False
