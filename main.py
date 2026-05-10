"""
Bollinger Upper-Band Alert Bot (Coinglass-proxy).

Every 2 minutes:
    1. Fetch the top-100 futures coins by USD open interest from the proxy.
    2. Refresh the 1H Bollinger Band for the next batch of stalest coins
       (rotation-based; default 13/cycle so a full pass takes ~15 min).
    3. Evaluate ALL 100 coins: if `current_price > cached upper band` and
       the symbol isn't in cooldown, fire a Telegram alert and start a
       1-hour cooldown.

The 3-phase split is what keeps us under the proxy's 10 req/min ceiling
(1 universe + 13 BB = 14 calls/cycle ≈ 8.5 req/min average).

Design rules:
    - One bad coin must never crash the loop.
    - Proxy-level errors fall through to the next 2-minute cycle.
    - SIGINT / SIGTERM exit cleanly within ~1 second.
    - The API key is never logged.
"""

from __future__ import annotations

import logging
import signal
import sys
import time

import config
from alert_cache import AlertCooldown
from band_cache import BandCache
from coinglass_client import CoinglassClient
from scanner import (
    evaluate_breakout,
    refresh_band,
    select_refresh_batch,
    select_top_oi_universe,
)
from telegram_client import TelegramClient


# --------------------------------------------------------------------------- #
# Logging
# --------------------------------------------------------------------------- #
def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    logging.getLogger("urllib3").setLevel(logging.WARNING)


# --------------------------------------------------------------------------- #
# Graceful shutdown
# --------------------------------------------------------------------------- #
_running = True


def _handle_signal(signum, _frame) -> None:
    global _running
    logging.getLogger("main").info("Received signal %s, shutting down...", signum)
    _running = False


# --------------------------------------------------------------------------- #
# One scan cycle
# --------------------------------------------------------------------------- #
def run_cycle(
    client: CoinglassClient,
    telegram: TelegramClient,
    cooldown: AlertCooldown,
    band_cache: BandCache,
) -> tuple[int, int, int]:
    """Returns (universe_size, bands_refreshed, alerts_sent)."""
    log = logging.getLogger("main")

    # Phase 1: universe (1 API call). Includes fresh current_price for all.
    universe = select_top_oi_universe(client, top_n=config.TOP_N)
    if not universe:
        log.warning("Empty universe; skipping cycle.")
        return 0, 0, 0
    log.info(
        "Universe: %d coins. Top by OI: %s ...",
        len(universe), ", ".join(c["symbol"] for c in universe[:5]),
    )

    # Phase 2: refresh BB for the stalest batch (N API calls, throttled).
    batch = select_refresh_batch(universe, band_cache, config.PRICE_HISTORY_BATCH_SIZE)
    refreshed = 0
    for coin in batch:
        if not _running:
            break
        try:
            if refresh_band(client, coin, band_cache):
                refreshed += 1
        except Exception as e:
            # One failed refresh must never abort the cycle.
            log.warning("BB refresh failed for %s: %s", coin["symbol"], e)
    log.info(
        "BB refresh: %d/%d coins this cycle. Cached total: %d/%d.",
        refreshed, len(batch), len(band_cache), len(universe),
    )

    # Phase 3: evaluate breakouts (no API calls).
    alerts = 0
    for coin in universe:
        try:
            if evaluate_breakout(coin, band_cache, cooldown, telegram):
                alerts += 1
        except Exception as e:
            log.warning("Evaluation error for %s: %s", coin.get("symbol"), e)

    return len(universe), refreshed, alerts


# --------------------------------------------------------------------------- #
# Main loop
# --------------------------------------------------------------------------- #
def main() -> None:
    setup_logging()
    log = logging.getLogger("main")
    config.validate()

    signal.signal(signal.SIGINT, _handle_signal)
    signal.signal(signal.SIGTERM, _handle_signal)

    coinglass = CoinglassClient()
    telegram = TelegramClient(config.TELEGRAM_BOT_TOKEN, config.TELEGRAM_CHAT_ID)
    cooldown = AlertCooldown()
    band_cache = BandCache()

    # Startup banner. Logs target & tunables but NEVER the API key.
    log.info("Coinglass target: %s", coinglass.display_target)
    log.info(
        "Schedule: scan every %ds | top %d by OI | BB(%d, %.1f) on 1H.",
        config.SCAN_INTERVAL_SECONDS, config.TOP_N, config.BB_LENGTH, config.BB_STD,
    )
    log.info(
        "Rate limit: throttle=%ss → ~%.1f req/min | %d BB refreshes/cycle "
        "(full 100-coin pass ≈ %.1f min).",
        config.REQUEST_THROTTLE_SECONDS,
        60.0 / max(config.REQUEST_THROTTLE_SECONDS, 0.001),
        config.PRICE_HISTORY_BATCH_SIZE,
        (config.TOP_N / max(config.PRICE_HISTORY_BATCH_SIZE, 1))
        * (config.SCAN_INTERVAL_SECONDS / 60.0),
    )

    telegram.send_message("✅ Bollinger Alert Bot started (Coinglass proxy).")

    while _running:
        cycle_start = time.time()
        try:
            uni_n, refreshed, alerts = run_cycle(coinglass, telegram, cooldown, band_cache)
        except Exception as e:
            # Cycle-level failure (e.g. universe call errored). Log and try
            # again in the next cycle — never crash the loop.
            log.exception("Cycle error: %s", e)
            uni_n, refreshed, alerts = 0, 0, 0

        elapsed = time.time() - cycle_start
        log.info(
            "Cycle done in %.1fs. Refreshed=%d. Alerts=%d. Cooldown set=%d.",
            elapsed, refreshed, alerts, len(cooldown),
        )

        sleep_for = max(0.0, config.SCAN_INTERVAL_SECONDS - elapsed)
        if sleep_for == 0.0:
            log.warning(
                "Cycle (%.1fs) overran scan interval (%ds). "
                "Consider raising REQUEST_THROTTLE_SECONDS, lowering "
                "PRICE_HISTORY_BATCH_SIZE, or upgrading your proxy plan.",
                elapsed, config.SCAN_INTERVAL_SECONDS,
            )
        else:
            log.info("Sleeping %.1fs.", sleep_for)

        end_at = time.time() + sleep_for
        while _running and time.time() < end_at:
            time.sleep(1)

    log.info("Bot stopped cleanly.")


if __name__ == "__main__":
    main()
