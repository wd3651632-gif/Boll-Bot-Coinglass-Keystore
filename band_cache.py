"""
Per-symbol cached Bollinger Band values.

Why cache: the proxy plan limits us to 10 req/min, which is far too few to
re-fetch 1H OHLC for all top-100 coins every 2-minute cycle. So BB values
are computed in batches across cycles and held here. Each cycle:

  - All 100 coins are *evaluated* against their cached upper band (free,
    no API calls).
  - A batch of N coins (default 13) has their BB *recomputed* — these are
    the only coins that consume Coinglass requests.

The scanner's `select_refresh_batch()` picks the stalest coins first, so
under the default settings each coin's upper band is at most ~15 minutes
old (well within reason for a 1H Bollinger calculation).
"""

from __future__ import annotations

import time
from threading import Lock


class BandCache:
    def __init__(self) -> None:
        # symbol -> (upper, middle, lower, computed_at_unix)
        self._bands: dict[str, tuple[float, float, float, float]] = {}
        self._lock = Lock()

    def set(self, symbol: str, upper: float, middle: float, lower: float) -> None:
        with self._lock:
            self._bands[symbol] = (
                float(upper),
                float(middle),
                float(lower),
                time.time(),
            )

    def get(self, symbol: str) -> dict | None:
        """Return cached band dict {upper, middle, lower, computed_at, age}
        or None if never computed."""
        with self._lock:
            v = self._bands.get(symbol)
        if v is None:
            return None
        upper, middle, lower, ts = v
        return {
            "upper": upper,
            "middle": middle,
            "lower": lower,
            "computed_at": ts,
            "age": time.time() - ts,
        }

    def age(self, symbol: str) -> float:
        """Seconds since last refresh; +inf if never computed."""
        with self._lock:
            v = self._bands.get(symbol)
        if v is None:
            return float("inf")
        return time.time() - v[3]

    def __len__(self) -> int:
        with self._lock:
            return len(self._bands)
